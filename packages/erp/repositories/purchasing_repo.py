"""
Purchasing repository.

Handles data access for Vendors, PurchaseOrders, PurchaseOrderLines, GoodsReceipts, GoodsReceiptLines.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.inventory import Product, Warehouse
from packages.database.models.erp.purchasing import (
    GoodsReceipt,
    GoodsReceiptLine,
    POStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    Vendor,
    VendorBill,
    VendorBillLine,
    VendorBillStatus,
    VendorPayment,
)
from packages.erp import ledger
from packages.erp.validation import ErpValidationError, require_in_tenant, to_amount


class PurchasingRepository:

    def __init__(self, session: AsyncSession):
        self._session = session

    # ── Vendors ───────────────────────────────────────────────

    async def create_vendor(
        self,
        organization_id: UUID,
        name: str,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        address: Optional[str] = None,
        payment_terms: Optional[str] = None,
        currency: str = "USD",
        tax_id: Optional[str] = None,
    ) -> Vendor:
        vendor = Vendor(
            organization_id=organization_id,
            name=name,
            email=email,
            phone=phone,
            address=address,
            payment_terms=payment_terms,
            currency=currency,
            tax_id=tax_id,
        )
        self._session.add(vendor)
        await self._session.flush()
        return vendor

    async def get_vendor(self, vendor_id: UUID) -> Optional[Vendor]:
        result = await self._session.execute(
            select(Vendor).where(Vendor.id == vendor_id, Vendor.is_deleted == False)
        )
        return result.scalar_one_or_none()

    def _vendor_filters(self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False):
        filters = [Vendor.organization_id == organization_id, Vendor.is_deleted == False]
        if active_only:
            filters.append(Vendor.is_active == 1)
        if search:
            term = f"%{search.strip()}%"
            filters.append(or_(Vendor.name.ilike(term), Vendor.email.ilike(term)))
        return filters

    async def count_vendors(
        self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False
    ) -> int:
        filters = self._vendor_filters(organization_id, search=search, active_only=active_only)
        return int((await self._session.execute(select(func.count(Vendor.id)).where(*filters))).scalar_one())

    async def list_vendors(
        self,
        organization_id: UUID,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Vendor]:
        offset = (page - 1) * page_size
        filters = self._vendor_filters(organization_id, search=search, active_only=active_only)
        result = await self._session.execute(
            select(Vendor)
            .where(*filters)
            .offset(offset)
            .limit(page_size)
            .order_by(Vendor.name)
        )
        return list(result.scalars().all())

    async def update_vendor(self, vendor_id: UUID, **fields) -> Optional[Vendor]:
        vendor = await self.get_vendor(vendor_id)
        if not vendor:
            return None
        for k, v in fields.items():
            setattr(vendor, k, v)
        await self._session.flush()
        return vendor

    # ── Purchase Orders ───────────────────────────────────────

    async def create_purchase_order(
        self,
        organization_id: UUID,
        vendor_id: UUID,
        po_number: str,
        order_date: date,
        lines: List[Dict[str, Any]],
        expected_delivery_date: Optional[date] = None,
        notes: Optional[str] = None,
        currency: str = "USD",
        created_by_id: Optional[UUID] = None,
    ) -> PurchaseOrder:
        if not lines:
            raise ErpValidationError("A purchase order needs at least one line.")
        await require_in_tenant(self._session, Vendor, organization_id, [vendor_id], "Vendor")
        await require_in_tenant(
            self._session, Product, organization_id, [l["product_id"] for l in lines], "Product"
        )
        po = PurchaseOrder(
            organization_id=organization_id,
            vendor_id=vendor_id,
            po_number=po_number,
            order_date=order_date,
            expected_delivery_date=expected_delivery_date,
            status=POStatus.DRAFT,
            notes=notes,
            currency=currency,
            created_by_id=created_by_id,
        )
        self._session.add(po)
        await self._session.flush()

        for l in lines:
            qty = to_amount(l["quantity"], "Quantity")
            unit_cost = to_amount(l["unit_cost"], "Unit cost", allow_zero=True)
            line_total = qty * unit_cost
            po_line = PurchaseOrderLine(
                organization_id=organization_id,
                order_id=po.id,
                product_id=l["product_id"],
                quantity=qty,
                unit_cost=unit_cost,
                line_total=line_total,
            )
            self._session.add(po_line)

        await self._session.flush()
        return po

    async def get_purchase_order(self, po_id: UUID, *, for_update: bool = False) -> Optional[PurchaseOrder]:
        query = (
            select(PurchaseOrder)
            .options(selectinload(PurchaseOrder.lines), selectinload(PurchaseOrder.receipts))
            .where(PurchaseOrder.id == po_id, PurchaseOrder.is_deleted == False)
        )
        if for_update:
            query = query.with_for_update()
        result = await self._session.execute(query)
        po = result.scalar_one_or_none()
        if po is not None:
            received = await self.get_received_quantities(po.id)
            for line in po.lines:
                line.quantity_received = received.get(line.id, Decimal("0"))
        return po

    async def get_received_quantities(self, po_id: UUID) -> Dict[UUID, Decimal]:
        """Quantity already received for each line of a purchase order."""
        rows = await self._session.execute(
            select(GoodsReceiptLine.po_line_id, func.sum(GoodsReceiptLine.quantity_received))
            .join(PurchaseOrderLine, PurchaseOrderLine.id == GoodsReceiptLine.po_line_id)
            .where(PurchaseOrderLine.order_id == po_id)
            .group_by(GoodsReceiptLine.po_line_id)
        )
        return {line_id: total for line_id, total in rows}

    async def count_purchase_orders(
        self, organization_id: UUID, status: Optional[POStatus] = None, search: Optional[str] = None
    ) -> int:
        q = select(func.count(PurchaseOrder.id)).where(
            PurchaseOrder.organization_id == organization_id, PurchaseOrder.is_deleted == False
        )
        if status:
            q = q.where(PurchaseOrder.status == status)
        if search:
            q = q.where(PurchaseOrder.po_number.ilike(f"%{search.strip()}%"))
        return int((await self._session.execute(q)).scalar_one())

    async def list_purchase_orders(
        self,
        organization_id: UUID,
        status: Optional[POStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[PurchaseOrder]:
        offset = (page - 1) * page_size
        q = (
            select(PurchaseOrder)
            .options(selectinload(PurchaseOrder.lines))
            .where(PurchaseOrder.organization_id == organization_id, PurchaseOrder.is_deleted == False)
        )
        if status:
            q = q.where(PurchaseOrder.status == status)
        if search:
            q = q.where(PurchaseOrder.po_number.ilike(f"%{search.strip()}%"))
        q = q.offset(offset).limit(page_size).order_by(PurchaseOrder.order_date.desc())
        result = await self._session.execute(q)
        orders = list(result.scalars().all())
        if orders:
            po_ids = [po.id for po in orders]
            rows = await self._session.execute(
                select(GoodsReceiptLine.po_line_id, func.sum(GoodsReceiptLine.quantity_received))
                .join(PurchaseOrderLine, PurchaseOrderLine.id == GoodsReceiptLine.po_line_id)
                .where(PurchaseOrderLine.order_id.in_(po_ids))
                .group_by(GoodsReceiptLine.po_line_id)
            )
            received = {line_id: total for line_id, total in rows}
            for po in orders:
                for line in po.lines:
                    line.quantity_received = received.get(line.id, Decimal("0"))
        return orders

    # ── Goods Receipts ────────────────────────────────────────

    async def create_goods_receipt(
        self,
        organization_id: UUID,
        purchase_order_id: UUID,
        received_date: date,
        lines: List[Dict[str, Any]],
        received_by_id: Optional[UUID] = None,
        notes: Optional[str] = None,
    ) -> GoodsReceipt:
        await require_in_tenant(
            self._session, Warehouse, organization_id, [l["warehouse_id"] for l in lines], "Warehouse"
        )
        receipt = GoodsReceipt(
            organization_id=organization_id,
            purchase_order_id=purchase_order_id,
            received_date=received_date,
            received_by_id=received_by_id,
            notes=notes,
        )
        self._session.add(receipt)
        await self._session.flush()

        for l in lines:
            receipt_line = GoodsReceiptLine(
                organization_id=organization_id,
                receipt_id=receipt.id,
                po_line_id=l["po_line_id"],
                quantity_received=Decimal(str(l["quantity_received"])),
                warehouse_id=l["warehouse_id"],
            )
            self._session.add(receipt_line)

        await self._session.flush()
        return receipt

    # ── Vendor Bills & Payments ───────────────────────────────

    async def create_vendor_bill(
        self,
        organization_id: UUID,
        vendor_id: UUID,
        bill_number: str,
        bill_date: date,
        due_date: date,
        lines: List[Dict[str, Any]],
        purchase_order_id: Optional[UUID] = None,
        goods_receipt_id: Optional[UUID] = None,
        currency: str = "USD",
        notes: Optional[str] = None,
        created_by_id: Optional[UUID] = None,
    ) -> VendorBill:
        if not lines:
            raise ErpValidationError("A vendor bill needs at least one line.")
        if due_date < bill_date:
            raise ErpValidationError("The due date is before the bill date.")
        await require_in_tenant(self._session, Vendor, organization_id, [vendor_id], "Vendor")
        if purchase_order_id:
            po = await self.get_purchase_order(purchase_order_id)
            if not po or po.organization_id != organization_id:
                raise ErpValidationError("Purchase order not found.")
            if po.vendor_id != vendor_id:
                raise ErpValidationError("The vendor bill and purchase order have different vendors.")
        if goods_receipt_id:
            gr = (
                await self._session.execute(
                    select(GoodsReceipt).where(
                        GoodsReceipt.id == goods_receipt_id,
                        GoodsReceipt.organization_id == organization_id,
                    )
                )
            ).scalar_one_or_none()
            if not gr:
                raise ErpValidationError("Goods receipt not found.")
            if purchase_order_id and gr.purchase_order_id != purchase_order_id:
                raise ErpValidationError("The goods receipt belongs to a different purchase order.")

        line_sum = tax_sum = Decimal("0")
        prepared = []
        for l in lines:
            qty = to_amount(l["quantity"], "Quantity")
            unit_cost = to_amount(l["unit_cost"], "Unit cost", allow_zero=True)
            lt = qty * unit_cost
            rate = to_amount(l.get("tax_rate") or 0, "Tax rate", allow_zero=True)
            if rate > 100:
                raise ErpValidationError("Tax rate must be between 0 and 100.")
            line_sum += lt
            tax_sum += lt * rate / 100
            prepared.append((l.get("description", ""), qty, unit_cost, lt, rate, l.get("po_line_id")))

        tax = ledger.money(tax_sum)
        total = ledger.money(line_sum) + tax
        bill = VendorBill(
            organization_id=organization_id,
            vendor_id=vendor_id,
            purchase_order_id=purchase_order_id,
            goods_receipt_id=goods_receipt_id,
            bill_number=bill_number,
            bill_date=bill_date,
            due_date=due_date,
            status=VendorBillStatus.DRAFT,
            total_amount=total,
            tax_amount=tax,
            currency=currency,
            notes=notes,
            created_by_id=created_by_id,
        )
        self._session.add(bill)
        await self._session.flush()
        for desc, qty, unit_cost, lt, rate, po_line_id in prepared:
            self._session.add(
                VendorBillLine(
                    organization_id=organization_id,
                    bill_id=bill.id,
                    po_line_id=po_line_id,
                    description=desc,
                    quantity=qty,
                    unit_cost=unit_cost,
                    line_total=lt,
                    tax_rate=rate,
                )
            )
        await self._session.flush()
        return await self.get_vendor_bill(bill.id, reread=True)  # type: ignore[return-value]

    async def get_vendor_bill(self, bill_id: UUID, reread: bool = False) -> Optional[VendorBill]:
        result = await self._session.execute(
            select(VendorBill)
            .options(selectinload(VendorBill.lines), selectinload(VendorBill.payments))
            .where(VendorBill.id == bill_id, VendorBill.is_deleted == False)
            .execution_options(populate_existing=reread)
        )
        return result.scalar_one_or_none()

    async def list_vendor_bills(
        self, organization_id: UUID, status: Optional[VendorBillStatus] = None, page: int = 1, page_size: int = 20
    ) -> List[VendorBill]:
        offset = (page - 1) * page_size
        q = (
            select(VendorBill)
            .options(selectinload(VendorBill.lines), selectinload(VendorBill.payments))
            .where(VendorBill.organization_id == organization_id, VendorBill.is_deleted == False)
        )
        if status:
            q = q.where(VendorBill.status == status)
        q = q.offset(offset).limit(page_size).order_by(VendorBill.bill_date.desc())
        return list((await self._session.execute(q)).scalars().all())

    async def approve_vendor_bill(
        self, organization_id: UUID, bill_id: UUID, approver_id: UUID
    ) -> VendorBill:
        await self._session.execute(select(VendorBill.id).where(VendorBill.id == bill_id).with_for_update())
        bill = await self.get_vendor_bill(bill_id, reread=True)
        if not bill or bill.organization_id != organization_id:
            raise ValueError(f"Vendor bill {bill_id} not found")
        if bill.status not in (VendorBillStatus.DRAFT, VendorBillStatus.PENDING_APPROVAL):
            raise ErpValidationError(f"Vendor bill {bill.bill_number} is already {bill.status.value}.")

        from packages.agents.approval_service import needs_second_person
        if await needs_second_person(self._session, organization_id, bill.total_amount, bill.currency):
            if bill.created_by_id and bill.created_by_id == approver_id:
                raise ErpValidationError(
                    f"Vendor bill {bill.bill_number} exceeds the approval limit and must be approved by another person."
                )

        total, tax = bill.total_amount, bill.tax_amount
        net = total - tax
        # PO-linked bills clear Goods Received Not Invoiced (GRNI); non-PO bills debit Operating Expenses (never Inventory).
        debit_role = ledger.GRNI if bill.purchase_order_id else ledger.OPERATING_EXPENSE
        lines = [(debit_role, net, Decimal("0"))]
        if tax:
            lines.append((ledger.PURCHASE_TAX, tax, Decimal("0")))
        lines.append((ledger.PAYABLE, Decimal("0"), total))

        await ledger.post(
            self._session,
            organization_id,
            entry_date=bill.bill_date,
            description=f"Vendor bill {bill.bill_number}",
            reference=f"vendor_bill:{bill.id}",
            currency=bill.currency,
            lines=lines,
            created_by_id=approver_id,
        )
        bill.status = VendorBillStatus.APPROVED
        bill.approved_by_id = approver_id
        bill.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self._session.flush()
        return bill

    async def record_vendor_payment(
        self,
        organization_id: UUID,
        bill_id: UUID,
        amount: Decimal,
        payment_date: date,
        method: str,
        reference: Optional[str] = None,
        notes: Optional[str] = None,
        recorded_by_id: Optional[UUID] = None,
    ) -> VendorPayment:
        await self._session.execute(select(VendorBill.id).where(VendorBill.id == bill_id).with_for_update())
        bill = await self.get_vendor_bill(bill_id, reread=True)
        if not bill or bill.organization_id != organization_id:
            raise ValueError(f"Vendor bill {bill_id} not found")
        if bill.status != VendorBillStatus.APPROVED:
            raise ErpValidationError(f"Vendor bill {bill.bill_number} must be approved before payment (status={bill.status.value}).")

        amount = to_amount(amount, "Payment amount")
        outstanding = bill.total_amount - sum(p.amount for p in bill.payments)
        if amount > outstanding:
            raise ErpValidationError(f"Payment of {amount} exceeds outstanding balance {outstanding} on bill {bill.bill_number}.")

        payment = VendorPayment(
            organization_id=organization_id,
            bill_id=bill.id,
            amount=amount,
            payment_date=payment_date,
            method=method,
            reference=reference,
            notes=notes,
        )
        self._session.add(payment)
        await self._session.flush()
        await ledger.post(
            self._session,
            organization_id,
            entry_date=payment_date,
            description=f"Payment for vendor bill {bill.bill_number}",
            reference=f"vendor_payment:{payment.id}",
            currency=bill.currency,
            lines=[
                (ledger.PAYABLE, amount, Decimal("0")),
                (ledger.CASH, Decimal("0"), amount),
            ],
            created_by_id=recorded_by_id,
        )
        if amount == outstanding:
            bill.status = VendorBillStatus.PAID
            await self._session.flush()
        return payment

    async def ap_aging_report(self, organization_id: UUID, as_of: Optional[date] = None) -> Dict[str, Any]:
        ref_date = as_of or date.today()
        bills = (
            await self._session.execute(
                select(VendorBill, Vendor.name)
                .join(Vendor, VendorBill.vendor_id == Vendor.id)
                .options(selectinload(VendorBill.payments))
                .where(
                    VendorBill.organization_id == organization_id,
                    VendorBill.is_deleted == False,
                    VendorBill.status == VendorBillStatus.APPROVED,
                )
            )
        ).all()

        buckets_by_currency: Dict[str, Dict[str, Decimal]] = {}
        items = []
        for bill, vendor_name in bills:
            paid = sum((p.amount for p in bill.payments), Decimal("0"))
            outstanding = bill.total_amount - paid
            if outstanding <= 0:
                continue
            days_past_due = (ref_date - bill.due_date).days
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
            curr = (bill.currency or "USD").upper()
            bmap = buckets_by_currency.setdefault(
                curr,
                {"current": Decimal("0"), "1_30": Decimal("0"), "31_60": Decimal("0"), "61_90": Decimal("0"), "90_plus": Decimal("0"), "total": Decimal("0")},
            )
            bmap[bucket] += outstanding
            bmap["total"] += outstanding
            items.append({
                "bill_id": str(bill.id),
                "bill_number": bill.bill_number,
                "vendor_id": str(bill.vendor_id),
                "vendor_name": vendor_name,
                "due_date": bill.due_date.isoformat(),
                "currency": curr,
                "outstanding": str(outstanding),
                "days_past_due": max(0, days_past_due),
                "bucket": bucket,
            })

        return {
            "as_of": ref_date.isoformat(),
            "by_currency": {
                c: {k: str(v) for k, v in vals.items()} for c, vals in sorted(buckets_by_currency.items())
            },
            "bills": items,
        }
