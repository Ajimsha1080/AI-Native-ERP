"""
Report tasks.
"""

from datetime import datetime, timezone
from typing import Any, Dict
from uuid import UUID

from sqlalchemy import func, select

from apps.worker.runtime import async_task, tenant_session
from packages.agents.graph.tools.erp_tools import tool_revenue_summary
from packages.database.models.erp.inventory import Product, StockLevel


@async_task(bind=True, name="tasks.generate_inventory_report")
async def generate_inventory_report(self, organization_id: str) -> Dict[str, Any]:
    """Stock valuation at cost price, over all products."""
    org_id = UUID(organization_id)
    async with tenant_session(org_id) as session:
        product_count = (
            await session.execute(
                select(func.count(Product.id)).where(
                    Product.organization_id == org_id, Product.is_deleted == False  # noqa: E712
                )
            )
        ).scalar_one()
        rows = (
            await session.execute(
                select(Product.sku, Product.name, Product.cost_price, func.sum(StockLevel.quantity_on_hand))
                .join(StockLevel, StockLevel.product_id == Product.id)
                .where(Product.organization_id == org_id, Product.is_deleted == False)  # noqa: E712
                .group_by(Product.id)
                .order_by(Product.sku)
            )
        ).all()
    return {
        "organization_id": organization_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_products": product_count,
        "total_valuation_usd": float(sum(cost * quantity for _, _, cost, quantity in rows)),
        "items": [
            {
                "sku": sku,
                "name": name,
                "quantity": float(quantity),
                "unit_cost": float(cost),
                "valuation": float(cost * quantity),
            }
            for sku, name, cost, quantity in rows
        ],
    }


@async_task(bind=True, name="tasks.generate_sales_report")
async def generate_sales_report(self, organization_id: str) -> Dict[str, Any]:
    """Issued invoices: billed, collected and outstanding per currency. Drafts and void invoices do not count."""
    summary = await tool_revenue_summary(UUID(organization_id))
    return {
        "organization_id": organization_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "invoice_count": sum(c["invoice_count"] for c in summary["by_currency"]),
        **summary,
    }
