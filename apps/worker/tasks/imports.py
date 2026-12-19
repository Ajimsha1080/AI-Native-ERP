"""
Bulk import tasks.
"""

import logging
from typing import Any, Dict, List
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from apps.worker.runtime import async_task, tenant_session
from packages.erp.repositories.inventory_repo import InventoryRepository
from packages.erp.validation import ErpValidationError, to_amount

logger = logging.getLogger("worker.imports")


@async_task(bind=True, name="tasks.bulk_import_products")
async def bulk_import_products(self, organization_id: str, products_data: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Import products. A bad row is reported and does not affect the others."""
    org_id = UUID(organization_id)
    errors: List[Dict[str, Any]] = []
    async with tenant_session(org_id) as session:
        repo = InventoryRepository(session)
        for number, item in enumerate(products_data, 1):
            try:
                async with session.begin_nested():
                    for key in ("sku", "name"):
                        if not item.get(key):
                            raise ErpValidationError(f"'{key}' is required.")
                    await repo.create_product(
                        organization_id=org_id,
                        sku=item["sku"],
                        name=item["name"],
                        unit_price=to_amount(item.get("unit_price", 0), "Unit price", allow_zero=True),
                        cost_price=to_amount(item.get("cost_price", 0), "Cost price", allow_zero=True),
                        unit_of_measure=item.get("unit_of_measure", "unit"),
                        description=item.get("description"),
                        category=item.get("category"),
                    )
                continue
            except ErpValidationError as exc:
                reason = str(exc)
            except IntegrityError:
                reason = "A product with this SKU already exists."
            except Exception:
                logger.exception("Import of row %d failed", number)
                reason = "The row could not be saved."
            errors.append({"row": number, "sku": item.get("sku"), "error": reason})
        await session.commit()
    return {
        "total": len(products_data),
        "imported": len(products_data) - len(errors),
        "failed": len(errors),
        "errors": errors,
    }
