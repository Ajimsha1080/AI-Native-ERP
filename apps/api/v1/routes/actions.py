"""Action and Approval State Machine Routes with TenantDB & CurrentUser."""

from fastapi import APIRouter, Depends, HTTPException, Body
from sqlalchemy import select, update, desc
from typing import Optional, Dict, Any, Annotated
from uuid import UUID
from datetime import datetime, timezone

from packages.database.tenant_context import TenantDB
from packages.agents.approval_service import enrich_action_details, evaluate_action_amount
from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role
from packages.database.models import (
    Action, Approval, Agent, AuditEvent, AuditEventType, ActionStatus
)

router = APIRouter(prefix="/actions", tags=["Actions"])


@router.get("/approvals-queue")
async def get_approvals_queue(
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    Get actions formatted for Human-in-the-Loop Approvals Page scoped to tenant.
    """
    stmt = (
        select(Action, Agent)
        .outerjoin(Agent, Action.agent_id == Agent.id)
        .where(Action.organization_id == current_user.org_id)
        .order_by(desc(Action.proposed_at))
    )
    result = await db.execute(stmt)
    rows = result.all()
    enriched = await enrich_action_details(db, current_user.org_id, [a for a, _ in rows])

    items = []
    for action, agent in rows:
        status_str = "pending"
        raw_status = str(action.status.value if hasattr(action.status, 'value') else action.status).lower()
        if raw_status in ["approved", "executed", "verified"]:
            status_str = "approved"
        elif raw_status in ["rejected", "failed", "cancelled"]:
            status_str = "rejected"
        else:
            status_str = "pending"

        amount_val = 0.0
        if action.action_data and isinstance(action.action_data, dict):
            amount_val = float(action.action_data.get("amount", 0.0))

        meta = enriched.get(action.id, {})
        currency = meta.get("currency") or "USD"
        amt_str = f"${amount_val:,.2f}" if currency == "USD" else f"{currency} {amount_val:,.2f}"
        detail_lines = []
        if meta.get("vendor_name"):
            detail_lines.append(f"Vendor: {meta['vendor_name']}")
        if meta.get("warehouse_name"):
            detail_lines.append(f"Warehouse: {meta['warehouse_name']}")
        if meta.get("invoice_number"):
            detail_lines.append(f"Invoice: {meta['invoice_number']}")
        if meta.get("credit_note_number"):
            detail_lines.append(f"Credit note: {meta['credit_note_number']}")
        if meta.get("product_name"):
            detail_lines.append(f"Product: {meta['product_name']}")
        for li in meta.get("line_items") or []:
            detail_lines.append(
                f"Line: {li.get('product_name') or li.get('product_id')} × {li['quantity']} @ {currency} {li['unit_price']:,.2f}"
            )
        if meta.get("reason"):
            detail_lines.append(f"Reason: {meta['reason']}")
        detail_lines.extend([
            f"Proposed at: {action.proposed_at.strftime('%Y-%m-%d %H:%M UTC') if action.proposed_at else 'Recent'}",
            f"Policy compliance: {'Verified' if action.policy_compliant else 'Review needed'}",
        ])

        items.append({
            "id": str(action.id),
            "title": action.name,
            "subtitle": action.description or f"Action proposed by {agent.name if agent else 'Autonomous Agent'}",
            "amount": amt_str,
            "currency": currency,
            "vendor_name": meta.get("vendor_name"),
            "product_name": meta.get("product_name"),
            "warehouse_name": meta.get("warehouse_name"),
            "invoice_number": meta.get("invoice_number"),
            "credit_note_number": meta.get("credit_note_number"),
            "reason": meta.get("reason"),
            "line_items": meta.get("line_items") or [],
            "status": status_str,
            "raw_status": raw_status,
            "agent": agent.name if agent else "Autonomous Agent",
            "system": "Enterprise Decision Gate",
            "time": action.proposed_at.strftime("%b %d, %H:%M") if action.proposed_at else "Just now",
            "urgent": amount_val > 2500,
            "details": detail_lines,
            "action_data": action.action_data or {}
        })

    return items


@router.get("")
async def list_actions(
    current_user: CurrentUser,
    db: TenantDB,
    page: int = 1,
    page_size: int = 20,
    action_type: Optional[str] = None,
    status_filter: Optional[str] = None,
):
    """List all actions for tenant with optional filters."""
    query = select(Action).where(Action.organization_id == current_user.org_id)

    if action_type:
        query = query.where(Action.action_type == action_type)
    if status_filter:
        query = query.where(Action.status == status_filter)

    query = query.order_by(desc(Action.proposed_at))
    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)

    result = await db.execute(query)
    actions = result.scalars().all()

    return {
        "items": actions,
        "page": page,
        "page_size": page_size
    }


@router.get("/{action_id}")
async def get_action(
    action_id: str,
    current_user: CurrentUser,
    db: TenantDB,
):
    """Get single action by ID scoped to tenant."""
    try:
        action_uuid = UUID(action_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid action UUID format")

    result = await db.execute(
        select(Action).where(
            Action.id == action_uuid,
            Action.organization_id == current_user.org_id
        )
    )
    action = result.scalar_one_or_none()
    if not action:
        raise HTTPException(status_code=404, detail="Action not found")
    return action


@router.post("/{action_id}/approve")
async def approve_action(
    action_id: str,
    current_user: Annotated[UserTokenPayload, Depends(require_min_role("manager"))],
    db: TenantDB,
    payload: Optional[Dict[str, Any]] = Body(default={}),
):
    """
    Approve an action in APPROVAL_REQUIRED status with enterprise dual-approval policies.
    """
    try:
        action_uuid = UUID(action_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid action UUID format")

    from packages.agents.approval_service import process_approval_decision

    result = await process_approval_decision(
        session=db,
        action_id=action_uuid,
        approver_id=current_user.id,
        approver_email=current_user.email,
        approver_role=current_user.role,
        organization_id=current_user.org_id,
        decision="approve",
        comments=payload.get("comments") if payload else None,
    )
    return {"ok": True, **result}


@router.post("/{action_id}/reject")
async def reject_action(
    action_id: str,
    current_user: Annotated[UserTokenPayload, Depends(require_min_role("manager"))],
    db: TenantDB,
    payload: Optional[Dict[str, Any]] = Body(default={}),
):
    """
    Reject an action in APPROVAL_REQUIRED status.
    """
    try:
        action_uuid = UUID(action_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid action UUID format")

    from packages.agents.approval_service import process_approval_decision

    result = await process_approval_decision(
        session=db,
        action_id=action_uuid,
        approver_id=current_user.id,
        approver_email=current_user.email,
        approver_role=current_user.role,
        organization_id=current_user.org_id,
        decision="reject",
        comments=payload.get("rejection_reason") or payload.get("comments") if payload else None,
    )
    return {"ok": True, **result}


@router.put("/{action_id}")
async def update_action(
    action_id: str,
    current_user: Annotated[UserTokenPayload, Depends(require_min_role("manager"))],
    db: TenantDB,
    payload: Dict[str, Any] = Body(...),
):
    """Update action parameters scoped to tenant."""
    try:
        action_uuid = UUID(action_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid action UUID format")

    result = await db.execute(
        select(Action).where(
            Action.id == action_uuid,
            Action.organization_id == current_user.org_id
        ).with_for_update()
    )
    action = result.scalar_one_or_none()
    if not action:
        raise HTTPException(status_code=404, detail="Action not found")
    if action.status not in (ActionStatus.PROPOSED, ActionStatus.APPROVAL_REQUIRED):
        raise HTTPException(status_code=409, detail="Only an action that is still awaiting approval can be changed.")

    # "name" selects what is executed, so it is fixed once the action has been proposed.
    if payload.get("name", action.name) != action.name:
        raise HTTPException(status_code=400, detail="The type of an action cannot be changed.")
    if "description" in payload:
        action.description = payload["description"]

    data = None
    line_based = {"create_purchase_order", "post_journal_entry", "adjust_stock"}
    if "action_data" in payload:
        if not isinstance(payload["action_data"], dict):
            raise HTTPException(status_code=400, detail="action_data must be an object")
        existing_data = dict(action.action_data or {})
        incoming = dict(payload["action_data"])
        if action.name == "create_purchase_order":
            allowed_keys = {"vendor_id", "currency", "notes", "expected_date", "po_number", "lines"}
            merged = dict(existing_data)
            for k, v in incoming.items():
                if k in allowed_keys:
                    merged[k] = v
            if not merged.get("vendor_id"):
                raise HTTPException(status_code=422, detail="Purchase order requires vendor_id.")
            raw_lines = merged.get("lines")
            if not isinstance(raw_lines, list) or len(raw_lines) == 0:
                raise HTTPException(status_code=422, detail="Purchase order requires at least one line item.")
            existing_by_pid = {
                str(l.get("product_id")): l for l in (existing_data.get("lines") or []) if isinstance(l, dict) and l.get("product_id")
            }
            norm_lines = []
            for idx, ln in enumerate(raw_lines):
                if not isinstance(ln, dict):
                    raise HTTPException(status_code=422, detail=f"Line {idx + 1} must be an object.")
                pid = ln.get("product_id") or (
                    existing_data["lines"][idx].get("product_id")
                    if isinstance(existing_data.get("lines"), list) and idx < len(existing_data["lines"])
                    else None
                )
                if not pid:
                    raise HTTPException(status_code=422, detail=f"Line {idx + 1} is missing product_id.")
                base_ln = dict(existing_by_pid.get(str(pid), {}))
                qty_raw = ln.get("quantity", base_ln.get("quantity"))
                cost_raw = ln.get("unit_cost", ln.get("unit_price", base_ln.get("unit_cost", base_ln.get("unit_price"))))
                if qty_raw is None or cost_raw is None:
                    raise HTTPException(status_code=422, detail=f"Line {idx + 1} requires quantity and unit_cost.")
                qty = float(qty_raw)
                cost = float(cost_raw)
                if qty <= 0 or cost <= 0:
                    raise HTTPException(status_code=422, detail=f"Line {idx + 1} quantity and unit_cost must be positive.")
                base_ln["product_id"] = str(pid)
                base_ln["quantity"] = qty
                base_ln["unit_cost"] = cost
                norm_lines.append(base_ln)
            merged["lines"] = norm_lines
            data = merged
        else:
            merged = dict(existing_data)
            merged.update(incoming)
            data = merged
    elif "amount" in payload:
        if action.name in line_based:
            raise HTTPException(
                status_code=422,
                detail=f"Cannot set amount directly on '{action.name}'. Edit its lines (quantity/unit_cost or debit/credit) via action_data.",
            )
        data = dict(action.action_data or {})
        data["amount"] = str(payload["amount"]).replace("$", "").replace(",", "")

    if data is not None:
        amount = await evaluate_action_amount(db, current_user.org_id, action.name, data)
        if action.name == "create_purchase_order" and amount <= 0:
            raise HTTPException(status_code=422, detail="Purchase order total must be greater than zero.")
        data["amount"] = float(amount)
        action.action_data = data
        action.estimated_cost = float(amount)
        # Approvals were given for the previous content. Whoever edits the content becomes
        # its requester, and so cannot approve it.
        await db.execute(
            update(Approval)
            .where(Approval.action_id == action.id, Approval.status == "approved")
            .values(status="revoked")
        )
        action.requested_by_id = current_user.user_id
        db.add(AuditEvent(
            organization_id=current_user.org_id,
            user_id=current_user.user_id,
            user_email=current_user.email,
            user_role=current_user.role,
            action_id=action.id,
            event_type=AuditEventType.ACTION_UPDATE,
            event_name=f"Action Changed: {action.name}",
            description=f"Content changed; earlier approvals revoked. Impact: ${amount:,.2f}",
            result="success",
        ))

    action.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()
    await db.refresh(action)

    return {
        "ok": True,
        "action_id": str(action.id),
        "action": action
    }
