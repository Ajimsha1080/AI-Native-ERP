"""
Typed agent tools calling the service layer directly.
No raw SQL execution from agents.
All state-changing write operations create an Action in APPROVAL_REQUIRED and never execute directly.
"""

from typing import Dict, Any, List, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from packages.database.core import AsyncSessionLocal
from packages.database.tenant_context import set_tenant_context
from packages.erp.services.inventory_service import InventoryService
from packages.erp.services.sales_service import SalesService
from packages.erp.services.purchasing_service import PurchasingService
from packages.erp.services.accounting_service import AccountingService
from packages.database.models.erp.inventory import Product, StockLevel, Warehouse
from packages.database.models.erp.purchasing import PurchaseOrder, Vendor
from packages.database.models.erp.sales import Customer, Invoice, InvoiceStatus, Payment, SalesOrder
from packages.agents.approval_service import propose_state_changing_action


# Records a list tool returns at most. Totals come from the summary tools, which have no limit.
LIST_LIMIT = 200


# ── Inventory Tools ───────────────────────────────────────────

async def tool_get_inventory(organization_id: UUID, sku: Optional[str] = None) -> List[Dict[str, Any]]:
    """Stock on hand with product and warehouse names."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        query = (
            select(Product.id, Product.sku, Product.name, Warehouse.id, Warehouse.name, StockLevel.quantity_on_hand)
            .join(StockLevel, StockLevel.product_id == Product.id)
            .join(Warehouse, Warehouse.id == StockLevel.warehouse_id)
            .where(Product.organization_id == organization_id, Product.is_deleted == False)  # noqa: E712
            .order_by(Product.sku, Warehouse.name)
            .limit(LIST_LIMIT)
        )
        if sku:
            query = query.where(func.lower(Product.sku) == sku.strip().lower())
        rows = (await session.execute(query)).all()
        return [
            {
                "product_id": str(product_id),
                "sku": product_sku,
                "name": name,
                "warehouse_id": str(warehouse_id),
                "warehouse": warehouse,
                "quantity": float(quantity),
            }
            for product_id, product_sku, name, warehouse_id, warehouse, quantity in rows
        ]



async def tool_list_products(organization_id: UUID) -> List[Dict[str, Any]]:
    """Get list of active inventory products."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = InventoryService(session)
        products = await service.list_products(organization_id, page_size=LIST_LIMIT)
        return [
            {
                "id": str(p.id),
                "sku": p.sku,
                "name": p.name,
                "unit_price": float(p.unit_price),
                "currency": (p.currency or "USD").upper(),
            }
            for p in products
        ]


async def tool_count_records(organization_id: UUID, kind: str) -> int:
    """Number of customers or vendors."""
    model = {"customers": Customer, "vendors": Vendor}[kind]
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        result = await session.execute(
            select(func.count(model.id)).where(
                model.organization_id == organization_id, model.is_deleted == False  # noqa: E712
            )
        )
        return result.scalar_one()


async def tool_check_stock(organization_id: UUID, warehouse_id: Optional[UUID] = None) -> List[Dict[str, Any]]:
    """Check stock levels across warehouses."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = InventoryService(session)
        levels = await service.list_stock_levels(organization_id, warehouse_id=warehouse_id)
        return [{"product_id": str(l.product_id), "warehouse_id": str(l.warehouse_id), "quantity": float(l.quantity_on_hand)} for l in levels]


async def tool_adjust_stock(
    organization_id: UUID,
    product_id: UUID,
    warehouse_id: UUID,
    delta: float,
    reason: str,
    requested_by_id: Optional[UUID] = None,
) -> Dict[str, Any]:
    """
    Adjust product stock quantity.
    State-changing tool: NEVER executes directly. Creates an approval request.
    """
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        action = await propose_state_changing_action(
            session=session,
            organization_id=organization_id,
            tool_name="adjust_stock",
            inputs={
                "product_id": str(product_id),
                "warehouse_id": str(warehouse_id),
                "delta": delta,
                "reason": reason,
            },
            requested_by_id=requested_by_id,
            description=f"Stock adjustment: {delta:+g} units for product {product_id} ({reason})",
        )
        return {
            "status": "approval_required",
            "action_id": str(action.id),
            "tool_name": "adjust_stock",
            "message": "Stock adjustment requires human authorization before database execution."
        }


# ── Sales Tools ───────────────────────────────────────────────

async def tool_list_customers(organization_id: UUID) -> List[Dict[str, Any]]:
    """List customers registered with the tenant."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = SalesService(session)
        customers = await service.list_customers(organization_id, page_size=LIST_LIMIT)
        return [{"id": str(c.id), "name": c.name, "email": c.email} for c in customers]


async def tool_list_invoices(organization_id: UUID) -> List[Dict[str, Any]]:
    """List recent invoices."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = SalesService(session)
        invoices = await service.list_invoices(organization_id, page_size=LIST_LIMIT)
        return [
            {
                "id": str(i.id),
                "invoice_number": i.invoice_number,
                "status": str(i.status.value),
                "total": float(i.total_amount),
                "currency": (i.currency or "USD").upper(),
            }
            for i in invoices
        ]


def _open_invoices_query(organization_id: UUID):
    """Issued invoices with the amount still owed (after payments and issued credit notes)."""
    from packages.database.models.erp.sales import CreditNote, CreditNoteStatus

    paid = (
        select(func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.invoice_id == Invoice.id)
        .correlate(Invoice)
        .scalar_subquery()
    )
    credited = (
        select(func.coalesce(func.sum(CreditNote.total_amount), 0))
        .where(
            CreditNote.invoice_id == Invoice.id,
            CreditNote.organization_id == organization_id,
            CreditNote.is_deleted == False,  # noqa: E712
            CreditNote.status.in_([CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED]),
        )
        .correlate(Invoice)
        .scalar_subquery()
    )
    return select(Invoice, (Invoice.total_amount - paid - credited).label("outstanding")).where(
        Invoice.organization_id == organization_id,
        Invoice.is_deleted == False,  # noqa: E712
        Invoice.status.in_([InvoiceStatus.SENT, InvoiceStatus.OVERDUE]),
    )


async def tool_pending_invoices(organization_id: UUID) -> List[Dict[str, Any]]:
    """Issued invoices that are not fully paid, the earliest due first."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        rows = await session.execute(
            _open_invoices_query(organization_id).order_by(Invoice.due_date).limit(LIST_LIMIT)
        )
        return [
            {
                "id": str(invoice.id),
                "invoice_number": invoice.invoice_number,
                "status": invoice.status.value,
                "due_date": invoice.due_date.isoformat(),
                "total": float(invoice.total_amount),
                "outstanding": float(outstanding),
                "currency": invoice.currency,
            }
            for invoice, outstanding in rows
        ]


async def tool_revenue_summary(organization_id: UUID) -> Dict[str, Any]:
    """Invoiced, collected and outstanding amounts per currency, over all invoices."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        issued = [InvoiceStatus.SENT, InvoiceStatus.OVERDUE, InvoiceStatus.PAID]
        live = (
            Invoice.organization_id == organization_id,
            Invoice.is_deleted == False,  # noqa: E712
            Invoice.status.in_(issued),
        )
        invoiced = await session.execute(
            select(Invoice.currency, func.count(Invoice.id), func.sum(Invoice.total_amount))
            .where(*live)
            .group_by(Invoice.currency)
        )
        collected = await session.execute(
            select(Invoice.currency, func.sum(Payment.amount))
            .join(Payment, Payment.invoice_id == Invoice.id)
            .where(*live)
            .group_by(Invoice.currency)
        )
        paid = {currency: amount for currency, amount in collected.all()}
        from packages.database.models.erp.sales import CreditNote, CreditNoteStatus
        credit_rows = await session.execute(
            select(Invoice.currency, func.sum(CreditNote.total_amount))
            .join(CreditNote, CreditNote.invoice_id == Invoice.id)
            .where(
                *live,
                CreditNote.organization_id == organization_id,
                CreditNote.is_deleted == False,  # noqa: E712
                CreditNote.status.in_([CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED]),
            )
            .group_by(Invoice.currency)
        )
        credited = {currency: amount for currency, amount in credit_rows.all()}
        return {
            "by_currency": [
                {
                    "currency": currency,
                    "invoice_count": count,
                    "invoiced": float(total),
                    "collected": float(paid.get(currency, 0)),
                    "credited": float(credited.get(currency, 0)),
                    "outstanding": float(max(0, total - paid.get(currency, 0) - credited.get(currency, 0))),
                }
                for currency, count, total in invoiced.all()
            ]
        }


async def tool_record_payment(
    organization_id: UUID,
    invoice_id: UUID,
    amount: float,
    payment_method: str = "wire_transfer",
    requested_by_id: Optional[UUID] = None,
    currency: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Record payment against an invoice.
    State-changing tool: NEVER executes directly. Creates an approval request.
    """
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        inv = (
            await session.execute(
                select(Invoice.currency).where(
                    Invoice.id == invoice_id, Invoice.organization_id == organization_id
                )
            )
        ).scalar_one_or_none()
        resolved_currency = (currency or inv or "USD").upper()
        action = await propose_state_changing_action(
            session=session,
            organization_id=organization_id,
            tool_name="record_payment",
            inputs={
                "invoice_id": str(invoice_id),
                "amount": amount,
                "currency": resolved_currency,
                "payment_method": payment_method,
            },
            requested_by_id=requested_by_id,
            description=f"Payment disbursement of {resolved_currency} {amount:,.2f} for invoice {invoice_id}",
        )
        return {
            "status": "approval_required",
            "action_id": str(action.id),
            "tool_name": "record_payment",
            "amount": amount,
            "currency": resolved_currency,
            "message": f"Payment disbursement of {resolved_currency} {amount:,.2f} requires human approval."
        }


# ── Purchasing Tools ──────────────────────────────────────────

async def tool_list_vendors(organization_id: UUID) -> List[Dict[str, Any]]:
    """List approved vendors."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = PurchasingService(session)
        vendors = await service.list_vendors(organization_id, page_size=LIST_LIMIT)
        return [{"id": str(v.id), "name": v.name, "email": v.email} for v in vendors]


async def tool_create_purchase_order(
    organization_id: UUID,
    vendor_id: UUID,
    lines: List[Dict[str, Any]],
    requested_by_id: Optional[UUID] = None,
    currency: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create a purchase order.
    State-changing tool: NEVER executes directly. Creates an approval request.
    """
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        vendor_curr = (
            await session.execute(
                select(Vendor.currency).where(Vendor.id == vendor_id, Vendor.organization_id == organization_id)
            )
        ).scalar_one_or_none()
        resolved_currency = (currency or vendor_curr or "USD").upper()
        total_amount = sum(float(l.get("quantity", 0)) * float(l.get("unit_cost", 0)) for l in lines)
        action = await propose_state_changing_action(
            session=session,
            organization_id=organization_id,
            tool_name="create_purchase_order",
            inputs={
                "vendor_id": str(vendor_id),
                "lines": lines,
                "amount": total_amount,
                "currency": resolved_currency,
            },
            requested_by_id=requested_by_id,
            description=f"Purchase order to vendor {vendor_id} for {resolved_currency} {total_amount:,.2f}",
        )
        return {
            "status": "approval_required",
            "action_id": str(action.id),
            "tool_name": "create_purchase_order",
            "amount": total_amount,
            "currency": resolved_currency,
            "message": f"Purchase order for {resolved_currency} {total_amount:,.2f} requires human approval."
        }


async def tool_list_sales_orders(organization_id: UUID) -> List[Dict[str, Any]]:
    """Recent sales orders."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        rows = await session.execute(
            select(SalesOrder, Customer.name)
            .options(selectinload(SalesOrder.lines))
            .join(Customer, Customer.id == SalesOrder.customer_id)
            .where(SalesOrder.organization_id == organization_id, SalesOrder.is_deleted == False)  # noqa: E712
            .order_by(SalesOrder.created_at.desc())
            .limit(LIST_LIMIT)
        )
        return [
            {
                "id": str(order.id), "order_number": order.order_number, "customer": customer,
                "status": order.status.value,
                "total": float(sum((l.line_total or 0) for l in order.lines)),
                "currency": (order.currency or "USD").upper(),
            }
            for order, customer in rows
        ]


async def tool_list_purchase_orders(organization_id: UUID) -> List[Dict[str, Any]]:
    """Recent purchase orders."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        rows = await session.execute(
            select(PurchaseOrder, Vendor.name)
            .options(selectinload(PurchaseOrder.lines))
            .join(Vendor, Vendor.id == PurchaseOrder.vendor_id)
            .where(PurchaseOrder.organization_id == organization_id, PurchaseOrder.is_deleted == False)  # noqa: E712
            .order_by(PurchaseOrder.created_at.desc())
            .limit(LIST_LIMIT)
        )
        return [
            {
                "id": str(order.id), "po_number": order.po_number, "vendor": vendor,
                "status": order.status.value,
                "total": float(sum((l.line_total or 0) for l in order.lines)),
                "currency": (order.currency or "USD").upper(),
            }
            for order, vendor in rows
        ]


# ── Accounting Tools ──────────────────────────────────────────

async def tool_list_accounts(organization_id: UUID) -> List[Dict[str, Any]]:
    """List chart of accounts."""
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        service = AccountingService(session)
        accounts = await service.list_accounts(organization_id)
        return [
            {
                "id": str(a.id),
                "code": a.code,
                "name": a.name,
                "type": str(a.account_type.value),
                "currency": (a.currency or "USD").upper(),
            }
            for a in accounts
        ]


async def tool_create_journal_entry(
    organization_id: UUID,
    description: str,
    lines: List[Dict[str, Any]],
    requested_by_id: Optional[UUID] = None,
    currency: str = "USD",
) -> Dict[str, Any]:
    """
    Create a draft double-entry journal entry.
    State-changing tool: NEVER executes directly. Creates an approval request.
    """
    resolved_currency = (currency or "USD").upper()
    async with AsyncSessionLocal() as session:
        await set_tenant_context(session, organization_id)
        total_debits = sum(float(l.get("debit", 0.0) or 0.0) for l in lines)
        action = await propose_state_changing_action(
            session=session,
            organization_id=organization_id,
            tool_name="create_journal_entry",
            inputs={
                "description": description,
                "lines": lines,
                "amount": total_debits,
                "currency": resolved_currency,
            },
            requested_by_id=requested_by_id,
            description=f"Double-entry journal: {description} (Total {resolved_currency} {total_debits:,.2f})",
        )
        return {
            "status": "approval_required",
            "action_id": str(action.id),
            "tool_name": "create_journal_entry",
            "amount": total_debits,
            "currency": resolved_currency,
            "message": f"Journal entry for {resolved_currency} {total_debits:,.2f} requires human approval."
        }
