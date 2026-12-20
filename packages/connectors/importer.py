"""
Paged, incremental, deduplicated importer for Shopify and QuickBooks records.

Maps external API payloads to canonical ERP Product and Customer models, skips
duplicates cleanly, and collects row-level errors without aborting valid rows.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models.erp.inventory import Product
from packages.database.models.erp.sales import Customer
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.repositories.sales_repo import SalesRepository
from packages.erp.validation import ErpValidationError, to_amount


def map_shopify_product(raw: Dict[str, Any]) -> Dict[str, Any]:
    variants = raw.get("variants") or []
    first = variants[0] if variants and isinstance(variants[0], dict) else {}
    sku = str(first.get("sku") or f"SHOPIFY-{raw.get('id', '')}").strip()
    name = str(raw.get("title") or "").strip()
    price = first.get("price") or "0"
    currency = str(first.get("currency") or raw.get("currency") or "USD").upper()[:3]
    return {
        "sku": sku,
        "name": name,
        "unit_price": to_amount(price, "Unit price", allow_zero=True),
        "cost_price": Decimal("0"),
        "currency": currency,
        "description": raw.get("body_html") or "",
    }


def map_shopify_customer(raw: Dict[str, Any]) -> Dict[str, Any]:
    first = str(raw.get("first_name") or "").strip()
    last = str(raw.get("last_name") or "").strip()
    name = f"{first} {last}".strip() or str(raw.get("email") or f"Shopify Customer {raw.get('id', '')}").strip()
    return {
        "name": name,
        "email": (raw.get("email") or "").strip() or None,
        "phone": (raw.get("phone") or "").strip() or None,
        "currency": str(raw.get("currency") or "USD").upper()[:3],
    }


def map_quickbooks_customer(raw: Dict[str, Any]) -> Dict[str, Any]:
    email_obj = raw.get("PrimaryEmailAddr") or {}
    phone_obj = raw.get("PrimaryPhone") or {}
    curr_obj = raw.get("CurrencyRef") or {}
    return {
        "name": str(raw.get("DisplayName") or raw.get("CompanyName") or "").strip(),
        "email": (email_obj.get("Address") or "").strip() or None,
        "phone": (phone_obj.get("FreeFormNumber") or "").strip() or None,
        "currency": str(curr_obj.get("value") or "USD").upper()[:3],
    }


def map_quickbooks_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    sku = str(raw.get("Sku") or f"QB-{raw.get('Id', '')}").strip()
    name = str(raw.get("Name") or "").strip()
    return {
        "sku": sku,
        "name": name,
        "unit_price": to_amount(raw.get("UnitPrice") or 0, "Unit price", allow_zero=True),
        "cost_price": to_amount(raw.get("PurchaseCost") or 0, "Cost price", allow_zero=True),
        "currency": "USD",
        "description": raw.get("Description") or "",
    }


async def import_connector_entities(
    session: AsyncSession,
    organization_id: UUID,
    connector: Any,
    provider: str,
    entity_type: str,
    since: Optional[datetime] = None,
    page_size: int = 50,
    max_pages: int = 20,
) -> Dict[str, Any]:
    """
    Pull pages from a Shopify or QuickBooks connector, map fields, deduplicate, and
    save new records. Returns counts, next `synced_at` cursor, and row-level errors.
    """
    provider = provider.lower()
    entity = entity_type.lower()
    inv_repo = InventoryRepository(session)
    sales_repo = SalesRepository(session)

    imported = 0
    updated = 0
    skipped_duplicates = 0
    seen_in_batch: set[str] = set()
    errors: List[Dict[str, Any]] = []
    pages_fetched = 0
    cursor_ts = datetime.now(timezone.utc)
    next_page_info: Optional[str] = None

    for page_num in range(1, max_pages + 1):
        if provider == "shopify" and next_page_info:
            query: Dict[str, Any] = {"limit": page_size, "page_info": next_page_info}
        else:
            query = {"limit": page_size, "page": page_num}
            if since is not None:
                query["since"] = since
        records = await connector.read(entity, query=query)
        pages_fetched += 1
        if not records:
            break
        if provider == "shopify":
            next_page_info = getattr(connector, "last_next_page_info", None)

        for idx, raw in enumerate(records, 1):
            try:
                async with session.begin_nested():
                    if entity in ("products", "product", "items", "item"):
                        mapped = map_shopify_product(raw) if provider == "shopify" else map_quickbooks_item(raw)
                        if not mapped["name"]:
                            raise ErpValidationError("Product name is required.")
                        if mapped["sku"] in seen_in_batch:
                            skipped_duplicates += 1
                            continue
                        existing = (
                            await session.execute(
                                select(Product).where(
                                    Product.organization_id == organization_id,
                                    Product.sku == mapped["sku"],
                                    Product.is_deleted == False,  # noqa: E712
                                )
                            )
                        ).scalar_one_or_none()
                        if existing is not None:
                            changed = False
                            for field in ("name", "unit_price", "cost_price", "currency", "description"):
                                new_val = mapped.get(field)
                                if new_val is not None and getattr(existing, field, None) != new_val:
                                    setattr(existing, field, new_val)
                                    changed = True
                            if changed:
                                updated += 1
                            else:
                                skipped_duplicates += 1
                            seen_in_batch.add(mapped["sku"])
                            continue
                        await inv_repo.create_product(organization_id=organization_id, **mapped)
                        seen_in_batch.add(mapped["sku"])
                        imported += 1
                    elif entity in ("customers", "customer"):
                        mapped = map_shopify_customer(raw) if provider == "shopify" else map_quickbooks_customer(raw)
                        if not mapped["name"]:
                            raise ErpValidationError("Customer name is required.")
                        batch_key = mapped["email"] or mapped["name"]
                        if batch_key in seen_in_batch:
                            skipped_duplicates += 1
                            continue
                        dup_q = select(Customer).where(
                            Customer.organization_id == organization_id,
                            Customer.is_deleted == False,  # noqa: E712
                        )
                        if mapped["email"]:
                            dup_q = dup_q.where(Customer.email == mapped["email"])
                        else:
                            dup_q = dup_q.where(Customer.name == mapped["name"])
                        existing_customer = (await session.execute(dup_q)).scalar_one_or_none()
                        if existing_customer is not None:
                            changed = False
                            for field in ("name", "phone", "currency"):
                                new_val = mapped.get(field)
                                if new_val is not None and getattr(existing_customer, field, None) != new_val:
                                    setattr(existing_customer, field, new_val)
                                    changed = True
                            if changed:
                                updated += 1
                            else:
                                skipped_duplicates += 1
                            seen_in_batch.add(batch_key)
                            continue
                        await sales_repo.create_customer(organization_id=organization_id, **mapped)
                        seen_in_batch.add(batch_key)
                        imported += 1
                    else:
                        raise ErpValidationError(f"Unsupported entity type: {entity_type}")
            except Exception as exc:
                errors.append({"page": page_num, "row": idx, "error": str(exc)})

        if provider == "shopify":
            if not next_page_info:
                break
        elif len(records) < page_size:
            break

    await session.commit()
    return {
        "provider": provider,
        "entity_type": entity,
        "pages_fetched": pages_fetched,
        "imported": imported,
        "updated": updated,
        "skipped_duplicates": skipped_duplicates,
        "failed": len(errors),
        "errors": errors,
        "synced_at": cursor_ts.isoformat(),
    }
