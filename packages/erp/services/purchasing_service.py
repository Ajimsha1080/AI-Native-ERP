"""
Purchasing Service.

Enforces business logic for vendors, PO lifecycle, and goods receipt which creates inventory stock movements automatically.
"""

from decimal import Decimal
from typing import Optional, List, Dict, Any
from uuid import UUID
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.purchasing import (
    Vendor, PurchaseOrder, GoodsReceipt, POStatus, VendorBill, VendorBillStatus, VendorPayment
)
from packages.database.models.erp.inventory import MovementType
from packages.database.models.base import utc_now
from packages.erp import ledger
from packages.erp.repositories.purchasing_repo import PurchasingRepository
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.validation import ErpValidationError, to_amount


class PurchasingService:

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = PurchasingRepository(session)
        self.inventory_repo = InventoryRepository(session)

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
        vendor = await self.repo.create_vendor(
            organization_id=organization_id,
            name=name,
            email=email,
            phone=phone,
            address=address,
            payment_terms=payment_terms,
            currency=currency,
            tax_id=tax_id,
        )
        await self.session.commit()
        return vendor

    async def list_vendors(
        self,
        organization_id: UUID,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Vendor]:
        return await self.repo.list_vendors(
            organization_id, page=page, page_size=page_size, search=search, active_only=active_only
        )

    async def count_vendors(
        self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False
    ) -> int:
        return await self.repo.count_vendors(organization_id, search=search, active_only=active_only)

    async def update_vendor(self, vendor_id: UUID, **fields) -> Optional[Vendor]:
        vendor = await self.repo.update_vendor(vendor_id, **fields)
        if not vendor:
            return None
        await self.session.commit()
        return vendor

    async def archive_vendor(self, vendor_id: UUID) -> Optional[Vendor]:
        return await self.update_vendor(vendor_id, is_active=0)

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
        po = await self.repo.create_purchase_order(
            organization_id=organization_id,
            vendor_id=vendor_id,
            po_number=po_number,
            order_date=order_date,
            lines=lines,
            expected_delivery_date=expected_delivery_date,
            notes=notes,
            currency=currency,
            created_by_id=created_by_id,
        )
        await self.session.commit()
        await self.session.refresh(po, ["lines"])
        return po

    async def _locked_order(self, organization_id: UUID, order_id: UUID) -> PurchaseOrder:
        po = await self.repo.get_purchase_order(order_id, for_update=True)
        if not po or po.organization_id != organization_id:
            raise ValueError(f"Purchase order {order_id} not found")
        return po

    async def approve_purchase_order(
        self, organization_id: UUID, order_id: UUID, approved_by_id: UUID, limit: Optional[Decimal] = None
    ) -> PurchaseOrder:
        """Draft to sent. Above the limit of the organization, the creator cannot approve."""
        po = await self._locked_order(organization_id, order_id)
        if po.status != POStatus.DRAFT:
            raise ErpValidationError(f"Purchase order {po.po_number} is already {po.status.value}.")
        total = sum((line.line_total for line in po.lines), Decimal("0"))
        over_limit = limit is not None and (total > limit or (po.currency or "USD").upper() != "USD")
        if over_limit and po.created_by_id == approved_by_id:
            raise ErpValidationError(f"Orders above {limit:,.2f} (or in a foreign currency) must be approved by someone other than their creator.")
        po.status = POStatus.SENT
        po.approved_by_id = approved_by_id
        po.approved_at = utc_now()
        await self.session.commit()
        return po

    async def cancel_purchase_order(self, organization_id: UUID, order_id: UUID) -> PurchaseOrder:
        po = await self._locked_order(organization_id, order_id)
        if po.status not in (POStatus.DRAFT, POStatus.SENT, POStatus.ACKNOWLEDGED):
            raise ErpValidationError(f"Purchase order {po.po_number} is {po.status.value} and cannot be cancelled.")
        po.status = POStatus.CANCELLED
        await self.session.commit()
        return po

    async def receive_goods(
        self,
        organization_id: UUID,
        purchase_order_id: UUID,
        received_date: date,
        lines: List[Dict[str, Any]],
        received_by_id: Optional[UUID] = None,
        notes: Optional[str] = None,
    ) -> GoodsReceipt:
        """
        Records goods receipt AND updates inventory levels via stock movements.
        """
        po = await self.repo.get_purchase_order(purchase_order_id, for_update=True)
        if not po:
            raise ValueError(f"Purchase order {purchase_order_id} not found")
        if po.status in (POStatus.RECEIVED, POStatus.CANCELLED):
            raise ErpValidationError(f"Purchase order {po.po_number} is already {po.status.value}.")
        if po.status == POStatus.DRAFT:
            raise ErpValidationError(f"Purchase order {po.po_number} must be approved before goods are received.")
        if not lines:
            raise ErpValidationError("A goods receipt needs at least one line.")

        po_lines = {line.id: line for line in po.lines}
        received = await self.repo.get_received_quantities(po.id)
        for l in lines:
            po_line = po_lines.get(l["po_line_id"])
            if po_line is None:
                raise ErpValidationError(f"Line {l['po_line_id']} does not belong to {po.po_number}.")
            quantity = to_amount(l["quantity_received"], "Quantity received")
            received[po_line.id] = received.get(po_line.id, Decimal("0")) + quantity
            if received[po_line.id] > po_line.quantity:
                raise ErpValidationError(
                    f"Cannot receive more than ordered: {received[po_line.id]} of {po_line.quantity}."
                )

        receipt = await self.repo.create_goods_receipt(
            organization_id=organization_id,
            purchase_order_id=purchase_order_id,
            received_date=received_date,
            lines=lines,
            received_by_id=received_by_id,
            notes=notes,
        )
        for l in lines:
            await self.inventory_repo.adjust_stock(
                organization_id=organization_id,
                product_id=po_lines[l["po_line_id"]].product_id,
                warehouse_id=l["warehouse_id"],
                delta=Decimal(str(l["quantity_received"])),
                movement_type=MovementType.RECEIPT,
                reference=f"GR-{receipt.id}",
                notes=f"Goods received for PO {po.po_number}",
                created_by_id=received_by_id,
            )

        value = sum(
            (Decimal(str(l["quantity_received"])) * po_lines[l["po_line_id"]].unit_cost for l in lines), Decimal("0")
        )
        await ledger.post(
            self.session,
            organization_id,
            entry_date=received_date,
            description=f"Goods received for {po.po_number}",
            reference=f"receipt:{receipt.id}",
            currency=po.currency,
            lines=[(ledger.INVENTORY, value, Decimal("0")), (ledger.PAYABLE, Decimal("0"), value)],
            created_by_id=received_by_id,
        )

        complete = all(received.get(line.id, 0) >= line.quantity for line in po.lines)
        po.status = POStatus.RECEIVED if complete else POStatus.PARTIALLY_RECEIVED
        await self.session.commit()
        return receipt

    async def list_purchase_orders(
        self,
        organization_id: UUID,
        status: Optional[POStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[PurchaseOrder]:
        return await self.repo.list_purchase_orders(
            organization_id, status=status, page=page, page_size=page_size, search=search
        )

    async def count_purchase_orders(
        self, organization_id: UUID, status: Optional[POStatus] = None, search: Optional[str] = None
    ) -> int:
        return await self.repo.count_purchase_orders(organization_id, status=status, search=search)

    async def create_vendor_bill(self, **kwargs) -> VendorBill:
        bill = await self.repo.create_vendor_bill(**kwargs)
        await self.session.commit()
        return bill

    async def list_vendor_bills(
        self, organization_id: UUID, status: Optional[VendorBillStatus] = None, page: int = 1, page_size: int = 20
    ) -> List[VendorBill]:
        return await self.repo.list_vendor_bills(organization_id, status=status, page=page, page_size=page_size)

    async def approve_vendor_bill(self, organization_id: UUID, bill_id: UUID, approver_id: UUID) -> VendorBill:
        bill = await self.repo.approve_vendor_bill(organization_id, bill_id, approver_id)
        await self.session.commit()
        return bill

    async def record_vendor_payment(self, **kwargs) -> VendorPayment:
        payment = await self.repo.record_vendor_payment(**kwargs)
        await self.session.commit()
        return payment

    async def ap_aging_report(self, organization_id: UUID, as_of: Optional[date] = None) -> Dict[str, Any]:
        return await self.repo.ap_aging_report(organization_id, as_of=as_of)
