"""
Sales REST API routes.
"""

import logging
from datetime import date
from typing import Annotated, List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response, status, Query

from packages.database.models import AuditEvent, AuditEventType
from packages.database.tenant_context import TenantDB
from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role, require_role
from packages.erp.pdf import build_invoice_pdf
from packages.erp.services.sales_service import SalesService
from packages.erp.repositories.sales_repo import InvoiceMismatchError
from packages.database.models.erp.sales import OrderStatus, InvoiceStatus
from packages.schemas.erp import (
    CustomerCreate, CustomerUpdate, CustomerResponse,
    SalesOrderCreate, SalesOrderResponse,
    InvoiceCreate, InvoiceResponse,
    PaymentCreate, PaymentResponse, ApprovalPending, ShipOrderRequest,
    CreditNoteCreate, CreditNoteResponse, RefundCreate, RefundResponse,
    CustomerReturnCreate, CustomerReturnResponse,
)

logger = logging.getLogger("api.sales")
from packages.agents.approval_service import needs_second_person
from packages.erp.repositories.inventory_repo import InsufficientStockError
from apps.api.v1.second_person import request_second_person

Manager = Annotated[UserTokenPayload, Depends(require_min_role("manager"))]

router = APIRouter(prefix="/sales", tags=["Sales"])


@router.post("/customers", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
async def create_customer(
    body: CustomerCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    return await service.create_customer(
        organization_id=current_user.org_id,
        name=body.name,
        email=body.email,
        phone=body.phone,
        billing_address=body.billing_address,
        shipping_address=body.shipping_address,
        credit_limit=body.credit_limit,
        currency=body.currency,
    )


@router.get("/customers", response_model=List[CustomerResponse])
async def list_customers(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
    active_only: bool = Query(False),
):
    service = SalesService(db)
    total = await service.count_customers(current_user.org_id, search=search, active_only=active_only)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_customers(
        current_user.org_id, page=page, page_size=page_size, search=search, active_only=active_only
    )


@router.patch("/customers/{customer_id}", response_model=CustomerResponse)
async def update_customer(
    customer_id: UUID,
    body: CustomerUpdate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    existing = await service.repo.get_customer(customer_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    changes = body.model_dump(exclude_unset=True)
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Customer updated",
        description=f"Updated customer {existing.name}: {', '.join(sorted(changes)) or 'none'}",
    ))
    return await service.update_customer(customer_id, **changes)


@router.post("/customers/{customer_id}/archive", response_model=CustomerResponse)
async def archive_customer(
    customer_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    existing = await service.repo.get_customer(customer_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Customer archived",
        description=f"Archived customer {existing.name}",
    ))
    return await service.archive_customer(customer_id)


@router.post("/orders", response_model=SalesOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_sales_order(
    body: SalesOrderCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    return await service.create_sales_order(
        organization_id=current_user.org_id,
        customer_id=body.customer_id,
        order_number=body.order_number,
        order_date=body.order_date,
        lines=[l.model_dump() for l in body.lines],
        expected_delivery_date=body.expected_delivery_date,
        notes=body.notes,
        currency=body.currency,
    )


@router.post("/orders/{order_id}/confirm", response_model=SalesOrderResponse)
async def confirm_sales_order(
    order_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    try:
        return await service.confirm_sales_order(order_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/orders/{order_id}/ship", response_model=SalesOrderResponse)
async def ship_sales_order(order_id: UUID, body: ShipOrderRequest, current_user: Manager, db: TenantDB):
    """Take all or selected goods from a warehouse and post their cost."""
    try:
        return await SalesService(db).ship_sales_order(
            current_user.org_id,
            order_id,
            body.warehouse_id,
            current_user.user_id,
            lines=[l.model_dump() for l in body.lines] if body.lines else None,
        )
    except InsufficientStockError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/orders/{order_id}/deliver", response_model=SalesOrderResponse)
async def deliver_sales_order(order_id: UUID, current_user: Manager, db: TenantDB):
    try:
        return await SalesService(db).deliver_sales_order(order_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/orders/{order_id}/cancel", response_model=SalesOrderResponse)
async def cancel_sales_order(order_id: UUID, current_user: Manager, db: TenantDB):
    try:
        return await SalesService(db).cancel_sales_order(order_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/orders", response_model=List[SalesOrderResponse])
async def list_sales_orders(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    status: Optional[OrderStatus] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
):
    service = SalesService(db)
    total = await service.count_sales_orders(current_user.org_id, status=status, search=search)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_sales_orders(
        current_user.org_id, status=status, page=page, page_size=page_size, search=search
    )


@router.post("/invoices", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    body: InvoiceCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = SalesService(db)
    try:
        return await service.create_invoice(
            organization_id=current_user.org_id,
            invoice_number=body.invoice_number,
            issue_date=body.issue_date,
            due_date=body.due_date,
            lines=[l.model_dump() for l in body.lines],
            order_id=body.order_id,
            total_amount=body.total_amount,
            currency=body.currency,
            notes=body.notes,
            customer_id=body.customer_id,
        )
    except InvoiceMismatchError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.get("/invoices/{invoice_id}/pdf")
async def download_invoice_pdf(invoice_id: UUID, current_user: CurrentUser, db: TenantDB):
    service = SalesService(db)
    inv = await service.repo.get_invoice(invoice_id)
    if not inv or inv.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found")
    customer = await service.repo.get_customer(inv.customer_id) if inv.customer_id else None
    pdf_bytes = build_invoice_pdf(inv, customer.name if customer else "")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="invoice-{inv.invoice_number}.pdf"'},
    )


@router.post("/invoices/{invoice_id}/send", response_model=InvoiceResponse)
async def send_invoice(invoice_id: UUID, current_user: Manager, db: TenantDB):
    """Mark a draft as sent, post to ledger, and email the PDF if customer email & SMTP are configured."""
    try:
        service = SalesService(db)
        invoice = await service.issue_invoice(current_user.org_id, invoice_id, current_user.user_id)
        if invoice.customer_id:
            customer = await service.repo.get_customer(invoice.customer_id)
            if customer and customer.email:
                try:
                    from packages.config import get_settings
                    if get_settings().smtp_host:
                        from apps.worker.tasks.notifications import _dispatch_smtp_sync
                        pdf_bytes = build_invoice_pdf(invoice, customer.name)
                        _dispatch_smtp_sync(
                            recipient_email=customer.email,
                            subject=f"Invoice {invoice.invoice_number}",
                            html_content=f"<p>Please find attached invoice {invoice.invoice_number} for {invoice.currency} {invoice.total_amount}.</p>",
                            text_content=f"Please find attached invoice {invoice.invoice_number} for {invoice.currency} {invoice.total_amount}.",
                            attachment_name=f"invoice-{invoice.invoice_number}.pdf",
                            attachment_bytes=pdf_bytes,
                        )
                except Exception as exc:
                    logger.warning("Invoice %s email delivery failed: %s", invoice.invoice_number, exc)
        return invoice
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/invoices/{invoice_id}/void", response_model=InvoiceResponse)
async def void_invoice(invoice_id: UUID, current_user: Manager, db: TenantDB):
    """Cancel an invoice without payments and reverse its ledger entry."""
    try:
        return await SalesService(db).void_invoice(current_user.org_id, invoice_id, current_user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/invoices", response_model=List[InvoiceResponse])
async def list_invoices(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    status: Optional[InvoiceStatus] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
):
    service = SalesService(db)
    total = await service.count_invoices(current_user.org_id, status=status, search=search)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_invoices(
        current_user.org_id, status=status, page=page, page_size=page_size, search=search
    )


@router.post("/credit-notes", response_model=CreditNoteResponse, status_code=status.HTTP_201_CREATED)
async def create_credit_note(body: CreditNoteCreate, current_user: Manager, db: TenantDB):
    return await SalesService(db).create_credit_note(
        organization_id=current_user.org_id,
        credit_note_number=body.credit_note_number,
        issue_date=body.issue_date,
        customer_id=body.customer_id,
        lines=[l.model_dump() for l in body.lines],
        invoice_id=body.invoice_id,
        currency=body.currency,
        reason=body.reason,
    )


@router.get("/credit-notes", response_model=List[CreditNoteResponse])
async def list_credit_notes(
    current_user: CurrentUser,
    db: TenantDB,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    return await SalesService(db).list_credit_notes(current_user.org_id, page=page, page_size=page_size)


@router.post("/credit-notes/{credit_note_id}/issue", response_model=CreditNoteResponse)
async def issue_credit_note(credit_note_id: UUID, current_user: Manager, db: TenantDB):
    try:
        return await SalesService(db).issue_credit_note(current_user.org_id, credit_note_id, current_user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/aging")
async def get_ar_aging(
    current_user: CurrentUser,
    db: TenantDB,
    as_of: Optional[date] = None,
):
    return await SalesService(db).ar_aging_report(current_user.org_id, as_of=as_of)


@router.post(
    "/refunds",
    response_model=RefundResponse,
    status_code=status.HTTP_201_CREATED,
    responses={202: {"model": ApprovalPending}},
)
async def record_refund(body: RefundCreate, current_user: Manager, db: TenantDB):
    cn = await SalesService(db).repo.get_credit_note(body.credit_note_id)
    if cn is not None and cn.organization_id == current_user.org_id:
        requires_second = cn.invoice_id is None or await needs_second_person(
            db, current_user.org_id, body.amount, cn.currency
        )
        if requires_second:
            return await request_second_person(
                db,
                current_user,
                "record_refund",
                {
                    "credit_note_id": str(body.credit_note_id),
                    "amount": str(body.amount),
                    "currency": cn.currency,
                    "refund_date": body.refund_date.isoformat(),
                    "method": body.method,
                    "reference": body.reference,
                    "notes": body.notes,
                },
            )
    try:
        return await SalesService(db).record_refund(
            organization_id=current_user.org_id,
            credit_note_id=body.credit_note_id,
            amount=body.amount,
            refund_date=body.refund_date,
            method=body.method,
            reference=body.reference,
            notes=body.notes,
            recorded_by_id=current_user.user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/returns", response_model=CustomerReturnResponse, status_code=status.HTTP_201_CREATED)
async def create_customer_return(body: CustomerReturnCreate, current_user: Manager, db: TenantDB):
    try:
        return await SalesService(db).create_customer_return(
            organization_id=current_user.org_id,
            sales_order_id=body.sales_order_id,
            warehouse_id=body.warehouse_id,
            return_number=body.return_number,
            return_date=body.return_date,
            lines=[l.model_dump() for l in body.lines],
            reason=body.reason,
            created_by_id=current_user.user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post(
    "/payments",
    response_model=PaymentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={202: {"model": ApprovalPending}},
)
async def record_payment(
    body: PaymentCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    inv = await SalesService(db).repo.get_invoice(body.invoice_id)
    inv_currency = inv.currency if inv else "USD"
    if await needs_second_person(db, current_user.org_id, body.amount, inv_currency):
        return await request_second_person(
            db, current_user, "record_payment",
            {
                "invoice_id": str(body.invoice_id), "amount": str(body.amount), "currency": inv_currency,
                "payment_method": body.method, "payment_date": body.payment_date.isoformat(),
                "reference": body.reference, "notes": body.notes,
            },
        )
    service = SalesService(db)
    try:
        return await service.record_payment(
            organization_id=current_user.org_id,
            invoice_id=body.invoice_id,
            amount=body.amount,
            payment_date=body.payment_date,
            method=body.method,
            reference=body.reference,
            notes=body.notes,
            recorded_by_id=current_user.user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
