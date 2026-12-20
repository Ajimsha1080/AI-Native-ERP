"""
Sales repository.

Handles data access for Customers, SalesOrders, SalesOrderLines, Invoices, InvoiceLines, Payments.
Enforces business rules:
- Sales order line total calculation
- Invoice total calculation and matching sum of invoice lines
- Order and invoice state transitions
"""

from decimal import Decimal
from typing import Optional, List, Dict, Any
from uuid import UUID
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.sales import (
    Customer,
    CustomerReturn,
    CustomerReturnLine,
    CreditNote,
    CreditNoteLine,
    CreditNoteStatus,
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    OrderStatus,
    Payment,
    Refund,
    SalesOrder,
    SalesOrderLine,
)

from packages.database.models.erp.accounting import JournalEntry
from packages.database.models.erp.inventory import MovementType, Product
from packages.erp import ledger
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.validation import ErpValidationError, require_in_tenant, to_amount


ORDER_TRANSITIONS = {
    OrderStatus.DRAFT: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.PARTIALLY_SHIPPED, OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.PARTIALLY_SHIPPED: {OrderStatus.PARTIALLY_SHIPPED, OrderStatus.SHIPPED},
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}


class InvoiceMismatchError(Exception):
    """Raised when invoice total amount does not equal sum of lines."""
    def __init__(self, invoice_id: Optional[UUID], calculated_total: Decimal, line_sum: Decimal):
        self.invoice_id = invoice_id
        self.calculated_total = calculated_total
        self.line_sum = line_sum
        super().__init__(
            f"Invoice {invoice_id or 'new'} total ({calculated_total}) does not match line sum ({line_sum})"
        )


class SalesRepository:

    def __init__(self, session: AsyncSession):
        self._session = session

    # ── Customers ─────────────────────────────────────────────

    async def create_customer(
        self,
        organization_id: UUID,
        name: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        billing_address: Optional[str] = None,
        shipping_address: Optional[str] = None,
        credit_limit: Optional[Decimal] = None,
        currency: str = "USD",
    ) -> Customer:
        customer = Customer(
            organization_id=organization_id,
            name=name,
            email=email,
            phone=phone,
            billing_address=billing_address,
            shipping_address=shipping_address,
            credit_limit=credit_limit,
            currency=currency,
        )
        self._session.add(customer)
        await self._session.flush()
        return customer

    async def get_customer(self, customer_id: UUID) -> Optional[Customer]:
        result = await self._session.execute(
            select(Customer).where(Customer.id == customer_id, Customer.is_deleted == False)
        )
        return result.scalar_one_or_none()

    def _customer_filters(self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False):
        filters = [Customer.organization_id == organization_id, Customer.is_deleted == False]
        if active_only:
            filters.append(Customer.is_active == 1)
        if search:
            term = f"%{search.strip()}%"
            filters.append(or_(Customer.name.ilike(term), Customer.email.ilike(term)))
        return filters

    async def count_customers(
        self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False
    ) -> int:
        filters = self._customer_filters(organization_id, search=search, active_only=active_only)
        return int((await self._session.execute(select(func.count(Customer.id)).where(*filters))).scalar_one())

    async def list_customers(
        self,
        organization_id: UUID,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Customer]:
        offset = (page - 1) * page_size
        filters = self._customer_filters(organization_id, search=search, active_only=active_only)
        result = await self._session.execute(
            select(Customer)
            .where(*filters)
            .offset(offset)
            .limit(page_size)
            .order_by(Customer.name)
        )
        return list(result.scalars().all())

    async def update_customer(self, customer_id: UUID, **fields) -> Optional[Customer]:
        customer = await self.get_customer(customer_id)
        if not customer:
            return None
        for k, v in fields.items():
            setattr(customer, k, v)
        await self._session.flush()
        return customer

    # ── Sales Orders ──────────────────────────────────────────

    async def create_sales_order(
        self,
        organization_id: UUID,
        customer_id: UUID,
        order_number: str,
        order_date: date,
        lines: List[Dict[str, Any]],
        expected_delivery_date: Optional[date] = None,
        notes: Optional[str] = None,
        currency: str = "USD",
    ) -> SalesOrder:
        if not lines:
            raise ErpValidationError("A sales order needs at least one line.")
        await require_in_tenant(self._session, Customer, organization_id, [customer_id], "Customer")
        await require_in_tenant(
            self._session, Product, organization_id, [l["product_id"] for l in lines], "Product"
        )
        order = SalesOrder(
            organization_id=organization_id,
            customer_id=customer_id,
            order_number=order_number,
            order_date=order_date,
            expected_delivery_date=expected_delivery_date,
            status=OrderStatus.DRAFT,
            notes=notes,
            currency=currency,
        )
        self._session.add(order)
        await self._session.flush()

        for l in lines:
            qty = to_amount(l["quantity"], "Quantity")
            unit_price = to_amount(l["unit_price"], "Unit price", allow_zero=True)
            line_total = qty * unit_price
            line = SalesOrderLine(
                organization_id=organization_id,
                order_id=order.id,
                product_id=l["product_id"],
                quantity=qty,
                unit_price=unit_price,
                line_total=line_total,
                description=l.get("description"),
            )
            self._session.add(line)

        await self._session.flush()
        return order

    async def get_sales_order(self, order_id: UUID, reread: bool = False) -> Optional[SalesOrder]:
        """With `reread`, values this session loaded earlier are replaced by the stored ones."""
        result = await self._session.execute(
            select(SalesOrder)
            .options(selectinload(SalesOrder.lines))
            .where(SalesOrder.id == order_id, SalesOrder.is_deleted == False)
            .execution_options(populate_existing=reread)
        )
        return result.scalar_one_or_none()

    async def update_order_status(self, order_id: UUID, new_status: OrderStatus) -> Optional[SalesOrder]:
        """Move an order along draft, confirmed, shipped, delivered; or cancel it before it is shipped."""
        await self._session.execute(select(SalesOrder.id).where(SalesOrder.id == order_id).with_for_update())
        order = await self.get_sales_order(order_id, reread=True)
        if not order:
            return None
        if new_status not in ORDER_TRANSITIONS[order.status]:
            raise ErpValidationError(
                f"Order {order.order_number} is {order.status.value} and cannot become {new_status.value}."
            )
        order.status = new_status
        await self._session.flush()
        return order

    async def count_sales_orders(
        self, organization_id: UUID, status: Optional[OrderStatus] = None, search: Optional[str] = None
    ) -> int:
        q = select(func.count(SalesOrder.id)).where(
            SalesOrder.organization_id == organization_id, SalesOrder.is_deleted == False
        )
        if status:
            q = q.where(SalesOrder.status == status)
        if search:
            q = q.where(SalesOrder.order_number.ilike(f"%{search.strip()}%"))
        return int((await self._session.execute(q)).scalar_one())

    async def list_sales_orders(
        self,
        organization_id: UUID,
        status: Optional[OrderStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[SalesOrder]:
        offset = (page - 1) * page_size
        q = select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.organization_id == organization_id, SalesOrder.is_deleted == False)
        if status:
            q = q.where(SalesOrder.status == status)
        if search:
            q = q.where(SalesOrder.order_number.ilike(f"%{search.strip()}%"))
        q = q.offset(offset).limit(page_size).order_by(SalesOrder.order_date.desc())
        result = await self._session.execute(q)
        return list(result.scalars().all())

    # ── Invoices ──────────────────────────────────────────────

    async def create_invoice(
        self,
        organization_id: UUID,
        invoice_number: str,
        issue_date: date,
        due_date: date,
        lines: List[Dict[str, Any]],
        order_id: Optional[UUID] = None,
        total_amount: Optional[Decimal] = None,
        currency: str = "USD",
        notes: Optional[str] = None,
        customer_id: Optional[UUID] = None,
    ) -> Invoice:
        if not lines:
            raise ErpValidationError("An invoice needs at least one line.")
        if due_date < issue_date:
            raise ErpValidationError("The due date is before the issue date.")
        if order_id:
            await require_in_tenant(self._session, SalesOrder, organization_id, [order_id], "Sales order")
            order_customer = (
                await self._session.execute(select(SalesOrder.customer_id).where(SalesOrder.id == order_id))
            ).scalar_one()
            if customer_id and customer_id != order_customer:
                raise ErpValidationError("The invoice and the sales order have different customers.")
            customer_id = order_customer
        elif customer_id:
            await require_in_tenant(self._session, Customer, organization_id, [customer_id], "Customer")
        line_sum = tax_sum = Decimal("0")
        prepared_lines = []
        for l in lines:
            qty = to_amount(l["quantity"], "Quantity")
            unit_price = to_amount(l["unit_price"], "Unit price", allow_zero=True)
            lt = qty * unit_price
            rate = to_amount(l.get("tax_rate") or 0, "Tax rate", allow_zero=True)
            if rate > 100:
                raise ErpValidationError("Tax rate must be a percentage between 0 and 100.")
            line_sum += lt
            tax_sum += lt * rate / 100
            prepared_lines.append((l.get("description", ""), qty, unit_price, lt, rate))

        tax = ledger.money(tax_sum)
        calculated = ledger.money(line_sum) + tax
        final_total = total_amount if total_amount is not None else calculated
        if final_total != calculated:
            raise InvoiceMismatchError(None, final_total, calculated)

        invoice = Invoice(
            organization_id=organization_id,
            order_id=order_id,
            customer_id=customer_id,
            invoice_number=invoice_number,
            issue_date=issue_date,
            due_date=due_date,
            status=InvoiceStatus.DRAFT,
            total_amount=final_total,
            tax_amount=tax,
            currency=currency,
            notes=notes,
        )
        self._session.add(invoice)
        await self._session.flush()

        for desc, qty, unit_price, lt, rate in prepared_lines:
            inv_line = InvoiceLine(
                organization_id=organization_id,
                invoice_id=invoice.id,
                description=desc,
                quantity=qty,
                unit_price=unit_price,
                line_total=lt,
                tax_rate=rate,
            )
            self._session.add(inv_line)

        await self._session.flush()
        return invoice

    async def _locked_invoice(self, organization_id: UUID, invoice_id: UUID) -> Invoice:
        await self._session.execute(select(Invoice.id).where(Invoice.id == invoice_id).with_for_update())
        invoice = await self.get_invoice(invoice_id, reread=True)
        if not invoice or invoice.organization_id != organization_id:
            raise ValueError(f"Invoice {invoice_id} not found")
        return invoice

    async def _post_invoice_entry(
        self,
        invoice: Invoice,
        entry_date: date,
        created_by_id: Optional[UUID],
    ) -> None:
        total, tax = invoice.total_amount, invoice.tax_amount
        await ledger.post(
            self._session,
            invoice.organization_id,
            entry_date=entry_date,
            description=f"Invoice {invoice.invoice_number}",
            reference=f"invoice:{invoice.id}",
            currency=invoice.currency,
            lines=[
                (ledger.RECEIVABLE, total, Decimal("0")),
                (ledger.REVENUE, Decimal("0"), total - tax),
                (ledger.SALES_TAX, Decimal("0"), tax),
            ],
            created_by_id=created_by_id,
        )

    async def issue_invoice(
        self, organization_id: UUID, invoice_id: UUID, issued_by_id: Optional[UUID] = None
    ) -> Invoice:
        """Draft to sent. The customer owes the amount from now on, so it is posted to the ledger."""
        invoice = await self._locked_invoice(organization_id, invoice_id)
        if invoice.status != InvoiceStatus.DRAFT:
            raise ErpValidationError(f"Invoice {invoice.invoice_number} is already {invoice.status.value}.")
        await self._post_invoice_entry(invoice, invoice.issue_date, issued_by_id)
        for payment in invoice.payments:  # Recorded before invoices were posted to the ledger
            await self._post_payment(invoice, payment, issued_by_id)
        invoice.status = InvoiceStatus.SENT
        await self._session.flush()
        return invoice

    async def void_invoice(
        self, organization_id: UUID, invoice_id: UUID, voided_by_id: Optional[UUID] = None
    ) -> Invoice:
        """Cancel an unpaid invoice and reverse its ledger entry."""
        invoice = await self._locked_invoice(organization_id, invoice_id)
        if invoice.status in (InvoiceStatus.PAID, InvoiceStatus.VOID):
            raise ErpValidationError(f"Invoice {invoice.invoice_number} is already {invoice.status.value}.")
        if invoice.payments:
            raise ErpValidationError(f"Invoice {invoice.invoice_number} has payments and cannot be voided.")
        entries = await self._session.execute(
            select(JournalEntry.id).where(
                JournalEntry.organization_id == organization_id,
                JournalEntry.reference == f"invoice:{invoice.id}",
                JournalEntry.reversal_of_id.is_(None),
            )
        )
        for entry_id in entries.scalars().all():
            await ledger.reverse(self._session, organization_id, entry_id, date.today(), voided_by_id)
        invoice.status = InvoiceStatus.VOID
        await self._session.flush()
        return invoice

    async def _post_payment(
        self,
        invoice: Invoice,
        payment: Payment,
        created_by_id: Optional[UUID],
        entry_date: Optional[date] = None,
    ) -> None:
        await ledger.post(
            self._session,
            invoice.organization_id,
            entry_date=entry_date or payment.payment_date,
            description=f"Payment for invoice {invoice.invoice_number}",
            reference=f"payment:{payment.id}",
            currency=invoice.currency,
            lines=[
                (ledger.CASH, payment.amount, Decimal("0")),
                (ledger.RECEIVABLE, Decimal("0"), payment.amount),
            ],
            created_by_id=created_by_id,
        )

    async def get_invoice(self, invoice_id: UUID, reread: bool = False) -> Optional[Invoice]:
        """With `reread`, values this session loaded earlier are replaced by the stored ones."""
        result = await self._session.execute(
            select(Invoice)
            .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
            .where(Invoice.id == invoice_id, Invoice.is_deleted == False)
            .execution_options(populate_existing=reread)
        )
        return result.scalar_one_or_none()

    async def count_invoices(
        self, organization_id: UUID, status: Optional[InvoiceStatus] = None, search: Optional[str] = None
    ) -> int:
        q = select(func.count(Invoice.id)).where(
            Invoice.organization_id == organization_id, Invoice.is_deleted == False
        )
        if status:
            q = q.where(Invoice.status == status)
        if search:
            q = q.where(Invoice.invoice_number.ilike(f"%{search.strip()}%"))
        return int((await self._session.execute(q)).scalar_one())

    async def list_invoices(
        self,
        organization_id: UUID,
        status: Optional[InvoiceStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[Invoice]:
        offset = (page - 1) * page_size
        q = select(Invoice).options(selectinload(Invoice.lines), selectinload(Invoice.payments)).where(Invoice.organization_id == organization_id, Invoice.is_deleted == False)
        if status:
            q = q.where(Invoice.status == status)
        if search:
            q = q.where(Invoice.invoice_number.ilike(f"%{search.strip()}%"))
        q = q.offset(offset).limit(page_size).order_by(Invoice.issue_date.desc())
        result = await self._session.execute(q)
        return list(result.scalars().all())

    # ── Payments ──────────────────────────────────────────────

    async def record_payment(
        self,
        organization_id: UUID,
        invoice_id: UUID,
        amount: Decimal,
        payment_date: date,
        method: str,
        reference: Optional[str] = None,
        notes: Optional[str] = None,
        recorded_by_id: Optional[UUID] = None,
    ) -> Payment:
        # Locked, so that two simultaneous payments cannot both see the same balance.
        invoice = await self._locked_invoice(organization_id, invoice_id)
        if invoice.status in (InvoiceStatus.PAID, InvoiceStatus.VOID):
            raise ErpValidationError(f"Invoice {invoice.invoice_number} is already {invoice.status.value}.")
        amount = to_amount(amount, "Payment amount")
        credited = await self._invoice_credit_notes_total(
            organization_id, invoice_id, statuses=(CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED)
        )
        outstanding = max(
            Decimal("0"),
            invoice.total_amount - sum((p.amount for p in invoice.payments), Decimal("0")) - credited,
        )
        if amount > outstanding:
            raise ErpValidationError(
                f"Payment of {amount} exceeds the outstanding balance of {outstanding} "
                f"on invoice {invoice.invoice_number}."
            )

        if invoice.status == InvoiceStatus.DRAFT:
            # A customer who pays has received the invoice
            await self.issue_invoice(organization_id, invoice_id, recorded_by_id)
        else:
            # Invoices sent before ledger posting existed have no invoice:<id> journal entry.
            # Post the invoice and any unposted earlier payments dated on the new payment's date.
            existing_inv_entry = (
                await self._session.execute(
                    select(JournalEntry.id).where(
                        JournalEntry.organization_id == organization_id,
                        JournalEntry.reference == f"invoice:{invoice.id}",
                        JournalEntry.reversal_of_id.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if existing_inv_entry is None:
                await self._post_invoice_entry(invoice, payment_date, recorded_by_id)
                for earlier in invoice.payments:
                    existing_pay_entry = (
                        await self._session.execute(
                            select(JournalEntry.id).where(
                                JournalEntry.organization_id == organization_id,
                                JournalEntry.reference == f"payment:{earlier.id}",
                                JournalEntry.reversal_of_id.is_(None),
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_pay_entry is None:
                        await self._post_payment(invoice, earlier, recorded_by_id, entry_date=payment_date)

        payment = Payment(
            organization_id=organization_id,
            invoice_id=invoice_id,
            amount=amount,
            payment_date=payment_date,
            method=method,
            reference=reference,
            notes=notes,
        )
        self._session.add(payment)
        await self._session.flush()
        await self._post_payment(invoice, payment, recorded_by_id)

        # Update invoice status if fully paid
        if amount == outstanding:
            invoice.status = InvoiceStatus.PAID
            await self._session.flush()

        return payment

    # ── Credit Notes & Refunds ────────────────────────────────

    async def _invoice_credit_notes_total(
        self,
        organization_id: UUID,
        invoice_id: UUID,
        statuses: Optional[tuple] = None,
        exclude_id: Optional[UUID] = None,
    ) -> Decimal:
        q = select(func.coalesce(func.sum(CreditNote.total_amount), 0)).where(
            CreditNote.organization_id == organization_id,
            CreditNote.invoice_id == invoice_id,
            CreditNote.is_deleted == False,
        )
        if statuses is not None:
            q = q.where(CreditNote.status.in_(statuses))
        else:
            q = q.where(CreditNote.status != CreditNoteStatus.VOID)
        if exclude_id is not None:
            q = q.where(CreditNote.id != exclude_id)
        return Decimal(str((await self._session.execute(q)).scalar_one() or 0))

    async def _invoice_refunds_total(self, organization_id: UUID, invoice_id: UUID) -> Decimal:
        q = (
            select(func.coalesce(func.sum(Refund.amount), 0))
            .join(CreditNote, Refund.credit_note_id == CreditNote.id)
            .where(
                Refund.organization_id == organization_id,
                CreditNote.organization_id == organization_id,
                CreditNote.invoice_id == invoice_id,
                CreditNote.is_deleted == False,
            )
        )
        return Decimal(str((await self._session.execute(q)).scalar_one() or 0))

    async def ar_aging_report(self, organization_id: UUID, as_of: Optional[date] = None) -> Dict[str, Any]:
        ref_date = as_of or date.today()
        invoices = (
            await self._session.execute(
                select(Invoice, Customer.name)
                .outerjoin(Customer, Invoice.customer_id == Customer.id)
                .options(selectinload(Invoice.payments))
                .where(
                    Invoice.organization_id == organization_id,
                    Invoice.is_deleted == False,
                    Invoice.status.in_([InvoiceStatus.SENT, InvoiceStatus.OVERDUE]),
                )
            )
        ).all()

        cn_rows = (
            await self._session.execute(
                select(CreditNote.invoice_id, func.coalesce(func.sum(CreditNote.total_amount), 0))
                .where(
                    CreditNote.organization_id == organization_id,
                    CreditNote.invoice_id.is_not(None),
                    CreditNote.is_deleted == False,
                    CreditNote.status.in_([CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED]),
                )
                .group_by(CreditNote.invoice_id)
            )
        ).all()
        credited_by_inv = {inv_id: Decimal(str(total or 0)) for inv_id, total in cn_rows}

        buckets_by_currency: Dict[str, Dict[str, Decimal]] = {}
        items = []
        for inv, cust_name in invoices:
            paid = sum((p.amount for p in inv.payments), Decimal("0"))
            credited = credited_by_inv.get(inv.id, Decimal("0"))
            outstanding = max(Decimal("0"), inv.total_amount - paid - credited)
            if outstanding <= 0:
                continue
            days_past_due = (ref_date - inv.due_date).days
            if days_past_due <= 0:
                bucket = "current"
            elif days_past_due <= 30:
                bucket = "1_30"
            elif days_past_due <= 60:
                bucket = "31_60"
            elif days_past_due <= 90:
                bucket = "61_90"
            else:
                bucket = "90_plus"
            curr = (inv.currency or "USD").upper()
            bmap = buckets_by_currency.setdefault(
                curr,
                {
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "90_plus": Decimal("0"),
                    "total": Decimal("0"),
                },
            )
            bmap[bucket] += outstanding
            bmap["total"] += outstanding
            items.append({
                "invoice_id": str(inv.id),
                "invoice_number": inv.invoice_number,
                "customer_id": str(inv.customer_id) if inv.customer_id else None,
                "customer_name": cust_name,
                "due_date": inv.due_date.isoformat(),
                "currency": curr,
                "outstanding": str(outstanding),
                "bucket": bucket,
                "days_past_due": max(0, days_past_due),
            })

        return {
            "as_of": ref_date.isoformat(),
            "by_currency": {
                curr: {k: str(v) for k, v in bmap.items()}
                for curr, bmap in buckets_by_currency.items()
            },
            "items": items,
        }

    async def create_credit_note(
        self,
        organization_id: UUID,
        credit_note_number: str,
        issue_date: date,
        customer_id: UUID,
        lines: List[Dict[str, Any]],
        invoice_id: Optional[UUID] = None,
        currency: str = "USD",
        reason: Optional[str] = None,
    ) -> CreditNote:
        if not lines:
            raise ErpValidationError("A credit note needs at least one line.")
        await require_in_tenant(self._session, Customer, organization_id, [customer_id], "Customer")

        line_sum = tax_sum = Decimal("0")
        prepared = []
        for l in lines:
            qty = to_amount(l["quantity"], "Quantity")
            unit_price = to_amount(l["unit_price"], "Unit price", allow_zero=True)
            lt = qty * unit_price
            rate = to_amount(l.get("tax_rate") or 0, "Tax rate", allow_zero=True)
            if rate > 100:
                raise ErpValidationError("Tax rate must be between 0 and 100.")
            line_sum += lt
            tax_sum += lt * rate / 100
            prepared.append((l.get("description", ""), qty, unit_price, lt, rate))

        tax = ledger.money(tax_sum)
        total = ledger.money(line_sum) + tax
        currency = (currency or "USD").upper()

        if invoice_id:
            try:
                inv = await self._locked_invoice(organization_id, invoice_id)
            except ValueError:
                raise ErpValidationError("Invoice not found.")
            if inv.customer_id and inv.customer_id != customer_id:
                raise ErpValidationError("The credit note and invoice have different customers.")
            inv_currency = (inv.currency or "USD").upper()
            if currency != inv_currency:
                raise ErpValidationError(
                    f"Credit note currency ({currency}) must match invoice currency ({inv_currency})."
                )
            existing_cn = await self._invoice_credit_notes_total(organization_id, invoice_id)
            if existing_cn + total > inv.total_amount:
                raise ErpValidationError(
                    f"Linked credit notes ({existing_cn + total}) exceed invoice total ({inv.total_amount})."
                )
        cn = CreditNote(
            organization_id=organization_id,
            invoice_id=invoice_id,
            customer_id=customer_id,
            credit_note_number=credit_note_number,
            issue_date=issue_date,
            status=CreditNoteStatus.DRAFT,
            total_amount=total,
            tax_amount=tax,
            currency=currency,
            reason=reason,
        )
        self._session.add(cn)
        await self._session.flush()
        for desc, qty, unit_price, lt, rate in prepared:
            self._session.add(
                CreditNoteLine(
                    organization_id=organization_id,
                    credit_note_id=cn.id,
                    description=desc,
                    quantity=qty,
                    unit_price=unit_price,
                    line_total=lt,
                    tax_rate=rate,
                )
            )
        await self._session.flush()
        return await self.get_credit_note(cn.id, reread=True)  # type: ignore[return-value]

    async def get_credit_note(self, credit_note_id: UUID, reread: bool = False) -> Optional[CreditNote]:
        result = await self._session.execute(
            select(CreditNote)
            .options(selectinload(CreditNote.lines), selectinload(CreditNote.refunds))
            .where(CreditNote.id == credit_note_id, CreditNote.is_deleted == False)
            .execution_options(populate_existing=reread)
        )
        return result.scalar_one_or_none()

    async def list_credit_notes(
        self, organization_id: UUID, page: int = 1, page_size: int = 20
    ) -> List[CreditNote]:
        offset = (page - 1) * page_size
        q = (
            select(CreditNote)
            .options(selectinload(CreditNote.lines), selectinload(CreditNote.refunds))
            .where(CreditNote.organization_id == organization_id, CreditNote.is_deleted == False)
            .offset(offset)
            .limit(page_size)
            .order_by(CreditNote.issue_date.desc())
        )
        return list((await self._session.execute(q)).scalars().all())

    async def issue_credit_note(
        self, organization_id: UUID, credit_note_id: UUID, issued_by_id: Optional[UUID] = None
    ) -> CreditNote:
        """Issue a credit note by posting a new reversing-style entry (never editing posted entries)."""
        await self._session.execute(select(CreditNote.id).where(CreditNote.id == credit_note_id).with_for_update())
        cn = await self.get_credit_note(credit_note_id, reread=True)
        if not cn or cn.organization_id != organization_id:
            raise ValueError(f"Credit note {credit_note_id} not found")
        if cn.status != CreditNoteStatus.DRAFT:
            raise ErpValidationError(f"Credit note {cn.credit_note_number} is already {cn.status.value}.")

        if cn.invoice_id:
            inv = await self._locked_invoice(organization_id, cn.invoice_id)
            if (cn.currency or "USD").upper() != (inv.currency or "USD").upper():
                raise ErpValidationError(
                    f"Credit note currency ({cn.currency}) must match invoice currency ({inv.currency})."
                )
            existing_issued = await self._invoice_credit_notes_total(
                organization_id,
                cn.invoice_id,
                statuses=(CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED),
                exclude_id=cn.id,
            )
            if existing_issued + cn.total_amount > inv.total_amount:
                raise ErpValidationError(
                    f"Issued credit notes ({existing_issued + cn.total_amount}) exceed invoice total ({inv.total_amount})."
                )

        total, tax = cn.total_amount, cn.tax_amount
        await ledger.post(
            self._session,
            organization_id,
            entry_date=cn.issue_date,
            description=f"Credit note {cn.credit_note_number}",
            reference=f"credit_note:{cn.id}",
            currency=cn.currency,
            lines=[
                (ledger.REVENUE, total - tax, Decimal("0")),
                (ledger.SALES_TAX, tax, Decimal("0")),
                (ledger.RECEIVABLE, Decimal("0"), total),
            ],
            created_by_id=issued_by_id,
        )
        cn.status = CreditNoteStatus.ISSUED
        if cn.invoice_id:
            inv_paid = sum((p.amount for p in inv.payments), Decimal("0"))
            if inv.status in (InvoiceStatus.SENT, InvoiceStatus.OVERDUE) and (
                inv_paid + existing_issued + cn.total_amount >= inv.total_amount
            ):
                inv.status = InvoiceStatus.PAID
        await self._session.flush()
        return cn

    async def record_refund(
        self,
        organization_id: UUID,
        credit_note_id: UUID,
        amount: Decimal,
        refund_date: date,
        method: str,
        reference: Optional[str] = None,
        notes: Optional[str] = None,
        recorded_by_id: Optional[UUID] = None,
    ) -> Refund:
        await self._session.execute(select(CreditNote.id).where(CreditNote.id == credit_note_id).with_for_update())
        cn = await self.get_credit_note(credit_note_id, reread=True)
        if not cn or cn.organization_id != organization_id:
            raise ValueError(f"Credit note {credit_note_id} not found")
        if cn.status != CreditNoteStatus.ISSUED:
            raise ErpValidationError(f"Credit note {cn.credit_note_number} must be issued before refunding.")

        amount = to_amount(amount, "Refund amount")
        if cn.invoice_id:
            inv = await self._locked_invoice(organization_id, cn.invoice_id)
            total_paid = sum((p.amount for p in inv.payments), Decimal("0"))
            total_issued_credits = await self._invoice_credit_notes_total(
                organization_id,
                cn.invoice_id,
                statuses=(CreditNoteStatus.ISSUED, CreditNoteStatus.REFUNDED),
            )
            earlier_refunds = await self._invoice_refunds_total(organization_id, cn.invoice_id)
            max_refundable = max(
                Decimal("0"),
                total_paid + total_issued_credits - inv.total_amount - earlier_refunds,
            )
            if amount > max_refundable:
                raise ErpValidationError(
                    f"Refund of {amount} exceeds the maximum refundable amount of {max_refundable} "
                    f"on invoice {inv.invoice_number} (paid={total_paid}, credited={total_issued_credits}, "
                    f"total={inv.total_amount}, refunded={earlier_refunds})."
                )
        outstanding = cn.total_amount - sum((r.amount for r in cn.refunds), Decimal("0"))
        if amount > outstanding:
            raise ErpValidationError(f"Refund of {amount} exceeds remaining credit {outstanding}.")

        refund = Refund(
            organization_id=organization_id,
            credit_note_id=cn.id,
            amount=amount,
            refund_date=refund_date,
            method=method,
            reference=reference,
            notes=notes,
        )
        self._session.add(refund)
        await self._session.flush()
        await ledger.post(
            self._session,
            organization_id,
            entry_date=refund_date,
            description=f"Refund for credit note {cn.credit_note_number}",
            reference=f"refund:{refund.id}",
            currency=cn.currency,
            lines=[
                (ledger.RECEIVABLE, amount, Decimal("0")),
                (ledger.CASH, Decimal("0"), amount),
            ],
            created_by_id=recorded_by_id,
        )
        if amount == outstanding:
            cn.status = CreditNoteStatus.REFUNDED
            await self._session.flush()
        return refund

    # ── Customer Returns ──────────────────────────────────────

    async def create_customer_return(
        self,
        organization_id: UUID,
        sales_order_id: UUID,
        warehouse_id: UUID,
        return_number: str,
        return_date: date,
        lines: List[Dict[str, Any]],
        reason: Optional[str] = None,
        created_by_id: Optional[UUID] = None,
    ) -> CustomerReturn:
        if not lines:
            raise ErpValidationError("A customer return needs at least one line.")
        await self._session.execute(
            select(SalesOrder.id).where(SalesOrder.id == sales_order_id).with_for_update()
        )
        order = await self.get_sales_order(sales_order_id, reread=True)
        if not order or order.organization_id != organization_id:
            raise ValueError(f"Sales order {sales_order_id} not found")
        if order.status not in (OrderStatus.PARTIALLY_SHIPPED, OrderStatus.SHIPPED, OrderStatus.DELIVERED):
            raise ErpValidationError("Only shipped or delivered orders can have returns.")

        so_lines = {l.id: l for l in order.lines}
        ret = CustomerReturn(
            organization_id=organization_id,
            sales_order_id=sales_order_id,
            warehouse_id=warehouse_id,
            return_number=return_number,
            return_date=return_date,
            reason=reason,
        )
        self._session.add(ret)
        await self._session.flush()

        inventory = InventoryRepository(self._session)
        cost_by_currency: Dict[str, Decimal] = {}
        for item in lines:
            line_id = item["sales_order_line_id"]
            if line_id not in so_lines:
                raise ErpValidationError(f"Sales order line {line_id} does not belong to order {order.order_number}.")
            so_line = so_lines[line_id]
            qty = to_amount(item["quantity"], "Return quantity")
            if qty > so_line.quantity_shipped:
                raise ErpValidationError(f"Return quantity {qty} exceeds shipped quantity {so_line.quantity_shipped}.")
            so_line.quantity_shipped -= qty
            if so_line.unit_cost_shipped is not None:
                unit_cost = Decimal(str(so_line.unit_cost_shipped))
                cost_curr = (so_line.cost_currency or "USD").upper()
            else:
                prod_row = (
                    await self._session.execute(
                        select(Product.cost_price, Product.currency).where(Product.id == so_line.product_id)
                    )
                ).one()
                unit_cost = Decimal(str(prod_row[0] or 0))
                cost_curr = (prod_row[1] or "USD").upper()
            cost_by_currency[cost_curr] = cost_by_currency.get(cost_curr, Decimal("0")) + qty * unit_cost

            self._session.add(
                CustomerReturnLine(
                    organization_id=organization_id,
                    return_id=ret.id,
                    sales_order_line_id=line_id,
                    product_id=so_line.product_id,
                    quantity=qty,
                )
            )
            await inventory.adjust_stock(
                organization_id=organization_id,
                product_id=so_line.product_id,
                warehouse_id=warehouse_id,
                delta=qty,
                movement_type=MovementType.RETURN,
                reference=return_number,
                notes=reason or f"Customer return for {order.order_number}",
                created_by_id=created_by_id,
            )

        for curr, cost in cost_by_currency.items():
            if cost > 0:
                await ledger.post(
                    self._session,
                    organization_id,
                    entry_date=return_date,
                    description=f"Customer return {return_number} for order {order.order_number}",
                    reference=f"return:{ret.id}:{curr}",
                    currency=curr,
                    lines=[
                        (ledger.INVENTORY, cost, Decimal("0")),
                        (ledger.COST_OF_SALES, Decimal("0"), cost),
                    ],
                    created_by_id=created_by_id,
                )
        await self._session.flush()
        result = await self._session.execute(
            select(CustomerReturn).options(selectinload(CustomerReturn.lines)).where(CustomerReturn.id == ret.id)
        )
        return result.scalar_one()
