"""
Inventory REST API routes.
"""

from typing import List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response, status, Query

from apps.api.v1.second_person import request_second_person
from packages.agents.approval_service import evaluate_action_amount, needs_second_person
from packages.database.models import AuditEvent, AuditEventType
from packages.database.tenant_context import TenantDB
from packages.auth.dependencies import CurrentUser, require_role, require_min_role
from packages.erp.services.inventory_service import InventoryService
from packages.erp.repositories.inventory_repo import InsufficientStockError
from packages.schemas.erp import (
    ProductCreate, ProductUpdate, ProductResponse,
    WarehouseCreate, WarehouseResponse,
    StockAdjustmentRequest, StockTransferRequest, StockLevelResponse
)

router = APIRouter(prefix="/inventory", tags=["Inventory"])


@router.post("/products", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
async def create_product(
    body: ProductCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = InventoryService(db)
    product = await service.create_product(
        organization_id=current_user.org_id,
        sku=body.sku,
        name=body.name,
        unit_price=body.unit_price,
        cost_price=body.cost_price,
        unit_of_measure=body.unit_of_measure,
        description=body.description,
        category=body.category,
        currency=body.currency,
    )
    return product


@router.get("/products", response_model=List[ProductResponse])
async def list_products(
    current_user: CurrentUser,
    db: TenantDB,
    response: Response,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None, max_length=100),
    active_only: bool = Query(False),
):
    service = InventoryService(db)
    total = await service.count_products(current_user.org_id, search=search, active_only=active_only)
    response.headers["X-Total-Count"] = str(total)
    return await service.list_products(
        current_user.org_id, page=page, page_size=page_size, search=search, active_only=active_only
    )


@router.patch("/products/{product_id}", response_model=ProductResponse)
async def update_product(
    product_id: UUID,
    body: ProductUpdate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = InventoryService(db)
    existing = await service.get_product(product_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    changes = body.model_dump(exclude_unset=True)
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Product updated",
        description=f"Updated product {existing.sku}: {', '.join(sorted(changes)) or 'none'}",
    ))
    product = await service.update_product(product_id, **changes)
    return product


@router.post("/products/{product_id}/archive", response_model=ProductResponse)
async def archive_product(
    product_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = InventoryService(db)
    existing = await service.get_product(product_id)
    if not existing or existing.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    db.add(AuditEvent(
        organization_id=current_user.org_id,
        user_id=current_user.user_id,
        user_email=current_user.email,
        user_role=current_user.role,
        event_type=AuditEventType.SETTINGS_UPDATE,
        event_name="Product archived",
        description=f"Archived product {existing.sku} ({existing.name})",
    ))
    return await service.archive_product(product_id)


@router.get("/products/{product_id}", response_model=ProductResponse)
async def get_product(
    product_id: UUID,
    current_user: CurrentUser,
    db: TenantDB,
):
    service = InventoryService(db)
    product = await service.get_product(product_id)
    if not product or product.organization_id != current_user.org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    return product


@router.post("/warehouses", response_model=WarehouseResponse, status_code=status.HTTP_201_CREATED)
async def create_warehouse(
    body: WarehouseCreate,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = InventoryService(db)
    return await service.create_warehouse(
        organization_id=current_user.org_id,
        name=body.name,
        code=body.code,
        location=body.location,
    )


@router.get("/warehouses", response_model=List[WarehouseResponse])
async def list_warehouses(
    current_user: CurrentUser,
    db: TenantDB,
):
    service = InventoryService(db)
    return await service.list_warehouses(current_user.org_id)


@router.post("/stock/adjust", response_model=StockLevelResponse)
async def adjust_stock(
    body: StockAdjustmentRequest,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    inputs = {
        "product_id": str(body.product_id), "warehouse_id": str(body.warehouse_id), "delta": str(body.delta),
        "reason": body.notes or body.reference or "Manual stock change",
    }
    value = await evaluate_action_amount(db, current_user.org_id, "adjust_stock", inputs)
    if await needs_second_person(db, current_user.org_id, value):
        return await request_second_person(db, current_user, "adjust_stock", inputs)
    service = InventoryService(db)
    try:
        level = await service.adjust_stock(
            organization_id=current_user.org_id,
            product_id=body.product_id,
            warehouse_id=body.warehouse_id,
            delta=body.delta,
            movement_type=body.movement_type,
            reference=body.reference,
            notes=body.notes,
            created_by_id=current_user.user_id,
        )
        return level
    except InsufficientStockError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/stock/transfer", response_model=List[StockLevelResponse])
async def transfer_stock(
    body: StockTransferRequest,
    current_user: CurrentUser,
    db: TenantDB,
    _: None = Depends(require_role("owner", "admin", "manager")),
):
    service = InventoryService(db)
    try:
        return await service.transfer_stock(
            organization_id=current_user.org_id,
            product_id=body.product_id,
            from_warehouse_id=body.from_warehouse_id,
            to_warehouse_id=body.to_warehouse_id,
            quantity=body.quantity,
            reference=body.reference,
            notes=body.notes,
            created_by_id=current_user.user_id,
        )
    except InsufficientStockError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/stock/levels", response_model=List[StockLevelResponse])
async def list_stock_levels(
    current_user: CurrentUser,
    db: TenantDB,
    warehouse_id: Optional[UUID] = None,
):
    service = InventoryService(db)
    return await service.list_stock_levels(current_user.org_id, warehouse_id=warehouse_id)
