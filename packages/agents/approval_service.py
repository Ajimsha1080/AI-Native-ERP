"""
Unified Enterprise Approval Service.

Enforces:
- Unification of Action & Approval flows into a single transactional state machine.
- Strict server-side separation of duties: Approver != Requester (self-approval forbidden).
- Dual-human sign-off: amounts > $1,000 threshold require two distinct manager+ approvers.
- State-changing write tools never execute directly; they create an Action in APPROVAL_REQUIRED.
- Idempotent execution handlers for POs, Payments, Journal Entries, and Stock Adjustments.
- Comprehensive audit logging for propose, approve, reject, and execute.
"""

from typing import Any, Dict, Optional
from uuid import UUID, uuid4
from decimal import Decimal
from datetime import datetime, timezone, date
import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException, status

from packages.database.models import (
    Action, ActionType, ActionStatus, Approval, AuditEvent, AuditEventType
)
from packages.database.models.base import utc_now
from packages.database.models.erp.inventory import MovementType, Product
from packages.database.models.erp.purchasing import POStatus
from packages.database.models.organization import Organization
from packages.erp.repositories.accounting_repo import AccountingRepository
from packages.erp.repositories.inventory_repo import InsufficientStockError, InventoryRepository
from packages.erp.repositories.purchasing_repo import PurchasingRepository
from packages.erp.repositories.sales_repo import SalesRepository
from packages.erp.services.inventory_service import post_adjustment
from packages.erp.validation import ErpValidationError, to_amount, to_uuid

logger = logging.getLogger(__name__)


async def enrich_action_details(
    session: AsyncSession, organization_id: UUID, actions: list
) -> Dict[UUID, Dict[str, Any]]:
    """Resolve human-readable names (vendor, product, warehouse, invoice, credit note) and line items."""
    from packages.database.models.erp.inventory import Warehouse
    from packages.database.models.erp.purchasing import Vendor
    from packages.database.models.erp.sales import CreditNote, Invoice

    vendor_ids, product_ids, warehouse_ids, invoice_ids, cn_ids = set(), set(), set(), set(), set()

    def _safe_uuid(val: Any) -> Optional[UUID]:
        try:
            return UUID(str(val)) if val else None
        except (ValueError, TypeError):
            return None

    for action in actions:
        data = action.action_data if isinstance(action.action_data, dict) else {}
        if vid := _safe_uuid(data.get("vendor_id")):
            vendor_ids.add(vid)
        if pid := _safe_uuid(data.get("product_id")):
            product_ids.add(pid)
        if wid := _safe_uuid(data.get("warehouse_id")):
            warehouse_ids.add(wid)
        if iid := _safe_uuid(data.get("invoice_id")):
            invoice_ids.add(iid)
        if cid := _safe_uuid(data.get("credit_note_id")):
            cn_ids.add(cid)
        for line in data.get("lines") or []:
            if isinstance(line, dict) and (lpid := _safe_uuid(line.get("product_id"))):
                product_ids.add(lpid)

    vendors = {}
    if vendor_ids:
        rows = await session.execute(
            select(Vendor.id, Vendor.name).where(Vendor.organization_id == organization_id, Vendor.id.in_(vendor_ids))
        )
        vendors = {str(i): n for i, n in rows.all()}

    products = {}
    if product_ids:
        rows = await session.execute(
            select(Product.id, Product.name, Product.sku, Product.currency).where(
                Product.organization_id == organization_id, Product.id.in_(product_ids)
            )
        )
        products = {str(i): (n, s, (c or "USD").upper()) for i, n, s, c in rows.all()}

    warehouses = {}
    if warehouse_ids:
        rows = await session.execute(
            select(Warehouse.id, Warehouse.name).where(
                Warehouse.organization_id == organization_id, Warehouse.id.in_(warehouse_ids)
            )
        )
        warehouses = {str(i): n for i, n in rows.all()}

    invoices = {}
    if invoice_ids:
        rows = await session.execute(
            select(Invoice.id, Invoice.invoice_number, Invoice.currency).where(
                Invoice.organization_id == organization_id, Invoice.id.in_(invoice_ids)
            )
        )
        invoices = {str(i): (num, (c or "USD").upper()) for i, num, c in rows.all()}

    cns = {}
    if cn_ids:
        rows = await session.execute(
            select(CreditNote.id, CreditNote.credit_note_number, CreditNote.currency).where(
                CreditNote.organization_id == organization_id, CreditNote.id.in_(cn_ids)
            )
        )
        cns = {str(i): (num, (c or "USD").upper()) for i, num, c in rows.all()}

    result: Dict[UUID, Dict[str, Any]] = {}
    for action in actions:
        data = action.action_data if isinstance(action.action_data, dict) else {}
        inv_info = invoices.get(str(data.get("invoice_id") or ""))
        cn_info = cns.get(str(data.get("credit_note_id") or ""))
        prod_info = products.get(str(data.get("product_id") or ""))
        currency = (
            data.get("currency")
            or (inv_info[1] if inv_info else None)
            or (cn_info[1] if cn_info else None)
            or (prod_info[2] if prod_info else None)
            or "USD"
        ).upper()

        line_items = []
        for line in data.get("lines") or []:
            if not isinstance(line, dict):
                continue
            lp_info = products.get(str(line.get("product_id") or ""))
            qty = float(line.get("quantity") or 0)
            price = float(line.get("unit_cost") if line.get("unit_cost") is not None else (line.get("unit_price") or 0))
            line_items.append({
                "product_id": line.get("product_id"),
                "product_name": lp_info[0] if lp_info else line.get("description"),
                "sku": lp_info[1] if lp_info else None,
                "quantity": qty,
                "unit_price": price,
                "line_total": round(qty * price, 2),
                "currency": currency,
            })

        result[action.id] = {
            "vendor_name": vendors.get(str(data.get("vendor_id") or "")),
            "product_name": prod_info[0] if prod_info else None,
            "warehouse_name": warehouses.get(str(data.get("warehouse_id") or "")),
            "invoice_number": inv_info[0] if inv_info else None,
            "credit_note_number": cn_info[0] if cn_info else None,
            "currency": currency,
            "reason": data.get("reason") or data.get("notes") or action.description,
            "line_items": line_items,
        }
    return result

APPROVAL_THRESHOLD_USD = Decimal("1000.00")
ENTERED_BY_PERSON = "entered_by_person"
ALLOWED_APPROVER_ROLES = {"manager", "admin", "owner", "superadmin"}


def extract_tool_amount(tool_name: str, inputs: Dict[str, Any]) -> Decimal:
    """
    Financial impact of a tool call, from its structured arguments.

    Raises ErpValidationError for unusable numbers: an amount that cannot be determined
    must never be treated as a small one, because the amount decides how many approvals
    are needed.
    """
    if tool_name in ("create_purchase_order", "purchase_order"):
        return sum(
            (
                to_amount(l.get("quantity", 0), "Quantity", allow_zero=True)
                * to_amount(l.get("unit_cost", 0), "Unit cost", allow_zero=True)
                for l in inputs.get("lines") or []
            ),
            Decimal("0"),
        )
    if tool_name in ("create_journal_entry", "journal_entry"):
        # In double entry, total impact is the sum of debits
        return sum(
            (to_amount(l.get("debit") or 0, "Debit", allow_zero=True) for l in inputs.get("lines") or []),
            Decimal("0"),
        )
    if tool_name in ("adjust_stock", "stock_adjustment"):
        delta = _parse_delta(inputs.get("delta") or 0)
        return abs(delta) * to_amount(inputs.get("unit_cost") or 10, "Unit cost")
    return to_amount(inputs.get("amount") or 0, "Amount", allow_zero=True)


def _parse_delta(value: Any) -> Decimal:
    """A signed stock change."""
    raw = str(value).strip()
    amount = to_amount(raw[1:] if raw.startswith("-") else raw, "Stock change", allow_zero=True)
    return -amount if raw.startswith("-") else amount


async def evaluate_action_amount(
    session: AsyncSession, organization_id: UUID, tool_name: str, inputs: Dict[str, Any]
) -> Decimal:
    """Like extract_tool_amount, but values stock at its recorded cost rather than a claimed one."""
    if tool_name == "adjust_stock" and inputs.get("product_id"):
        cost = (
            await session.execute(
                select(Product.cost_price).where(
                    Product.id == to_uuid(inputs["product_id"], "Product"),
                    Product.organization_id == organization_id,
                )
            )
        ).scalar_one_or_none()
        if cost is not None:
            return abs(_parse_delta(inputs.get("delta") or 0)) * cost
    return extract_tool_amount(tool_name, inputs)


async def propose_state_changing_action(
    session: AsyncSession,
    organization_id: UUID,
    tool_name: str,
    inputs: Dict[str, Any],
    requested_by_id: Optional[UUID] = None,
    requester_email: Optional[str] = None,
    description: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    entered_by_person: bool = False,
) -> Action:
    """
    Creates an Action in APPROVAL_REQUIRED status.
    State-changing tools NEVER execute directly; they must go through this gate.
    """
    amount = await evaluate_action_amount(session, organization_id, tool_name, inputs)
    inputs_with_amount = dict(inputs)
    inputs_with_amount["amount"] = float(amount)

    action_id = uuid4()
    desc = description or f"State-changing agent operation: '{tool_name}' with value ${amount:,.2f}"

    action = Action(
        id=action_id,
        organization_id=organization_id,
        action_type=ActionType.CREATE if "create" in tool_name else ActionType.UPDATE,
        name=tool_name,
        description=desc,
        action_data=inputs_with_amount,
        status=ActionStatus.APPROVAL_REQUIRED,
        requested_by_id=requested_by_id,
        requires_approval=True,
        # The person who entered it is the first of two people, so one approval is enough
        approval_level=ENTERED_BY_PERSON if entered_by_person else None,
        estimated_cost=float(amount),
        idempotency_key=idempotency_key or f"action-{action_id}",
        policy_compliant=True,
    )
    session.add(action)

    # Audit log proposal
    audit = AuditEvent(
        organization_id=organization_id,
        user_id=requested_by_id,
        user_email=requester_email or "system@agenticerp.io",
        user_role=None if entered_by_person else "Agent Specialist",
        action_id=action_id,
        event_type=AuditEventType.ACTION_CREATE,
        event_name=f"Action Proposed: {tool_name}",
        description=f"Action '{tool_name}' proposed requiring human authorization. Impact: ${amount:,.2f}",
        result="success"
    )
    session.add(audit)
    await session.commit()
    await session.refresh(action)
    return action


async def execute_tool_action(
    session: AsyncSession,
    organization_id: UUID,
    tool_name: str,
    inputs: Dict[str, Any],
    requested_by_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """
    Write an approved action to the ERP tables.

    Does not commit: the caller commits the records together with the action's status, so
    an action is marked executed if and only if its records were saved. Any problem is
    raised, never reported as a success.
    """
    if tool_name == "adjust_stock":
        delta = _parse_delta(_required(inputs, "delta"))
        if delta == 0:
            raise ErpValidationError("Stock change must not be zero.")
        level = await InventoryRepository(session).adjust_stock(
            organization_id=organization_id,
            product_id=to_uuid(_required(inputs, "product_id"), "Product"),
            warehouse_id=to_uuid(_required(inputs, "warehouse_id"), "Warehouse"),
            delta=delta,
            movement_type=MovementType.ADJUSTMENT,
            notes=inputs.get("reason", "Approved by human operator"),
            created_by_id=requested_by_id,
        )
        await post_adjustment(session, organization_id, level.product_id, delta, requested_by_id)
        return {
            "product_id": str(level.product_id),
            "warehouse_id": str(level.warehouse_id),
            "new_quantity": float(level.quantity_on_hand),
            "status": "success",
        }

    if tool_name == "create_purchase_order":
        po_currency = (inputs.get("currency") or "USD").upper()
        po = await PurchasingRepository(session).create_purchase_order(
            organization_id=organization_id,
            vendor_id=to_uuid(_required(inputs, "vendor_id"), "Vendor"),
            po_number=f"PO-{date.today():%Y%m%d}-{uuid4().hex[:8].upper()}",
            order_date=date.today(),
            currency=po_currency,
            lines=[
                {
                    "product_id": to_uuid(_required(l, "product_id"), "Product"),
                    "quantity": _required(l, "quantity"),
                    "unit_cost": _required(l, "unit_cost"),
                }
                for l in inputs.get("lines") or []
            ],
            notes=inputs.get("notes"),
            created_by_id=requested_by_id,
        )
        po.status = POStatus.SENT  # The approval of this action is the approval of the order
        po.approved_at = utc_now()
        return {"po_id": str(po.id), "po_number": po.po_number, "status": po.status.value, "currency": po.currency}

    if tool_name in ("record_payment", "process_payment"):
        invoice_id = to_uuid(_required(inputs, "invoice_id"), "Invoice")
        repo = SalesRepository(session)
        payment = await repo.record_payment(
            organization_id=organization_id,
            invoice_id=invoice_id,
            amount=to_amount(_required(inputs, "amount"), "Payment amount"),
            payment_date=_past_date(inputs.get("payment_date")),
            method=inputs.get("payment_method") or "wire_transfer",
            reference=inputs.get("reference"),
            notes=inputs.get("notes") or "Recorded through the approval workflow",
            recorded_by_id=requested_by_id,
        )
        invoice = await repo.get_invoice(invoice_id)
        return {
            "payment_id": str(payment.id),
            "invoice_id": str(invoice_id),
            "status": invoice.status.value,
            "amount_paid": float(payment.amount),
        }

    if tool_name == "record_refund":
        credit_note_id = to_uuid(_required(inputs, "credit_note_id"), "Credit note")
        repo = SalesRepository(session)
        refund = await repo.record_refund(
            organization_id=organization_id,
            credit_note_id=credit_note_id,
            amount=to_amount(_required(inputs, "amount"), "Refund amount"),
            refund_date=_past_date(inputs.get("refund_date")),
            method=inputs.get("method") or "wire_transfer",
            reference=inputs.get("reference"),
            notes=inputs.get("notes") or "Recorded through the approval workflow",
            recorded_by_id=requested_by_id,
        )
        return {
            "refund_id": str(refund.id),
            "credit_note_id": str(credit_note_id),
            "amount_refunded": float(refund.amount),
        }

    if tool_name == "create_journal_entry":
        lines = [
            {
                "account_id": to_uuid(_required(l, "account_id"), "Account"),
                "debit": to_amount(l.get("debit") or 0, "Debit", allow_zero=True),
                "credit": to_amount(l.get("credit") or 0, "Credit", allow_zero=True),
                "description": l.get("description"),
            }
            for l in inputs.get("lines") or []
        ]
        if sum(l["debit"] for l in lines) != sum(l["credit"] for l in lines):
            raise ErpValidationError("Journal entry does not balance: debits must equal credits.")
        entry = await AccountingRepository(session).create_journal_entry(
            organization_id=organization_id,
            entry_date=date.today(),
            description=inputs.get("description") or "Approved Journal Entry",
            lines=lines,
            created_by_id=requested_by_id,
        )
        return {"journal_entry_id": str(entry.id), "status": entry.status.value}

    raise ErpValidationError(f"'{tool_name}' cannot be executed: no handler is registered for it.")


def _past_date(value: Any) -> date:
    """The date in the request; today when there is none or it lies in the future."""
    try:
        return min(date.fromisoformat(str(value)), date.today())
    except ValueError:
        return date.today()


async def needs_second_person(
    session: AsyncSession, organization_id: UUID, amount: Decimal, currency: str = "USD"
) -> bool:
    """Whether the organization wants a second person for an amount that a person enters directly.
    Without an exchange rate, any non-USD currency requires the stricter approval."""
    limit = await direct_approval_limit(session, organization_id)
    if limit is None:
        return False
    if (currency or "USD").upper() != "USD":
        return True
    return amount > limit


async def direct_approval_limit(session: AsyncSession, organization_id: UUID) -> Optional[Decimal]:
    return (
        await session.execute(select(Organization.direct_approval_limit).where(Organization.id == organization_id))
    ).scalar_one_or_none()


def _required(inputs: Dict[str, Any], key: str) -> Any:
    value = inputs.get(key)
    if value in (None, ""):
        raise ErpValidationError(f"'{key}' is required.")
    return value


async def process_approval_decision(
    session: AsyncSession,
    action_id: UUID,
    approver_id: UUID,
    approver_email: str,
    approver_role: str,
    organization_id: UUID,
    decision: str,  # "approve" or "reject"
    comments: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Enforces all enterprise approval security policies:
    1. Tenant isolation: cross-tenant IDs return 404.
    2. Approver != Requester: self-approval blocked (403 Forbidden).
    3. Role validation: approver must have manager+ role (403 Forbidden).
    4. Amounts > $1,000 require two distinct approvers.
    5. Replay is a no-op: already executed or approved actions return previous result.
    6. Execution & status transition happen in one atomic transaction.
    7. Full audit trail recorded.
    """
    # 1. Fetch action scoped to current tenant
    stmt = (
        select(Action)
        .where(
            Action.id == action_id,
            Action.organization_id == organization_id
        )
        # Concurrent decisions on one action queue up here, so it cannot execute twice.
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    result = await session.execute(stmt)
    action = result.scalar_one_or_none()
    if not action:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found in tenant context."
        )

    # 2. Check Replay / Idempotency
    raw_status = str(action.status.value if hasattr(action.status, 'value') else action.status).lower()
    if raw_status in ["executed", "approved"]:
        # Replay is a no-op
        return {
            "action_id": str(action.id),
            "status": raw_status,
            "message": "Action has already been approved and executed (idempotent no-op).",
            "execution_result": action.execution_result or {}
        }
    if raw_status == "rejected":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Action has already been rejected and cannot be approved."
        )
    if raw_status not in ("proposed", "approval_required"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Action is '{raw_status}' and can no longer be decided. Propose it again."
        )

    # 3. Role validation: must be manager+
    role_normalized = approver_role.lower().strip()
    if role_normalized not in ALLOWED_APPROVER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Insufficient permissions: role '{approver_role}' cannot approve enterprise actions. Manager+ required."
        )

    # 4. Separation of Duties: Approver cannot be Requester
    if action.requested_by_id and action.requested_by_id == approver_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-approval forbidden: requester cannot authorize their own action."
        )

    # Handle Rejection
    if decision == "reject":
        action.status = ActionStatus.REJECTED
        app_entry = Approval(
            action_id=action.id,
            approver_id=approver_id,
            status="rejected",
            approval_type="rejection",
            justification=comments or "Declined by authorized executive"
        )
        session.add(app_entry)

        audit = AuditEvent(
            organization_id=organization_id,
            user_id=approver_id,
            user_email=approver_email,
            user_role=approver_role,
            action_id=action.id,
            event_type=AuditEventType.ACTION_REJECT,
            event_name=f"Action Rejected: {action.name}",
            description=f"Action '{action.name}' rejected by {approver_email}.",
            result="failure"
        )
        session.add(audit)
        await session.commit()
        return {
            "action_id": str(action.id),
            "status": "rejected",
            "message": f"Action '{action.name}' rejected successfully."
        }

    # Handle Approval
    # Query prior approvals for this action
    stmt_apps = select(Approval).where(
        Approval.action_id == action.id,
        Approval.status == "approved"
    )
    prior_approvals = (await session.execute(stmt_apps)).scalars().all()
    prior_approver_ids = {a.approver_id for a in prior_approvals if a.approver_id}

    if approver_id in prior_approver_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duplicate approval: you have already authorized this action."
        )

    # Determine amount impact
    tool_inputs = action.action_data or {}
    try:
        amount = await evaluate_action_amount(session, organization_id, action.name, tool_inputs)
    except ErpValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    action_currency = str(tool_inputs.get("currency") or "USD").upper()
    requires_dual_approval = (
        amount > APPROVAL_THRESHOLD_USD or action_currency != "USD"
    ) and action.approval_level != ENTERED_BY_PERSON

    if requires_dual_approval and len(prior_approver_ids) == 0:
        # First of two required approvals
        app_entry = Approval(
            action_id=action.id,
            approver_id=approver_id,
            status="approved",
            approval_type="dual_first",
            justification=comments or "First approval recorded under dual-human governance policy."
        )
        session.add(app_entry)

        audit = AuditEvent(
            organization_id=organization_id,
            user_id=approver_id,
            user_email=approver_email,
            user_role=approver_role,
            action_id=action.id,
            event_type=AuditEventType.ACTION_APPROVE,
            event_name=f"First Approval Recorded: {action.name}",
            description=f"Initial approval recorded for ${amount:,.2f} action. Requires second manager sign-off.",
            result="success"
        )
        session.add(audit)
        await session.commit()

        return {
            "action_id": str(action.id),
            "status": "pending_second_approval",
            "message": f"First approval recorded. Dual-human governance requires a second distinct manager sign-off for actions exceeding ${APPROVAL_THRESHOLD_USD:,.2f}.",
            "amount": float(amount),
            "approvals_count": 1,
            "approvals_required": 2
        }

    # Either amount <= threshold OR this is the 2nd distinct approval
    app_entry = Approval(
        action_id=action.id,
        approver_id=approver_id,
        status="approved",
        approval_type="final",
        justification=comments or "Final approval granted. Executing action."
    )
    session.add(app_entry)

    # Execute action idempotently in the same transaction
    action.status = ActionStatus.APPROVED
    action.approved_by_id = approver_id
    action.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)

    try:
        async with session.begin_nested():
            exec_result = await execute_tool_action(
                session=session,
                organization_id=organization_id,
                tool_name=action.name,
                inputs=tool_inputs,
                requested_by_id=action.requested_by_id,
            )
    except (ErpValidationError, InsufficientStockError, ValueError, IntegrityError) as exc:
        reason = "It conflicts with existing records." if isinstance(exc, IntegrityError) else str(exc)
        logger.warning("Approved action %s (%s) could not be executed: %s", action_id, action.name, exc)
        action.status = ActionStatus.FAILED
        action.execution_error = reason
        session.add(AuditEvent(
            organization_id=organization_id,
            user_id=approver_id,
            user_email=approver_email,
            user_role=approver_role,
            action_id=action.id,
            event_type=AuditEventType.ACTION_EXECUTE,
            event_name=f"Action Failed: {action.name}",
            description=f"Action '{action.name}' was approved but not executed: {reason}",
            result="failure",
        ))
        await session.commit()
        raise HTTPException(
            status_code=422,
            detail=f"Approved, but not executed. Nothing was saved. {reason}",
        )

    action.status = ActionStatus.EXECUTED
    action.executed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    action.execution_result = exec_result

    # Audit log execution
    audit_exec = AuditEvent(
        organization_id=organization_id,
        user_id=approver_id,
        user_email=approver_email,
        user_role=approver_role,
        action_id=action.id,
        event_type=AuditEventType.ACTION_EXECUTE,
        event_name=f"Action Executed: {action.name}",
        description=f"Action '{action.name}' fully authorized and executed into database ledgers.",
        result="success"
    )
    session.add(audit_exec)

    await session.commit()
    await session.refresh(action)

    return {
        "action_id": str(action.id),
        "status": "executed",
        "message": f"Action '{action.name}' fully authorized and executed successfully.",
        "execution_result": exec_result,
        "amount": float(amount)
    }
