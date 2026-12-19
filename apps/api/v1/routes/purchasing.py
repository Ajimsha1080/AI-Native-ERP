"""
Purchasing REST API routes.
"""

from datetime import date
from typing import Annotated, List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response, status, Query

from packages.database.models import AuditEvent, AuditEventType
from packages.database.tenant_context import TenantDB
from packages.agents.approval_service import direct_approval_limit
from packages.auth.dependencies import CurrentUser, UserTokenPayload, require_min_role, require_role
from packages.erp.services.purchasing_service import PurchasingService
from packages.database.models.erp.purchasing import POStatus, VendorBillStatus
from packages.schemas.erp import (
    VendorCreate, VendorUpdate, VendorResponse,
    PurchaseOrderCreate, PurchaseOrderResponse,
    GoodsReceiptCreate, GoodsReceiptResponse,
    VendorBillCreate, VendorBillResponse,
    VendorPaymentCreate, VendorPaymentResponse,
)

Manager = Annotated[UserTokenPayload, Depends(require_min_role("manager"))]

router = APIRouter(prefix="/purchasing", tags=["Purchasing"])


@router.post("/vendors", response_model=VendorResponse, status_code=status.HTTP_201_CREATED)
async def create_vendor(
    body: VendorCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = PurchasingService(db)
    return await service.create_vendor(
        organization_id=current_user.org_id,
        name=body.name,
        email=body.email,
        phone=body.phone,
        address=body.address,
        payment_terms=body.payment_terms,
        currency=body.currency,
        tax_id=body.tax_id,
    )


@router.get("/vendors", response_model=List[VendorResponse])
async def list_vendors(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
    active_only: bool = Query(False),
):
    service = PurchasingService(db)
    total = await service.count_vendors(current_user.org_id, search=search, active_only=active_only)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_vendors(
        current_user.org_id, page=page, page_size=page_size, search=search, active_only=active_only
    )


@router.patch("/vendors/{vendor_id}", response_model=VendorResponse)
async def update_vendor(
    vendor_id: UUID,
    body: VendorUpdate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = PurchasingService(db)
    existing = await service.repo.get_vendor(vendor_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found")
    changes = body.model_dump(exclude_unset=True)
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Vendor updated",
        description=f"Updated vendor {existing.name}: {', '.join(sorted(changes)) or 'none'}",
    ))
    return await service.update_vendor(vendor_id, **changes)


@router.post("/vendors/{vendor_id}/archive", response_model=VendorResponse)
async def archive_vendor(
    vendor_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = PurchasingService(db)
    existing = await service.repo.get_vendor(vendor_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vendor not found")
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Vendor archived",
        description=f"Archived vendor {existing.name}",
    ))
    return await service.archive_vendor(vendor_id)


@router.post("/orders", response_model=PurchaseOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_purchase_order(
    body: PurchaseOrderCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = PurchasingService(db)
    return await service.create_purchase_order(
        organization_id=current_user.org_id,
        vendor_id=body.vendor_id,
        po_number=body.po_number,
        order_date=body.order_date,
        lines=[l.model_dump() for l in body.lines],
        expected_delivery_date=body.expected_delivery_date,
        notes=body.notes,
        currency=body.currency,
        created_by_id=current_user.user_id,
    )


@router.post("/orders/{order_id}/approve", response_model=PurchaseOrderResponse)
async def approve_purchase_order(order_id: UUID, current_user: Manager, db: TenantDB):
    """Approve a draft. Goods can be received afterwards. This does not send an email to the vendor."""
    limit = await direct_approval_limit(db, current_user.org_id)
    try:
        return await PurchasingService(db).approve_purchase_order(
            current_user.org_id, order_id, current_user.user_id, limit
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/orders/{order_id}/cancel", response_model=PurchaseOrderResponse)
async def cancel_purchase_order(order_id: UUID, current_user: Manager, db: TenantDB):
    try:
        return await PurchasingService(db).cancel_purchase_order(current_user.org_id, order_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/orders/{order_id}/receipts", response_model=GoodsReceiptResponse, status_code=status.HTTP_201_CREATED)
async def receive_goods(
    order_id: UUID,
    body: GoodsReceiptCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = PurchasingService(db)
    try:
        return await service.receive_goods(
            organization_id=current_user.org_id,
            purchase_order_id=order_id,
            received_date=body.received_date,
            lines=[l.model_dump() for l in body.lines],
            received_by_id=current_user.user_id,
            notes=body.notes,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/orders", response_model=List[PurchaseOrderResponse])
async def list_purchase_orders(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    status: Optional[POStatus] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
):
    service = PurchasingService(db)
    total = await service.count_purchase_orders(current_user.org_id, status=status, search=search)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_purchase_orders(
        current_user.org_id, status=status, page=page, page_size=page_size, search=search
    )


@router.post("/bills", response_model=VendorBillResponse, status_code=status.HTTP_201_CREATED)
async def create_vendor_bill(
    body: VendorBillCreate,
    current_user: Manager,
    db: TenantDB,
):
    return await PurchasingService(db).create_vendor_bill(
        organization_id=current_user.org_id,
        vendor_id=body.vendor_id,
        bill_number=body.bill_number,
        bill_date=body.bill_date,
        due_date=body.due_date,
        lines=[l.model_dump() for l in body.lines],
        purchase_order_id=body.purchase_order_id,
        goods_receipt_id=body.goods_receipt_id,
        currency=body.currency,
        notes=body.notes,
        created_by_id=current_user.user_id,
    )


@router.get("/bills", response_model=List[VendorBillResponse])
async def list_vendor_bills(
    current_user: CurrentUser,
    db: TenantDB,
    status: Optional[VendorBillStatus] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    return await PurchasingService(db).list_vendor_bills(
        current_user.org_id, status=status, page=page, page_size=page_size
    )


@router.post("/bills/{bill_id}/approve", response_model=VendorBillResponse)
async def approve_vendor_bill(bill_id: UUID, current_user: Manager, db: TenantDB):
    try:
        return await PurchasingService(db).approve_vendor_bill(current_user.org_id, bill_id, current_user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/bills/payments", response_model=VendorPaymentResponse, status_code=status.HTTP_201_CREATED)
async def record_vendor_payment(body: VendorPaymentCreate, current_user: Manager, db: TenantDB):
    try:
        return await PurchasingService(db).record_vendor_payment(
            organization_id=current_user.org_id,
            bill_id=body.bill_id,
            amount=body.amount,
            payment_date=body.payment_date,
            method=body.method,
            reference=body.reference,
            notes=body.notes,
            recorded_by_id=current_user.user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/aging")
async def get_ap_aging(
    current_user: CurrentUser,
    db: TenantDB,
    as_of: Optional[date] = None,
):
    return await PurchasingService(db).ap_aging_report(current_user.org_id, as_of=as_of)
