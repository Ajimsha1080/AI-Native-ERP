"""
Sales domain models.

Tables: customers, sales_orders, sales_order_lines, invoices, invoice_lines, payments

Business rules:
  - SalesOrderLine.line_total == quantity * unit_price  (enforced in service, checked in DB)
  - Invoice.total_amount == sum(InvoiceLine.line_total)  (enforced in service)
  - Order status is a state machine: draft → confirmed → shipped → delivered
  - Invoice status: draft → sent → paid | overdue | void
"""

from enum import Enum as PyEnum
from sqlalchemy import (
    Column, String, Text, Numeric, Date, Integer,
    ForeignKey, CheckConstraint, Index, Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import relationship

from packages.database.models.base import Base, SoftDeleteMixin


class OrderStatus(str, PyEnum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    PARTIALLY_SHIPPED = "partially_shipped"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class InvoiceStatus(str, PyEnum):
    DRAFT = "draft"
    SENT = "sent"
    PAID = "paid"
    OVERDUE = "overdue"
    VOID = "void"


class Customer(SoftDeleteMixin, Base):
    """A customer (B2B or B2C) belonging to a tenant organisation."""
    __tablename__ = "customers"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)
    billing_address = Column(Text, nullable=True)
    shipping_address = Column(Text, nullable=True)
    credit_limit = Column(Numeric(15, 2), nullable=True)
    currency = Column(String(3), nullable=False, default="USD")
    is_active = Column(Integer, nullable=False, default=1, server_default="1")

    # Relationships
    sales_orders = relationship("SalesOrder", back_populates="customer")

    __table_args__ = (
        Index("ix_customer_organization", "organization_id"),
        Index("ix_customer_email", "email"),
    )


class SalesOrder(SoftDeleteMixin, Base):
    """
    A sales order from a customer.

    Status flows: draft → confirmed → shipped → delivered
    Cancellation is allowed from draft or confirmed.
    """
    __tablename__ = "sales_orders"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    customer_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    order_number = Column(String(50), nullable=False)
    order_date = Column(Date, nullable=False)
    expected_delivery_date = Column(Date, nullable=True)
    status = Column(
        SAEnum(OrderStatus, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=OrderStatus.DRAFT,
    )
    notes = Column(Text, nullable=True)
    currency = Column(String(3), nullable=False, default="USD")

    # Relationships
    customer = relationship("Customer", back_populates="sales_orders")
    lines = relationship("SalesOrderLine", back_populates="order", cascade="all, delete-orphan")
    invoices = relationship("Invoice", back_populates="order")

    __table_args__ = (
        Index("ix_sales_order_organization", "organization_id"),
        Index("ix_sales_order_customer", "customer_id"),
        Index("ix_sales_order_status", "status"),
    )


class SalesOrderLine(Base):
    """A line item on a sales order."""
    __tablename__ = "sales_order_lines"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("sales_orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    quantity = Column(Numeric(15, 4), nullable=False)
    quantity_shipped = Column(Numeric(15, 4), nullable=False, default=0, server_default="0")
    unit_cost_shipped = Column(Numeric(15, 4), nullable=True)
    cost_currency = Column(String(3), nullable=True)
    unit_price = Column(Numeric(15, 4), nullable=False)
    # line_total is stored (not computed) to preserve historical pricing
    # The service enforces line_total == quantity * unit_price before saving
    line_total = Column(Numeric(15, 4), nullable=False)
    description = Column(Text, nullable=True)

    # Relationships
    order = relationship("SalesOrder", back_populates="lines")
    product = relationship("Product", back_populates="sales_order_lines")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="chk_sol_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="chk_sol_unit_price"),
        CheckConstraint("line_total >= 0", name="chk_sol_line_total"),
        Index("ix_sales_order_line_order", "order_id"),
        Index("ix_sales_order_line_product", "product_id"),
    )


class Invoice(SoftDeleteMixin, Base):
    """
    A billing document issued against a sales order.

    total_amount must equal the sum of all InvoiceLine.line_total values plus tax_amount.
    This is enforced by the sales service before committing.
    """
    __tablename__ = "invoices"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("sales_orders.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    customer_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    invoice_number = Column(String(50), nullable=False)
    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=False)
    status = Column(
        SAEnum(InvoiceStatus, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=InvoiceStatus.DRAFT,
    )
    # Includes tax_amount
    total_amount = Column(Numeric(15, 2), nullable=False)
    tax_amount = Column(Numeric(15, 2), nullable=False, default=0, server_default="0")
    currency = Column(String(3), nullable=False, default="USD")
    notes = Column(Text, nullable=True)

    # Relationships
    order = relationship("SalesOrder", back_populates="invoices")
    lines = relationship("InvoiceLine", back_populates="invoice", cascade="all, delete-orphan")
    payments = relationship("Payment", back_populates="invoice")

    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="chk_invoice_total_non_negative"),
        Index("ix_invoice_organization", "organization_id"),
        Index("ix_invoice_order", "order_id"),
        Index("ix_invoice_status", "status"),
    )


class InvoiceLine(Base):
    """A line item on an invoice."""
    __tablename__ = "invoice_lines"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invoice_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    description = Column(Text, nullable=False)
    quantity = Column(Numeric(15, 4), nullable=False)
    unit_price = Column(Numeric(15, 4), nullable=False)
    line_total = Column(Numeric(15, 4), nullable=False)  # Without tax
    tax_rate = Column(Numeric(6, 3), nullable=False, default=0, server_default="0")  # Percent

    # Relationships
    invoice = relationship("Invoice", back_populates="lines")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="chk_invoice_line_quantity_positive"),
        CheckConstraint("line_total >= 0", name="chk_invoice_line_total"),
        Index("ix_invoice_line_invoice", "invoice_id"),
    )


class Payment(Base):
    """A payment received against an invoice."""
    __tablename__ = "payments"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invoice_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("invoices.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = Column(Numeric(15, 2), nullable=False)
    payment_date = Column(Date, nullable=False)
    method = Column(String(50), nullable=False)   # cash, bank_transfer, card, etc.
    reference = Column(String(255), nullable=True) # Bank reference / transaction id
    notes = Column(Text, nullable=True)

    # Relationships
    invoice = relationship("Invoice", back_populates="payments")

    __table_args__ = (
        CheckConstraint("amount > 0", name="chk_payment_amount_positive"),
        Index("ix_payment_organization", "organization_id"),
        Index("ix_payment_invoice", "invoice_id"),
    )


class CreditNoteStatus(str, PyEnum):
    DRAFT = "draft"
    ISSUED = "issued"
    REFUNDED = "refunded"
    VOID = "void"


class CreditNote(SoftDeleteMixin, Base):
    """A credit note issued against a customer / invoice."""
    __tablename__ = "credit_notes"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invoice_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("invoices.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    customer_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    credit_note_number = Column(String(50), nullable=False)
    issue_date = Column(Date, nullable=False)
    status = Column(
        SAEnum(CreditNoteStatus, values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=CreditNoteStatus.DRAFT,
    )
    total_amount = Column(Numeric(15, 2), nullable=False)
    tax_amount = Column(Numeric(15, 2), nullable=False, default=0, server_default="0")
    currency = Column(String(3), nullable=False, default="USD")
    reason = Column(Text, nullable=True)

    invoice = relationship("Invoice")
    customer = relationship("Customer")
    lines = relationship("CreditNoteLine", back_populates="credit_note", cascade="all, delete-orphan")
    refunds = relationship("Refund", back_populates="credit_note")

    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="chk_cn_total_non_negative"),
        Index("ix_cn_organization", "organization_id"),
        Index("ix_cn_invoice", "invoice_id"),
        Index("ix_cn_status", "status"),
    )


class CreditNoteLine(Base):
    """A line item on a credit note."""
    __tablename__ = "credit_note_lines"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credit_note_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("credit_notes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    description = Column(Text, nullable=False)
    quantity = Column(Numeric(15, 4), nullable=False)
    unit_price = Column(Numeric(15, 4), nullable=False)
    line_total = Column(Numeric(15, 4), nullable=False)
    tax_rate = Column(Numeric(6, 3), nullable=False, default=0, server_default="0")

    credit_note = relationship("CreditNote", back_populates="lines")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="chk_cnl_quantity_positive"),
        CheckConstraint("line_total >= 0", name="chk_cnl_line_total"),
        Index("ix_cnl_credit_note", "credit_note_id"),
    )


class Refund(Base):
    """A cash/bank refund issued against a credit note."""
    __tablename__ = "refunds"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credit_note_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("credit_notes.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    amount = Column(Numeric(15, 2), nullable=False)
    refund_date = Column(Date, nullable=False)
    method = Column(String(50), nullable=False)
    reference = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)

    credit_note = relationship("CreditNote", back_populates="refunds")

    __table_args__ = (
        CheckConstraint("amount > 0", name="chk_refund_amount_positive"),
        Index("ix_refund_organization", "organization_id"),
        Index("ix_refund_credit_note", "credit_note_id"),
    )


class CustomerReturn(Base):
    """Goods returned by a customer against a sales order."""
    __tablename__ = "customer_returns"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sales_order_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("sales_orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    warehouse_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
    )

    return_number = Column(String(50), nullable=False)
    return_date = Column(Date, nullable=False)
    reason = Column(Text, nullable=True)

    lines = relationship("CustomerReturnLine", back_populates="customer_return", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_cr_organization", "organization_id"),
        Index("ix_cr_sales_order", "sales_order_id"),
    )


class CustomerReturnLine(Base):
    """A line item on a customer return."""
    __tablename__ = "customer_return_lines"

    organization_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    return_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("customer_returns.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sales_order_line_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("sales_order_lines.id", ondelete="RESTRICT"),
        nullable=False,
    )
    product_id = Column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )

    quantity = Column(Numeric(15, 4), nullable=False)

    customer_return = relationship("CustomerReturn", back_populates="lines")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="chk_crl_quantity_positive"),
        Index("ix_crl_return", "return_id"),
    )
