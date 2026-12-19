"""
Sales Service.

Enforces business logic for customer lifecycle, orders, invoice generation & validation, and payment reconciliation.
"""

from decimal import Decimal
from typing import Optional, List, Dict, Any
from uuid import UUID
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.sales import (
    Customer, CustomerReturn, CreditNote, Refund, SalesOrder, Invoice, Payment, OrderStatus, InvoiceStatus
)
from packages.database.models.erp.inventory import MovementType, Product
from packages.erp import ledger
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.repositories.sales_repo import (
    SalesRepository
)
from packages.erp.validation import ErpValidationError, to_amount


class SalesService:

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = SalesRepository(session)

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
        customer = await self.repo.create_customer(
            organization_id=organization_id,
            name=name,
            email=email,
            phone=phone,
            billing_address=billing_address,
            shipping_address=shipping_address,
            credit_limit=credit_limit,
            currency=currency,
        )
        await self.session.commit()
        return customer

    async def list_customers(
        self,
        organization_id: UUID,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Customer]:
        return await self.repo.list_customers(
            organization_id, page=page, page_size=page_size, search=search, active_only=active_only
        )

    async def count_customers(
        self, organization_id: UUID, search: Optional[str] = None, active_only: bool = False
    ) -> int:
        return await self.repo.count_customers(organization_id, search=search, active_only=active_only)

    async def update_customer(self, customer_id: UUID, **fields) -> Optional[Customer]:
        customer = await self.repo.update_customer(customer_id, **fields)
        if not customer:
            return None
        await self.session.commit()
        return customer

    async def archive_customer(self, customer_id: UUID) -> Optional[Customer]:
        return await self.update_customer(customer_id, is_active=0)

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
        order = await self.repo.create_sales_order(
            organization_id=organization_id,
            customer_id=customer_id,
            order_number=order_number,
            order_date=order_date,
            lines=lines,
            expected_delivery_date=expected_delivery_date,
            notes=notes,
            currency=currency,
        )
        await self.session.commit()
        await self.session.refresh(order, ["lines"])
        return order

    async def _change_order(self, order_id: UUID, status: OrderStatus) -> SalesOrder:
        order = await self.repo.update_order_status(order_id, status)
        if not order:
            raise ValueError(f"Sales order {order_id} not found")
        return order

    async def confirm_sales_order(self, order_id: UUID) -> SalesOrder:
        order = await self._change_order(order_id, OrderStatus.CONFIRMED)
        await self.session.commit()
        return order

    async def cancel_sales_order(self, order_id: UUID) -> SalesOrder:
        order = await self._change_order(order_id, OrderStatus.CANCELLED)
        await self.session.commit()
        return order

    async def deliver_sales_order(self, order_id: UUID) -> SalesOrder:
        order = await self._change_order(order_id, OrderStatus.DELIVERED)
        await self.session.commit()
        return order

    async def ship_sales_order(
        self,
        organization_id: UUID,
        order_id: UUID,
        warehouse_id: UUID,
        shipped_by_id: Optional[UUID] = None,
        lines: Optional[List[Dict[str, Any]]] = None,
    ) -> SalesOrder:
        """Ship all remaining goods or a partial set of line quantities from one warehouse and post COGS."""
        await self.session.execute(
            select(SalesOrder.id).where(SalesOrder.id == order_id).with_for_update()
        )
        order = await self.repo.get_sales_order(order_id, reread=True)
        if not order or order.organization_id != organization_id:
            raise ValueError(f"Sales order {order_id} not found")
        if order.status not in (OrderStatus.CONFIRMED, OrderStatus.PARTIALLY_SHIPPED):
            raise ErpValidationError(f"Order {order.order_number} is {order.status.value} and cannot be shipped.")

        line_map = {l.id: l for l in order.lines}
        if lines:
            to_ship = []
            for item in lines:
                lid = item["order_line_id"]
                if lid not in line_map:
                    raise ErpValidationError(f"Order line {lid} does not belong to order {order.order_number}.")
                qty = to_amount(item["quantity"], "Ship quantity")
                so_line = line_map[lid]
                remaining = so_line.quantity - (so_line.quantity_shipped or Decimal("0"))
                if qty > remaining:
                    raise ErpValidationError(
                        f"Ship quantity {qty} exceeds remaining quantity {remaining} on line {lid}."
                    )
                to_ship.append((so_line, qty))
        else:
            to_ship = [
                (l, l.quantity - (l.quantity_shipped or Decimal("0")))
                for l in sorted(order.lines, key=lambda item: str(item.product_id))
                if l.quantity - (l.quantity_shipped or Decimal("0")) > 0
            ]
            if not to_ship:
                raise ErpValidationError(f"Order {order.order_number} has nothing left to ship.")

        inventory = InventoryRepository(self.session)
        cost_by_currency: Dict[str, Decimal] = {}
        for so_line, qty in sorted(to_ship, key=lambda pair: str(pair[0].product_id)):
            await inventory.adjust_stock(
                organization_id=organization_id,
                product_id=so_line.product_id,
                warehouse_id=warehouse_id,
                delta=-qty,
                movement_type=MovementType.ISSUE,
                reference=order.order_number,
                notes=f"Shipped for order {order.order_number}",
                created_by_id=shipped_by_id,
            )
            prev_shipped = so_line.quantity_shipped or Decimal("0")
            so_line.quantity_shipped = prev_shipped + qty
            prod_row = (
                await self.session.execute(
                    select(Product.cost_price, Product.currency).where(Product.id == so_line.product_id)
                )
            ).one()
            unit_cost, prod_curr = Decimal(str(prod_row[0] or 0)), (prod_row[1] or "USD").upper()
            if so_line.unit_cost_shipped is None or prev_shipped == 0:
                so_line.unit_cost_shipped = unit_cost
            else:
                # Weighted average shipped cost across partial shipments
                so_line.unit_cost_shipped = (
                    (Decimal(str(so_line.unit_cost_shipped)) * prev_shipped + unit_cost * qty)
                    / (prev_shipped + qty)
                )
            so_line.cost_currency = prod_curr
            cost_by_currency[prod_curr] = cost_by_currency.get(prod_curr, Decimal("0")) + qty * unit_cost

        all_shipped = all((l.quantity_shipped or Decimal("0")) >= l.quantity for l in order.lines)
        order.status = OrderStatus.SHIPPED if all_shipped else OrderStatus.PARTIALLY_SHIPPED

        for curr, cost in cost_by_currency.items():
            await ledger.post(
                self.session,
                organization_id,
                entry_date=date.today(),
                description=f"Goods shipped for order {order.order_number}",
                reference=f"shipment:{order.id}:{curr}",
                currency=curr,
                lines=[(ledger.COST_OF_SALES, cost, Decimal("0")), (ledger.INVENTORY, Decimal("0"), cost)],
                created_by_id=shipped_by_id,
            )
        await self.session.commit()
        return order

    async def issue_invoice(self, organization_id: UUID, invoice_id: UUID, user_id: Optional[UUID] = None) -> Invoice:
        invoice = await self.repo.issue_invoice(organization_id, invoice_id, user_id)
        await self.session.commit()
        return invoice

    async def void_invoice(self, organization_id: UUID, invoice_id: UUID, user_id: Optional[UUID] = None) -> Invoice:
        invoice = await self.repo.void_invoice(organization_id, invoice_id, user_id)
        await self.session.commit()
        return invoice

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
        invoice = await self.repo.create_invoice(
            organization_id=organization_id,
            invoice_number=invoice_number,
            issue_date=issue_date,
            due_date=due_date,
            lines=lines,
            order_id=order_id,
            total_amount=total_amount,
            currency=currency,
            notes=notes,
            customer_id=customer_id,
        )
        await self.session.commit()
        await self.session.refresh(invoice, ["lines", "payments"])
        return invoice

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
        payment = await self.repo.record_payment(
            organization_id=organization_id,
            invoice_id=invoice_id,
            amount=amount,
            payment_date=payment_date,
            method=method,
            reference=reference,
            notes=notes,
            recorded_by_id=recorded_by_id,
        )
        await self.session.commit()
        return payment

    async def list_sales_orders(
        self,
        organization_id: UUID,
        status: Optional[OrderStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[SalesOrder]:
        return await self.repo.list_sales_orders(
            organization_id, status=status, page=page, page_size=page_size, search=search
        )

    async def count_sales_orders(
        self, organization_id: UUID, status: Optional[OrderStatus] = None, search: Optional[str] = None
    ) -> int:
        return await self.repo.count_sales_orders(organization_id, status=status, search=search)

    async def list_invoices(
        self,
        organization_id: UUID,
        status: Optional[InvoiceStatus] = None,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
    ) -> List[Invoice]:
        return await self.repo.list_invoices(
            organization_id, status=status, page=page, page_size=page_size, search=search
        )

    async def count_invoices(
        self, organization_id: UUID, status: Optional[InvoiceStatus] = None, search: Optional[str] = None
    ) -> int:
        return await self.repo.count_invoices(organization_id, status=status, search=search)

    async def create_credit_note(self, **kwargs) -> CreditNote:
        cn = await self.repo.create_credit_note(**kwargs)
        await self.session.commit()
        return cn

    async def list_credit_notes(self, organization_id: UUID, page: int = 1, page_size: int = 20) -> List[CreditNote]:
        return await self.repo.list_credit_notes(organization_id, page=page, page_size=page_size)

    async def issue_credit_note(self, organization_id: UUID, credit_note_id: UUID, user_id: Optional[UUID] = None) -> CreditNote:
        cn = await self.repo.issue_credit_note(organization_id, credit_note_id, user_id)
        await self.session.commit()
        return cn

    async def record_refund(self, **kwargs) -> Refund:
        refund = await self.repo.record_refund(**kwargs)
        await self.session.commit()
        return refund

    async def ar_aging_report(self, organization_id: UUID, as_of: Optional[date] = None) -> Dict[str, Any]:
        return await self.repo.ar_aging_report(organization_id, as_of=as_of)

    async def create_customer_return(self, **kwargs) -> CustomerReturn:
        ret = await self.repo.create_customer_return(**kwargs)
        await self.session.commit()
        return ret
