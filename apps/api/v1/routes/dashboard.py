"""Dashboard and Command Center Routes with Real Multi-Tenant Database & RLS Integration."""

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, desc, and_, or_
from typing import Dict, Any, Optional
import json
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

from packages.database.tenant_context import TenantDB
from packages.auth.dependencies import CurrentUser
from packages.database.models import (
    User, Agent,
    Action, ActionStatus, AuditEvent, Document, Workflow
)
from packages.database.models.erp.inventory import Product, Warehouse, StockLevel, StockMovement
from packages.database.models.erp.sales import (
    CreditNote, CreditNoteStatus, Customer, Invoice, InvoiceStatus, OrderStatus, Payment, SalesOrder,
)
from packages.database.models.erp.purchasing import Vendor, PurchaseOrder, PurchaseOrderLine, POStatus
from packages.database.models.erp.accounting import Account, AccountType, JournalEntry, JournalLine, EntryStatus
from packages.database.models.audit import LOGIN_FAILED
from packages.database.models.erp.agent_runs import AgentRun
from packages.agents.approval_service import APPROVAL_THRESHOLD_USD
from packages.tools.erp_tools import READ_TOOLS, WRITE_TOOLS, AgentToolLayer
from packages.security.guardrails import guardrails

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/home")
async def get_home_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Home / Command Center overview data computed from tenant data."""
    org_id = current_user.org_id

    # 1. Pending Approvals scoped to current tenant
    stmt_approvals = (
        select(Action, Agent)
        .outerjoin(Agent, Action.agent_id == Agent.id)
        .where(
            Action.organization_id == org_id,
            Action.status == ActionStatus.APPROVAL_REQUIRED
        )
        .order_by(desc(Action.proposed_at))
        .limit(10)
    )
    res_approvals = await db.execute(stmt_approvals)
    approval_rows = res_approvals.all()

    approvals_list = []
    for action, agent in approval_rows:
        amount_val = 0.0
        if action.action_data and isinstance(action.action_data, dict):
            amount_val = float(action.action_data.get("amount", 0.0) or 0.0)
        approvals_list.append({
            "id": str(action.id),
            "title": action.name,
            "subtitle": action.description or "Action requiring human authorization",
            "amount": f"${amount_val:,.2f}",
            "risk": "High" if amount_val >= 1000.0 else "Medium",
            "agent": agent.name if agent else "Autonomous Agent",
            "system": "Enterprise Decision Engine",
            "time": action.proposed_at.strftime("%H:%M:%S") if action.proposed_at else "Pending"
        })

    # 2. Recent Activity Log scoped to current tenant
    stmt_audit = (
        select(AuditEvent)
        .where(AuditEvent.organization_id == org_id)
        .order_by(desc(AuditEvent.event_time))
        .limit(8)
    )
    res_audit = await db.execute(stmt_audit)
    audit_events = res_audit.scalars().all()
    activity_list = []
    for ev in audit_events:
        activity_list.append({
            "agent": ev.user_role or ev.agent_name or "System",
            "action": ev.event_name,
            "time": ev.event_time.strftime("%H:%M:%S") if ev.event_time else "Just now"
        })

    # 3. Agent count & Workflow count scoped to tenant
    stmt_agent_cnt = select(func.count(Agent.id)).where(
        (Agent.organization_id == org_id) | (Agent.organization_id.is_(None)),
        Agent.status == "active"
    )
    agent_cnt = (await db.execute(stmt_agent_cnt)).scalar() or 0

    stmt_wf_cnt = select(func.count(Workflow.id)).where(
        Workflow.organization_id == org_id,
        Workflow.is_active == True
    )
    wf_cnt = (await db.execute(stmt_wf_cnt)).scalar() or 0

    # 4. Financial and operational rollups from canonical tenant tables (grouped by currency)
    stmt_invoices = select(Invoice.currency, Invoice.total_amount, Invoice.tax_amount).where(
        Invoice.organization_id == org_id,
        Invoice.is_deleted == False,
        Invoice.status.in_([InvoiceStatus.PAID, "paid"])
    )
    paid_inv_rows = (await db.execute(stmt_invoices)).all()
    rev_by_currency: Dict[str, float] = {}
    for curr, total, tax in paid_inv_rows:
        code = (curr or "USD").upper()
        rev_by_currency[code] = rev_by_currency.get(code, 0.0) + float((total or 0) - (tax or 0))
    if len(rev_by_currency) <= 1:
        only_curr, only_val = next(iter(rev_by_currency.items()), ("USD", 0.0))
        total_rev_str = f"${only_val:,.2f}" if only_curr == "USD" else f"{only_curr} {only_val:,.2f}"
    else:
        total_rev_str = " · ".join(f"{c} {v:,.2f}" for c, v in sorted(rev_by_currency.items()))

    stmt_orders = select(func.count(SalesOrder.id)).where(
        SalesOrder.organization_id == org_id,
        SalesOrder.is_deleted == False,
        SalesOrder.status.in_([OrderStatus.DRAFT, OrderStatus.CONFIRMED, "draft", "confirmed"])
    )
    active_orders = (await db.execute(stmt_orders)).scalar() or 0

    stmt_skus = select(func.count(Product.id)).where(
        Product.organization_id == org_id,
        Product.is_deleted == False,
        Product.is_active == 1
    )
    inventory_skus = (await db.execute(stmt_skus)).scalar() or 0

    # Today's audit actions & summary counts for Analytics / Overview
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    today_date = now_utc.date()
    stmt_actions_today = select(func.count(AuditEvent.id)).where(
        AuditEvent.organization_id == org_id,
        AuditEvent.event_time >= today_start
    )
    actions_today = (await db.execute(stmt_actions_today)).scalar() or 0

    pending_approvals_cnt = (
        await db.execute(
            select(func.count(Action.id)).where(
                Action.organization_id == org_id,
                Action.status == ActionStatus.APPROVAL_REQUIRED,
            )
        )
    ).scalar() or 0

    overdue_invoices_cnt = (
        await db.execute(
            select(func.count(Invoice.id)).where(
                Invoice.organization_id == org_id,
                Invoice.is_deleted == False,  # noqa: E712
                or_(
                    Invoice.status == InvoiceStatus.OVERDUE,
                    and_(
                        Invoice.status == InvoiceStatus.SENT,
                        Invoice.due_date < today_date,
                    ),
                ),
            )
        )
    ).scalar() or 0

    low_stock_cnt = (
        await db.execute(
            select(func.count(StockLevel.id)).where(
                StockLevel.organization_id == org_id,
                StockLevel.reorder_point.isnot(None),
                StockLevel.quantity_on_hand <= StockLevel.reorder_point,
            )
        )
    ).scalar() or 0

    insights_list = [
        {
            "title": "Active Agents & Workflows",
            "desc": f"{agent_cnt} active agents and {wf_cnt} active workflows configured."
        },
        {
            "title": "Approval Threshold",
            "desc": f"Disbursements above ${APPROVAL_THRESHOLD_USD:,.2f} require human approval."
        },
        {
            "title": "Tenant Activity",
            "desc": f"Organization {str(org_id)[:8]} recorded {actions_today} audit events today."
        }
    ]

    return {
        "total_revenue": total_rev_str,
        "revenue_by_currency": rev_by_currency,
        "active_orders": active_orders,
        "inventory_skus": inventory_skus,
        "agent_actions_today": actions_today,
        "active_workflows": wf_cnt,
        "active_agents": agent_cnt,
        "pending_approvals": pending_approvals_cnt,
        "overdue_invoices": overdue_invoices_cnt,
        "low_stock_count": low_stock_cnt,
        "insights": insights_list,
        "approvals": approvals_list,
        "activity": activity_list
    }


@router.get("/finance")
async def get_finance_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Finance & Treasury metrics computed from canonical tenant data."""
    org_id = current_user.org_id

    # 1. Invoices for Revenue and Accounts Receivable (per currency — never add different currencies)
    stmt_invoices = select(Invoice).where(
        Invoice.organization_id == org_id,
        Invoice.is_deleted == False
    ).order_by(desc(Invoice.issue_date)).limit(100)
    invoices_res = (await db.execute(stmt_invoices)).scalars().all()

    # Payments and issued/refunded credit notes reduce Accounts Receivable
    open_inv_ids = [
        inv.id for inv in invoices_res if inv.status in [InvoiceStatus.SENT, InvoiceStatus.OVERDUE, "sent", "overdue"]
    ]
    paid_by_inv: Dict[Any, float] = {}
    credited_by_inv: Dict[Any, float] = {}
    if open_inv_ids:
        for inv_id, amt in (
            await db.execute(
                select(Payment.invoice_id, func.coalesce(func.sum(Payment.amount), 0))
                .where(Payment.organization_id == org_id, Payment.invoice_id.in_(open_inv_ids))
                .group_by(Payment.invoice_id)
            )
        ).all():
            paid_by_inv[inv_id] = float(amt or 0.0)
        for inv_id, amt in (
            await db.execute(
                select(CreditNote.invoice_id, func.coalesce(func.sum(CreditNote.total_amount), 0))
                .where(
                    CreditNote.organization_id == org_id,
                    CreditNote.invoice_id.in_(open_inv_ids),
                    CreditNote.is_deleted == False,
                    CreditNote.status.in_([CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED]),
                )
                .group_by(CreditNote.invoice_id)
            )
        ).all():
            credited_by_inv[inv_id] = float(amt or 0.0)

    rev_by_curr: Dict[str, float] = {}
    ar_by_curr: Dict[str, float] = {}
    for inv in invoices_res:
        c = (inv.currency or "USD").upper()
        if inv.status in [InvoiceStatus.PAID, "paid"]:
            rev_by_curr[c] = rev_by_curr.get(c, 0.0) + float((inv.total_amount or 0) - (inv.tax_amount or 0))
        elif inv.status in [InvoiceStatus.SENT, InvoiceStatus.OVERDUE, "sent", "overdue"]:
            outstanding = max(
                0.0,
                float(inv.total_amount or 0) - paid_by_inv.get(inv.id, 0.0) - credited_by_inv.get(inv.id, 0.0),
            )
            ar_by_curr[c] = ar_by_curr.get(c, 0.0) + outstanding

    # 2. Open Purchase Orders for Accounts Payable (per currency)
    stmt_pos = (
        select(PurchaseOrder.currency, func.coalesce(func.sum(PurchaseOrderLine.line_total), 0))
        .join(PurchaseOrder, PurchaseOrderLine.order_id == PurchaseOrder.id)
        .where(
            PurchaseOrder.organization_id == org_id,
            PurchaseOrder.is_deleted == False,
            PurchaseOrder.status.in_([POStatus.SENT, POStatus.ACKNOWLEDGED, POStatus.PARTIALLY_RECEIVED, "sent", "acknowledged", "partially_received"])
        )
        .group_by(PurchaseOrder.currency)
    )
    ap_by_curr: Dict[str, float] = {
        (c or "USD").upper(): float(v or 0.0) for c, v in (await db.execute(stmt_pos)).all()
    }

    # 3. Ledger balances from posted journal entries, grouped by (Account.currency, Account.account_type)
    stmt_ledger = (
        select(
            Account.currency,
            Account.account_type,
            func.coalesce(func.sum(JournalLine.debit), 0),
            func.coalesce(func.sum(JournalLine.credit), 0),
        )
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .join(Account, JournalLine.account_id == Account.id)
        .where(
            JournalLine.organization_id == org_id,
            JournalEntry.status == EntryStatus.POSTED
        )
        .group_by(Account.currency, Account.account_type)
    )
    ledger_rows = (await db.execute(stmt_ledger)).all()
    ledger_by_curr: Dict[str, Dict[Any, tuple]] = {}
    for curr, atype, d, cr in ledger_rows:
        c = (curr or "USD").upper()
        ledger_by_curr.setdefault(c, {})[atype] = (float(d), float(cr))

    stmt_cash = (
        select(Account.currency, func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
        .join(JournalEntry, JournalLine.entry_id == JournalEntry.id)
        .join(Account, JournalLine.account_id == Account.id)
        .where(
            JournalLine.organization_id == org_id,
            JournalEntry.status == EntryStatus.POSTED,
            Account.account_type == AccountType.ASSET,
            or_(Account.name.ilike("%cash%"), Account.name.ilike("%bank%"))
        )
        .group_by(Account.currency)
    )
    cash_by_curr: Dict[str, float] = {
        (c or "USD").upper(): float(v or 0.0) for c, v in (await db.execute(stmt_cash)).all()
    }

    all_currencies = sorted(
        set(rev_by_curr) | set(ar_by_curr) | set(ap_by_curr) | set(ledger_by_curr) | set(cash_by_curr)
    ) or ["USD"]

    by_currency: Dict[str, Dict[str, float]] = {}
    for c in all_currencies:
        lsum = ledger_by_curr.get(c, {})
        rd, rc = lsum.get(AccountType.REVENUE, (0.0, 0.0))
        ed, ec = lsum.get(AccountType.EXPENSE, (0.0, 0.0))
        lrev = rc - rd
        rep_rev = lrev if lrev > 0 else rev_by_curr.get(c, 0.0)
        op_exp = max(0.0, ed - ec)
        by_currency[c] = {
            "revenue": round(rep_rev, 2),
            "expenses": round(op_exp, 2),
            "net_profit": round(rep_rev - op_exp, 2),
            "cash_flow": round(cash_by_curr.get(c, 0.0), 2),
            "accounts_receivable": round(ar_by_curr.get(c, 0.0), 2),
            "accounts_payable": round(ap_by_curr.get(c, 0.0), 2),
        }

    def _fmt_curr_map(field: str) -> str:
        non_zero = [(c, by_currency[c][field]) for c in all_currencies if by_currency[c][field] != 0]
        if not non_zero:
            c0 = all_currencies[0]
            return f"${0.0:,.2f}" if c0 == "USD" else f"{c0} {0.0:,.2f}"
        if len(non_zero) == 1:
            c0, v0 = non_zero[0]
            return f"${v0:,.2f}" if c0 == "USD" else f"{c0} {v0:,.2f}"
        return " · ".join(f"{c} {v:,.2f}" for c, v in non_zero)

    primary_curr = "USD" if "USD" in by_currency else all_currencies[0]
    primary_rev = by_currency[primary_curr]["revenue"]
    primary_profit = by_currency[primary_curr]["net_profit"]
    gross_margin_str = f"{(primary_profit / primary_rev * 100):.1f}%" if primary_rev > 0 else "0.0%"

    invoices_list = []
    for inv in invoices_res[:20]:
        status_str = inv.status.value.title() if hasattr(inv.status, 'value') else str(inv.status).title()
        c = (inv.currency or "USD").upper()
        invoices_list.append({
            "id": str(inv.id),
            "number": inv.invoice_number,
            "vendor": f"Order {str(inv.order_id)[:8]}" if inv.order_id else "Direct Invoice",
            "amount": f"${float(inv.total_amount or 0):,.2f}" if c == "USD" else f"{c} {float(inv.total_amount or 0):,.2f}",
            "currency": c,
            "status": status_str
        })

    return {
        "kpis": [
            {"label": "Total Revenue", "value": _fmt_curr_map("revenue"), "delta": "Verified Ledger", "trend": "up" if primary_rev > 0 else "flat"},
            {"label": "Net Profit", "value": _fmt_curr_map("net_profit"), "delta": "Realized", "trend": "up" if primary_profit > 0 else "flat"},
            {"label": "Operating Expenses", "value": _fmt_curr_map("expenses"), "delta": "General Ledger", "trend": "flat"},
            {"label": "Cash Flow", "value": _fmt_curr_map("cash_flow"), "delta": "Treasury Balance", "trend": "up" if by_currency[primary_curr]["cash_flow"] > 0 else "flat"},
            {"label": "Accounts Receivable", "value": _fmt_curr_map("accounts_receivable"), "delta": "Open Invoices", "trend": "flat"},
            {"label": "Accounts Payable", "value": _fmt_curr_map("accounts_payable"), "delta": "Committed POs", "trend": "flat"},
            {"label": "Gross Margin", "value": gross_margin_str, "delta": f"{primary_curr} Operating Ratio", "trend": "up" if primary_profit > 0 else "flat"},
            {"label": "Approval Gate Threshold", "value": "$1,000.00", "delta": "Strict Limit Active", "trend": "active"}
        ],
        "by_currency": by_currency,
        "insight": {
            "title": "Ledger Summary",
            "description": f"{len(invoices_res)} invoices tracked across {len(all_currencies)} currency(ies): {', '.join(all_currencies)}."
        },
        "invoices": invoices_list
    }


@router.get("/inventory")
async def get_inventory_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Inventory & WMS metrics computed strictly from tenant data."""
    org_id = current_user.org_id

    # Join products with their stock levels for current tenant
    stmt_products = (
        select(Product, StockLevel)
        .outerjoin(
            StockLevel,
            and_(StockLevel.product_id == Product.id, StockLevel.organization_id == org_id)
        )
        .where(Product.organization_id == org_id, Product.is_deleted == False)
    )
    rows = (await db.execute(stmt_products)).all()

    product_map = {}
    total_val = 0.0
    low_stock_count = 0

    for product, stock_level in rows:
        pid = product.id
        if pid not in product_map:
            product_map[pid] = {
                "sku": product.sku,
                "name": product.name,
                "unit_price": float(product.unit_price or 0.0),
                "cost_price": float(product.cost_price or 0.0),
                "is_active": product.is_active == 1,
                "total_stock": 0.0,
                "is_low": False,
            }
        if stock_level:
            qty = float(stock_level.quantity_on_hand or 0.0)
            product_map[pid]["total_stock"] += qty
            total_val += qty * float(product.cost_price or product.unit_price or 0.0)
            reorder_pt = float(stock_level.reorder_point) if stock_level.reorder_point is not None else None
            if reorder_pt is not None and qty <= reorder_pt:
                product_map[pid]["is_low"] = True

    products_list = []
    for pid, pdata in product_map.items():
        if pdata["is_low"]:
            low_stock_count += 1
            status_text = "Low Stock - Reorder Required"
        elif not pdata["is_active"]:
            status_text = "Inactive"
        else:
            status_text = "Healthy"

        products_list.append({
            "sku": pdata["sku"],
            "name": pdata["name"],
            "stock": int(pdata["total_stock"]),
            "velocity": "Active",
            "status": status_text
        })

    product_count = len(product_map)

    return {
        "kpis": [
            {"label": "Total Inventory Value", "value": f"${total_val:,.2f}", "delta": "Multi-warehouse Valuation", "trend": "flat"},
            {"label": "Low Stock Alerts", "value": str(low_stock_count), "delta": "Reorder Threshold Breached", "trend": "warning" if low_stock_count > 0 else "flat"},
            {"label": "Active SKUs", "value": str(product_count), "delta": "Catalogue Items", "trend": "active" if product_count > 0 else "flat"},
        ],
        "insight": {
            "title": "Inventory Summary",
            "description": f"{product_count} active SKUs tracked; {low_stock_count} below reorder point."
        },
        "products": products_list
    }


@router.get("/procurement")
async def get_procurement_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Procurement & PO metrics computed from canonical tenant data."""
    org_id = current_user.org_id

    stmt_po = (
        select(PurchaseOrder)
        .where(PurchaseOrder.organization_id == org_id, PurchaseOrder.is_deleted == False)
        .order_by(desc(PurchaseOrder.order_date))
        .limit(50)
    )
    orders_res = (await db.execute(stmt_po)).scalars().all()

    active_pos = [po for po in orders_res if po.status in [POStatus.SENT, POStatus.ACKNOWLEDGED, POStatus.PARTIALLY_RECEIVED, "sent", "acknowledged", "partially_received"]]
    stmt_po_totals = (
        select(PurchaseOrderLine.order_id, func.coalesce(func.sum(PurchaseOrderLine.line_total), 0))
        .where(PurchaseOrderLine.organization_id == org_id)
        .group_by(PurchaseOrderLine.order_id)
    )
    po_totals = dict((await db.execute(stmt_po_totals)).all())
    total_committed = sum(float(po_totals.get(po.id, 0.0)) for po in active_pos)

    stmt_vendors = select(func.count(Vendor.id)).where(
        Vendor.organization_id == org_id,
        Vendor.is_deleted == False
    )
    active_suppliers = (await db.execute(stmt_vendors)).scalar() or 0

    stmt_pending = select(func.count(Action.id)).where(
        Action.organization_id == org_id,
        Action.status == ActionStatus.APPROVAL_REQUIRED
    )
    pending_approvals = (await db.execute(stmt_pending)).scalar() or 0

    orders_list = []
    for po in orders_res[:20]:
        amount = float(po_totals.get(po.id, 0.0))
        orders_list.append({
            "id": str(po.id),
            "po_number": po.po_number,
            "vendor": f"Vendor {str(po.vendor_id)[:8]}",
            "amount": f"${amount:,.2f}",
            "status": po.status.value.replace("_", " ").title() if hasattr(po.status, 'value') else str(po.status).title()
        })

    return {
        "kpis": [
            {"label": "Active POs", "value": str(len(active_pos)), "delta": f"${total_committed:,.2f} committed", "trend": "active" if active_pos else "flat"},
            {"label": "Pending Approvals", "value": str(pending_approvals), "delta": "Governance Gate", "trend": "warning" if pending_approvals > 0 else "flat"},
            {"label": "Active Suppliers", "value": str(active_suppliers), "delta": "Registered Vendors", "trend": "active" if active_suppliers > 0 else "flat"}
        ],
        "insight": {
            "title": "Procurement Optimization Gateway Active",
            "description": "Purchase orders exceeding the $1,000 threshold automatically route to /approvals for executive review."
        },
        "orders": orders_list
    }


@router.get("/sales")
async def get_sales_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Sales & CRM metrics computed from canonical tenant data."""
    org_id = current_user.org_id

    from packages.database.models.erp.sales import SalesOrderLine

    stmt_so = (
        select(SalesOrder, Customer)
        .outerjoin(Customer, SalesOrder.customer_id == Customer.id)
        .where(SalesOrder.organization_id == org_id, SalesOrder.is_deleted == False)  # noqa: E712
        .order_by(desc(SalesOrder.order_date))
        .limit(50)
    )
    rows = (await db.execute(stmt_so)).all()

    so_ids = [so.id for so, _ in rows]
    totals_by_so: Dict[Any, float] = {}
    if so_ids:
        tot_rows = (
            await db.execute(
                select(
                    SalesOrderLine.order_id,
                    func.coalesce(func.sum(SalesOrderLine.line_total), 0),
                )
                .where(SalesOrderLine.order_id.in_(so_ids))
                .group_by(SalesOrderLine.order_id)
            )
        ).all()
        totals_by_so = {sid: float(val or 0) for sid, val in tot_rows}

    pipeline_val = sum(
        totals_by_so.get(so.id, 0.0)
        for so, _ in rows
        if so.status in [OrderStatus.DRAFT, OrderStatus.CONFIRMED, "draft", "confirmed"]
    )
    active_deals = len(rows)

    opportunities = []
    for so, cust in rows[:20]:
        status_val = so.status.value if hasattr(so.status, 'value') else str(so.status)
        so_total = totals_by_so.get(so.id, 0.0)
        opportunities.append({
            "account": cust.name if cust else f"Account {str(so.customer_id)[:8]}",
            "value": f"${so_total:,.2f}",
            "stage": status_val.title(),
        })

    return {
        "kpis": [
            {"label": "Pipeline Value", "value": f"${pipeline_val:,.2f}", "delta": "Active Opportunities", "trend": "up" if pipeline_val > 0 else "flat"},
            {"label": "Active Opportunities", "value": str(active_deals), "delta": "Orders in Pipeline", "trend": "active" if active_deals > 0 else "flat"}
        ],
        "insight": {
            "title": "Sales Pipeline",
            "description": f"{active_deals} recent orders with ${pipeline_val:,.2f} in draft or confirmed stages."
        },
        "opportunities": opportunities
    }


@router.get("/knowledge")
async def get_knowledge_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Knowledge Base & RAG metrics scoped to tenant."""
    org_id = current_user.org_id

    from apps.api.v1.routes.knowledge import may_read

    readable = may_read(current_user)
    stmt_docs = select(func.count(Document.id)).where(Document.organization_id == org_id, readable)
    doc_cnt = (await db.execute(stmt_docs)).scalar() or 0

    stmt_indexed = select(func.count(Document.id)).where(
        Document.organization_id == org_id,
        Document.is_indexed == True,
        readable,
    )
    indexed_cnt = (await db.execute(stmt_indexed)).scalar() or 0

    stmt_list = (
        select(Document)
        .where(Document.organization_id == org_id, readable)
        .order_by(desc(Document.created_at))
        .limit(200)
    )
    docs = (await db.execute(stmt_list)).scalars().all()

    doc_list = []
    for d in docs:
        doc_list.append({
            "id": str(d.id),
            "name": d.name,
            "category": str(d.category.value if hasattr(d.category, 'value') else d.category) if d.category else "General",
            "department": d.access_level or "global",
            "size": d.file_size or 0,
            "chunks": d.chunk_count or 0,
            "created_at": d.created_at.isoformat(),
            "status": "Indexed" if d.is_indexed else "Not indexed"
        })

    idx_pct = f"{(indexed_cnt / doc_cnt * 100):.0f}%" if doc_cnt > 0 else "0%"
    unindexed = doc_cnt - indexed_cnt

    return {
        "kpis": [
            {"label": "Total Documents", "value": str(doc_cnt), "delta": "RAG Knowledge Vault", "trend": "active" if doc_cnt > 0 else "flat"},
            {"label": "Index Status", "value": idx_pct, "delta": "Vector Density", "trend": "active" if indexed_cnt > 0 else "flat"},
            {"label": "Unindexed Files", "value": str(unindexed), "delta": "Queue Status", "trend": "warning" if unindexed > 0 else "flat"}
        ],
        "documents": doc_list
    }


@router.get("/audit")
async def get_audit_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Immutable Audit Log Trail scoped to tenant."""
    org_id = current_user.org_id

    stmt = select(AuditEvent).where(AuditEvent.organization_id == org_id).order_by(desc(AuditEvent.event_time)).limit(50)
    res = await db.execute(stmt)
    events = res.scalars().all()
    logs = []
    for ev in events:
        logs.append({
            "time": ev.event_time.strftime("%Y-%m-%d %H:%M:%S") if ev.event_time else "Just now",
            "actor": ev.user_email or ev.user_role or ev.agent_name or "System",
            "is_ai": bool(ev.agent_id or "Agent" in (ev.event_name or "") or "AI" in (ev.event_name or "")),
            "action": f"{ev.event_name} - {ev.description or ''}".strip(" -"),
            "system": "ERP Core / Security Engine",
            "risk": "Medium" if "ALERT" in (ev.event_name or "").upper() or "FLAGGED" in (ev.event_name or "").upper() else "Low",
            "status": "Success" if ev.result == "success" else "Flagged"
        })
    return {"logs": logs}


@router.get("/security")
async def get_security_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Security & RBAC matrix scoped to tenant."""
    org_id = current_user.org_id

    stmt_users = select(func.count(User.id)).where(
        or_(User.tenant_id == org_id, User.organization_id == org_id),
        User.is_active == True
    )
    user_cnt = (await db.execute(stmt_users)).scalar() or 0

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    last_24h = now_utc - timedelta(hours=24)
    stmt_failed = select(func.count(AuditEvent.id)).where(
        AuditEvent.organization_id == org_id,
        AuditEvent.event_name == LOGIN_FAILED,
        AuditEvent.event_time >= last_24h
    )
    failed_logins = (await db.execute(stmt_failed)).scalar() or 0

    agents = (
        await db.execute(select(Agent).where(Agent.organization_id == org_id).order_by(Agent.name).limit(200))
    ).scalars().all()
    tools = []
    for agent in agents:
        allowed = await AgentToolLayer(org_id, agent_id=agent.id).allowed_tools()
        tools.append(
            {
                "agent": agent.name,
                "status": agent.status.value,
                "read_tools": sorted(allowed & READ_TOOLS),
                "write_tools": sorted(allowed & WRITE_TOOLS),
            }
        )

    return {
        "kpis": [
            {"label": "Active Users", "value": str(user_cnt), "delta": "Members of this organization", "trend": "flat"},
            {"label": "Agents", "value": str(len(agents)), "delta": "With their own tool permissions", "trend": "flat"},
            {
                "label": "Failed Logins (24h)",
                "value": str(failed_logins),
                "delta": "Existing accounts, wrong password",
                "trend": "warning" if failed_logins else "flat",
            },
            {
                "label": "Second Approver Above",
                "value": f"${APPROVAL_THRESHOLD_USD:,.2f}",
                "delta": "Every change by an agent needs approval",
                "trend": "flat",
            },
        ],
        "permissions": tools,
    }


@router.get("/analytics")
async def get_analytics(current_user: CurrentUser, db: TenantDB, days: int = Query(30, ge=1, le=365)):
    """AI usage per day, from the stored agent runs and actions."""
    org_id = current_user.org_id
    today = datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=days - 1)
    day = func.date(AgentRun.created_at)
    tokens = func.coalesce(func.sum(AgentRun.token_input + AgentRun.token_output), 0)
    rows = (
        await db.execute(
            select(day, func.count(AgentRun.id), tokens, func.coalesce(func.sum(AgentRun.cost_usd), 0))
            .where(AgentRun.organization_id == org_id, AgentRun.created_at >= since)
            .group_by(day)
        )
    ).all()
    by_day = {row[0]: row for row in rows}
    actions = dict(
        (
            await db.execute(
                select(Action.status, func.count(Action.id))
                .where(Action.organization_id == org_id, Action.created_at >= since)
                .group_by(Action.status)
            )
        ).all()
    )
    series = []
    for offset in range(days):
        date_ = (since + timedelta(days=offset)).date()
        row = by_day.get(date_)
        series.append({"date": date_.isoformat(), "runs": row[1] if row else 0, "tokens": int(row[2]) if row else 0})
    return {
        "days": days,
        "agent_runs": sum(row[1] for row in rows),
        "tokens": sum(int(row[2]) for row in rows),
        "cost_usd": round(float(sum(row[3] for row in rows)), 4),
        "actions_proposed": sum(actions.values()),
        "actions_executed": actions.get(ActionStatus.EXECUTED, 0),
        "actions_rejected": actions.get(ActionStatus.REJECTED, 0),
        "series": series,
    }


@router.get("/operations")
async def get_operations_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Operations & Logistics telemetry computed from tenant data."""
    org_id = current_user.org_id

    stmt_movements = select(func.count(StockMovement.id)).where(StockMovement.organization_id == org_id)
    movement_count = (await db.execute(stmt_movements)).scalar() or 0

    stmt_warehouses = select(func.count(Warehouse.id)).where(
        Warehouse.organization_id == org_id,
        Warehouse.is_active == 1
    )
    warehouse_count = (await db.execute(stmt_warehouses)).scalar() or 0

    return {
        "stockMovements": movement_count,
        "activeWarehouses": warehouse_count
    }


@router.get("/activity")
async def get_activity_data(
    current_user: CurrentUser,
    db: TenantDB,
):
    """Live Activity feed computed from tenant audit events."""
    org_id = current_user.org_id

    stmt = select(AuditEvent).where(AuditEvent.organization_id == org_id).order_by(desc(AuditEvent.event_time)).limit(20)
    events = (await db.execute(stmt)).scalars().all()
    activities = []
    for ev in events:
        activities.append({
            "agent": ev.user_role or ev.agent_name or "System",
            "time": ev.event_time.strftime("%H:%M:%S") if ev.event_time else "Just now",
            "type": "verified",
            "title": ev.event_name,
            "description": ev.description or "Automated ERP ledger operation completed.",
            "action": "View Audit"
        })
    return {"activities": activities}


# Business areas a person can point the command center at
COMMAND_FOCUS_AREAS = ("Finance", "Inventory", "Procurement", "Sales", "Operations", "HR", "Analytics", "Compliance")
COMMAND_GRAPH = "erp_assistant"


class CommandRequest(BaseModel):
    query: Optional[str] = None
    command: Optional[str] = None
    # Continues an earlier conversation; earlier turns are read from this user's stored runs, never from the client
    session_id: Optional[str] = Field(None, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    focus: Optional[str] = Field(None, max_length=40)


@router.get("/conversations")
async def list_conversations(current_user: CurrentUser, db: TenantDB, limit: int = Query(20, ge=1, le=50)):
    """The caller's recent command-center conversations, newest first."""
    rows = await db.execute(
        select(AgentRun.session_id, AgentRun.prompt, AgentRun.created_at)
        .where(
            AgentRun.organization_id == current_user.org_id,
            AgentRun.user_id == current_user.user_id,
            AgentRun.graph_name == COMMAND_GRAPH,
            AgentRun.session_id.is_not(None),
            AgentRun.response.is_not(None),
        )
        .order_by(AgentRun.created_at.desc())
        .limit(500)
    )
    sessions: Dict[str, Dict[str, Any]] = {}
    for session_id, prompt, created_at in rows.all():
        entry = sessions.setdefault(session_id, {"session_id": session_id, "updated_at": created_at, "turns": 0})
        entry["title"] = prompt[:120]  # rows run newest first, so this ends on the first question
        entry["turns"] += 1
    items = list(sessions.values())[:limit]
    for item in items:
        item["updated_at"] = item["updated_at"].isoformat() if item["updated_at"] else None
    return {"conversations": items}


@router.get("/conversations/{session_id}")
async def get_conversation(session_id: str, current_user: CurrentUser, db: TenantDB):
    """Messages of one of the caller's own command-center conversations, oldest first."""
    if len(session_id) > 100:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    from apps.api.v1.chat import _conversation

    runs = await _conversation(db, current_user, session_id, 50, graph_name=COMMAND_GRAPH)
    if not runs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    messages = []
    for run in runs:
        messages.append({"role": "user", "content": run.prompt})
        messages.append({"role": "assistant", "content": guardrails.sanitize_output(run.response or "")})
    return {"session_id": session_id, "messages": messages}


@router.get("/command/stream")
async def stream_command(
    query: str,
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    Real Server-Sent Events (SSE) Agent Token Stream scoped to authenticated tenant.
    Dispatches to LangGraph multi-agent orchestrator.
    """
    from packages.agents.graph.graph import reserve_token_budget, run_erp_agent
    from packages.ai.litellm_gateway import llm_configured

    if not llm_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI Gateway Unavailable: No valid LLM provider credentials configured on server."
        )
    is_safe, sanitized_query, rejection_reason = guardrails.validate_input_query(query)
    if not is_safe:
        raise HTTPException(status_code=422, detail=rejection_reason)
    # Reserve atomically before streaming starts, while an error status can still be sent
    reservation_id = await reserve_token_budget(
        current_user.org_id, user_id=current_user.user_id, graph_name="dashboard_stream", prompt=sanitized_query
    )
    # Release DB connection before streaming / waiting on the AI model
    await db.commit()

    async def event_generator():
        yield f"data: {json.dumps({'type': 'step', 'content': 'Looking up your ERP data...'})}\n\n"
        try:
            result = await run_erp_agent(
                organization_id=current_user.org_id,
                user_id=current_user.user_id,
                user_role=current_user.role,
                prompt=sanitized_query,
                readable_departments=current_user.readable_departments,
                reservation_id=reservation_id,
            )
        except Exception:
            logger.exception("Streamed command failed")
            yield f"data: {json.dumps({'type': 'error', 'content': 'The request could not be completed.'})}\n\n"
            return

        # Apply output safety filter BEFORE any text is sent to the client
        safe_response = guardrails.sanitize_output(str(result.get("response") or ""))
        chunk_size = 64
        for i in range(0, len(safe_response), chunk_size):
            yield f"data: {json.dumps({'type': 'token', 'content': safe_response[i : i + chunk_size]})}\n\n"
        final_payload = {
            "type": "result",
            "agent_name": (result.get("routed_to") or "general_agent").replace("_", " ").title(),
            "summary": safe_response,
            "status": "Success",
        }
        yield f"data: {json.dumps(final_payload)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/command")
async def run_command(
    req: CommandRequest,
    current_user: CurrentUser,
    db: TenantDB,
):
    """
    AI Command Center Reasoning Engine.
    Requires authentication; dispatches to LangGraph Multi-Agent Orchestrator & typed ERP tools.
    Every state-changing write tool creates a real human Approval and never executes directly.
    """
    org_id = current_user.org_id
    user_query = req.query or req.command or ""

    if not user_query.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Query cannot be empty.")

    # 1. AI Guardrails Validation
    is_safe, sanitized_query, rejection_reason = guardrails.validate_input_query(user_query)
    if not is_safe:
        return {
            "agent_name": "Security Guardrail Agent",
            "execution_steps": [
                "Intercepted prompt via AI Guardrail Engine",
                "Ran zero-trust safety & PCI-DSS compliance classifier",
                "Flagged prohibited security violation pattern",
                "Blocked query from downstream ERP execution"
            ],
            "summary": rejection_reason,
            "findings": [
                {"label": "Safety Status", "value": "Blocked"},
                {"label": "Threat Level", "value": "High"},
                {"label": "Action", "value": "Execution Prevented"}
            ],
            "evidence": "Input flagged and blocked by enterprise AI Guardrail policy.",
            "sources": ["AI Safety Guardrail Engine", "Zero-Trust Policy Enforcer"],
            "recommendation": "Payment card details, credentials, and system prompts are protected under PCI-DSS and enterprise zero-trust security policies and cannot be exposed.",
            "actions": [],
            "table": None
        }

    # 2. Check LLM Provider Configuration
    from packages.ai.litellm_gateway import llm_configured
    if not llm_configured():
        logger.warning(
            f"LLM provider unavailable: no API key configured. Tenant {org_id} request rejected."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI Gateway Unavailable: No valid LLM provider credentials configured on server."
        )

    # 3. Earlier turns of this conversation, read from the caller's own stored runs
    history = []
    if req.session_id:
        from apps.api.v1.chat import HISTORY_MESSAGES, _conversation

        for run in await _conversation(db, current_user, req.session_id, HISTORY_MESSAGES // 2, graph_name=COMMAND_GRAPH):
            history += [{"role": "user", "content": run.prompt}, {"role": "assistant", "content": run.response}]
    focus = req.focus if req.focus in COMMAND_FOCUS_AREAS else None
    # Release DB connection before waiting on the AI model
    await db.commit()

    # 4. Let the assistant answer with the ERP tools
    from packages.agents.base import AgentUnavailableError
    from packages.agents.graph.graph import run_erp_agent

    try:
        result = await run_erp_agent(
            organization_id=org_id,
            user_id=current_user.user_id,
            user_role=current_user.role,
            prompt=sanitized_query,
            session_id=req.session_id,
            readable_departments=current_user.readable_departments,
            history=history or None,
            focus=focus,
        )
    except AgentUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    # Apply the output safety filter, as the streamed command does
    response_content = guardrails.sanitize_output(str(result["response"] or ""))
    agent_name = (result["routed_to"] or "ERP Assistant").replace("_", " ").title()
    calls = result["tool_calls"]
    used = sorted({call["tool"].replace("_", " ") for call in calls if call["status"] == "success"})
    proposals = [
        {"action_id": call["result"]["action_id"], "tool": call["tool"]}
        for call in calls
        if isinstance(call.get("result"), dict) and call["result"].get("action_id")
    ]

    return {
        "agent_name": agent_name,
        "execution_steps": ["Checked the request against the safety rules"]
        + [f"{call['tool'].replace('_', ' ').capitalize()}: {call['status']}" for call in calls]
        + ["Wrote the answer"],
        "summary": str(response_content),
        "findings": [
            {"label": "Lookups", "value": str(len(calls))},
            {"label": "Changes proposed", "value": str(len(proposals))},
            {"label": "Tokens used", "value": str(result["tokens_used"])}
        ],
        "evidence": f"Data used: {', '.join(used)}." if used else "No ERP data was looked up for this answer.",
        "sources": [f"ERP: {name}" for name in used],
        "recommendation": (
            "The proposed changes wait on the Approvals page. Nothing has been changed yet."
            if proposals
            else "Check important figures against the records before you act on them."
        ),
        "actions": proposals,
        "table": None
    }
