"""
Paged, incremental, deduplicated importer for Shopify and QuickBooks records.

Maps external API payloads to canonical ERP Product and Customer models, never
overwriting fields that the provider did not send, skips in-batch duplicates,
and reports `has_more` so callers never advance cursors while pages remain.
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
    mapped: Dict[str, Any] = {
        "sku": sku,
        "name": str(raw.get("title") or "").strip(),
    }
    if first.get("price") is not None and str(first.get("price")).strip() != "":
        mapped["unit_price"] = to_amount(first.get("price"), "Unit price", allow_zero=True)
    if first.get("cost") is not None and str(first.get("cost")).strip() != "":
        mapped["cost_price"] = to_amount(first.get("cost"), "Cost price", allow_zero=True)
    curr = first.get("currency") or raw.get("currency")
    if curr:
        mapped["currency"] = str(curr).upper()[:3]
    if "body_html" in raw and raw.get("body_html") is not None:
        mapped["description"] = raw.get("body_html")
    return mapped


def map_shopify_customer(raw: Dict[str, Any]) -> Dict[str, Any]:
    first = str(raw.get("first_name") or "").strip()
    last = str(raw.get("last_name") or "").strip()
    name = f"{first} {last}".strip() or str(raw.get("email") or f"Shopify Customer {raw.get('id', '')}").strip()
    mapped: Dict[str, Any] = {"name": name}
    if raw.get("email") is not None and str(raw.get("email")).strip():
        mapped["email"] = str(raw.get("email")).strip()
    if raw.get("phone") is not None and str(raw.get("phone")).strip():
        mapped["phone"] = str(raw.get("phone")).strip()
    if raw.get("currency"):
        mapped["currency"] = str(raw.get("currency")).upper()[:3]
    return mapped


def map_quickbooks_customer(raw: Dict[str, Any]) -> Dict[str, Any]:
    email_obj = raw.get("PrimaryEmailAddr") or {}
    phone_obj = raw.get("PrimaryPhone") or {}
    curr_obj = raw.get("CurrencyRef") or {}
    mapped: Dict[str, Any] = {
        "name": str(raw.get("DisplayName") or raw.get("CompanyName") or "").strip(),
    }
    if email_obj.get("Address") and str(email_obj.get("Address")).strip():
        mapped["email"] = str(email_obj.get("Address")).strip()
    if phone_obj.get("FreeFormNumber") and str(phone_obj.get("FreeFormNumber")).strip():
        mapped["phone"] = str(phone_obj.get("FreeFormNumber")).strip()
    if curr_obj.get("value"):
        mapped["currency"] = str(curr_obj.get("value")).upper()[:3]
    return mapped


def map_quickbooks_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    sku = str(raw.get("Sku") or f"QB-{raw.get('Id', '')}").strip()
    mapped: Dict[str, Any] = {
        "sku": sku,
        "name": str(raw.get("Name") or "").strip(),
    }
    if "UnitPrice" in raw and raw.get("UnitPrice") is not None:
        mapped["unit_price"] = to_amount(raw.get("UnitPrice"), "Unit price", allow_zero=True)
    if "PurchaseCost" in raw and raw.get("PurchaseCost") is not None:
        mapped["cost_price"] = to_amount(raw.get("PurchaseCost"), "Cost price", allow_zero=True)
    curr_obj = raw.get("CurrencyRef") or {}
    if isinstance(curr_obj, dict) and curr_obj.get("value"):
        mapped["currency"] = str(curr_obj.get("value")).upper()[:3]
    if "Description" in raw and raw.get("Description") is not None:
        mapped["description"] = raw.get("Description")
    return mapped


async def import_connector_entities(
    session: AsyncSession,
    organization_id: UUID,
    connector: Any,
    provider: str,
    entity_type: str,
    since: Optional[datetime] = None,
    page_size: int = 50,
    max_pages: int = 20,
    resume_page_info: Optional[str] = None,
    resume_start_page: int = 1,
) -> Dict[str, Any]:
    """
    Pull pages from a Shopify or QuickBooks connector, map fields, deduplicate, and
    save/update records without overwriting fields the provider omitted.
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
    has_more = False
    cursor_ts = datetime.now(timezone.utc)
    next_page_info: Optional[str] = resume_page_info
    start_page = max(1, int(resume_start_page or 1))
    last_page_num = start_page - 1

    for page_num in range(start_page, start_page + max_pages):
        last_page_num = page_num
        if provider == "shopify" and next_page_info:
            query: Dict[str, Any] = {"limit": page_size, "page_info": next_page_info}
        else:
            query = {"limit": page_size, "page": page_num}
            if since is not None:
                query["since"] = since
        records = await connector.read(entity, query=query)
        pages_fetched += 1
        if not records:
            has_more = False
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
                                if field not in mapped:
                                    continue
                                new_val = mapped[field]
                                if getattr(existing, field, None) != new_val:
                                    setattr(existing, field, new_val)
                                    changed = True
                            if changed:
                                updated += 1
                            else:
                                skipped_duplicates += 1
                            seen_in_batch.add(mapped["sku"])
                            continue
                        create_kwargs = {
                            "unit_price": Decimal("0"),
                            "cost_price": Decimal("0"),
                            "currency": "USD",
                            "description": "",
                            **mapped,
                        }
                        await inv_repo.create_product(organization_id=organization_id, **create_kwargs)
                        seen_in_batch.add(mapped["sku"])
                        imported += 1
                    elif entity in ("customers", "customer"):
                        mapped = map_shopify_customer(raw) if provider == "shopify" else map_quickbooks_customer(raw)
                        if not mapped["name"]:
                            raise ErpValidationError("Customer name is required.")
                        batch_key = mapped.get("email") or mapped["name"]
                        if batch_key in seen_in_batch:
                            skipped_duplicates += 1
                            continue
                        dup_q = select(Customer).where(
                            Customer.organization_id == organization_id,
                            Customer.is_deleted == False,  # noqa: E712
                        )
                        if mapped.get("email"):
                            dup_q = dup_q.where(Customer.email == mapped["email"])
                        else:
                            dup_q = dup_q.where(Customer.name == mapped["name"])
                        existing_customer = (await session.execute(dup_q)).scalar_one_or_none()
                        if existing_customer is not None:
                            changed = False
                            for field in ("name", "phone", "currency"):
                                if field not in mapped:
                                    continue
                                new_val = mapped[field]
                                if getattr(existing_customer, field, None) != new_val:
                                    setattr(existing_customer, field, new_val)
                                    changed = True
                            if changed:
                                updated += 1
                            else:
                                skipped_duplicates += 1
                            seen_in_batch.add(batch_key)
                            continue
                        create_kwargs = {
                            "email": None,
                            "phone": None,
                            "currency": "USD",
                            **mapped,
                        }
                        await sales_repo.create_customer(organization_id=organization_id, **create_kwargs)
                        seen_in_batch.add(batch_key)
                        imported += 1
                    else:
                        raise ErpValidationError(f"Unsupported entity type: {entity_type}")
            except Exception as exc:
                errors.append({"page": page_num, "row": idx, "error": str(exc)})

        if provider == "shopify":
            if not next_page_info:
                has_more = False
                break
            has_more = True
        elif len(records) < page_size:
            has_more = False
            break
        else:
            has_more = True

    await session.commit()
    return {
        "provider": provider,
        "entity_type": entity,
        "pages_fetched": pages_fetched,
        "has_more": has_more,
        "next_page_info": next_page_info if has_more and provider == "shopify" else None,
        "next_start_page": (last_page_num + 1) if has_more and provider != "shopify" else 1,
        "imported": imported,
        "updated": updated,
        "skipped_duplicates": skipped_duplicates,
        "failed": len(errors),
        "errors": errors,
        "synced_at": cursor_ts.isoformat(),
    }
