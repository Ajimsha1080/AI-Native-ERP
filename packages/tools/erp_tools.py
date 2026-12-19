"""
Tool layer between AI agents and the ERP database.

Read tools return real records of the tenant. Tools that change data never execute: they
create an action that a person has to approve, whatever the amount.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Collection, Dict, List, Optional, Set
from uuid import UUID

from sqlalchemy import select

from packages.agents.graph.tools import erp_tools as db_tools
from packages.database.core import AsyncSessionLocal
from packages.database.tenant_context import set_tenant_context
from packages.erp.validation import ErpValidationError, to_uuid
from packages.rag.access import GLOBAL

logger = logging.getLogger("erp.tools")


class UnknownToolError(ErpValidationError):
    """The tool has no implementation on this server."""


_LINE_ITEMS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "product_id": {"type": "string", "description": "Product id from list_products."},
            "quantity": {"type": "number"},
            "unit_cost": {"type": "number"},
        },
        "required": ["product_id", "quantity", "unit_cost"],
    },
}


def _schema(name: str, description: str, properties: Optional[dict] = None, required: Optional[list] = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or []},
        },
    }


READ_TOOL_SCHEMAS = [
    _schema(
        "get_inventory",
        "Stock on hand per product and warehouse.",
        {"sku": {"type": "string", "description": "Limit to one SKU."}},
    ),
    _schema("list_products", "Products with id, SKU and price."),
    _schema("get_customers", "Customers with id, name and email."),
    _schema("list_vendors", "Vendors with id, name and email."),
    _schema("check_revenue", "Invoiced, collected and outstanding amounts."),
    _schema("check_pending_invoices", "Invoices that are not fully paid."),
    _schema("list_sales_orders", "Recent sales orders with status and total."),
    _schema("list_purchase_orders", "Recent purchase orders with vendor, status and total."),
    _schema("list_accounts", "Chart of accounts."),
    _schema(
        "search_knowledge",
        "Search the company's documents (policies, contracts, procedures). Returns passages with their title. "
        "Name the document for everything you take from a passage.",
        {"question": {"type": "string"}},
        ["question"],
    ),
]

WRITE_TOOL_SCHEMAS = [
    _schema(
        "create_purchase_order",
        "Propose a purchase order. A person must approve it before it is created.",
        {"vendor_id": {"type": "string", "description": "Vendor id from list_vendors."}, "lines": _LINE_ITEMS},
        ["vendor_id", "lines"],
    ),
    _schema(
        "adjust_stock",
        "Propose a stock correction. A person must approve it before it is applied.",
        {
            "product_id": {"type": "string"},
            "warehouse_id": {"type": "string"},
            "delta": {"type": "number", "description": "Positive to add, negative to remove."},
            "reason": {"type": "string"},
        },
        ["product_id", "warehouse_id", "delta", "reason"],
    ),
    _schema(
        "record_payment",
        "Propose recording a payment on an invoice. A person must approve it first.",
        {
            "invoice_id": {"type": "string"},
            "amount": {"type": "number"},
            "payment_method": {"type": "string"},
        },
        ["invoice_id", "amount"],
    ),
]

ERP_TOOL_SCHEMAS = READ_TOOL_SCHEMAS + WRITE_TOOL_SCHEMAS
READ_TOOLS: Set[str] = {s["function"]["name"] for s in READ_TOOL_SCHEMAS}
WRITE_TOOLS: Set[str] = {s["function"]["name"] for s in WRITE_TOOL_SCHEMAS}


class AgentToolLayer:
    """Runs ERP tools for one tenant and checks which of them an agent may use."""

    def __init__(
        self,
        organization_id: UUID,
        user_id: Optional[UUID] = None,
        agent_id: Optional[UUID] = None,
        allowed_tools: Optional[Set[str]] = None,
        readable_departments: Optional[Collection[str]] = None,
    ):
        self.organization_id = organization_id
        self.user_id = user_id
        self.agent_id = agent_id
        # Without a user only documents for the whole organization can be searched
        self.readable_departments = readable_departments if readable_departments is not None else {GLOBAL}
        self._allowed = set(allowed_tools) if allowed_tools is not None else None

    async def allowed_tools(self) -> Set[str]:
        """
        Tools this caller may use.

        Without an agent: all tools. An agent with assigned tools may use just those, limited
        by each tool's permission level. An agent with no assignments may only read.
        """
        if self._allowed is None:
            self._allowed = await self._load_agent_tools() if self.agent_id else READ_TOOLS | WRITE_TOOLS
        return self._allowed

    async def _load_agent_tools(self) -> Set[str]:
        from packages.database.models import Agent, AgentTool, Tool

        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, self.organization_id)
            rows = (
                await session.execute(
                    select(Tool.slug, Tool.permission_level, Tool.is_active, AgentTool.enabled)
                    .join(AgentTool, AgentTool.tool_id == Tool.id)
                    .join(Agent, Agent.id == AgentTool.agent_id)
                    .where(AgentTool.agent_id == self.agent_id, Agent.organization_id == self.organization_id)
                )
            ).all()
        if not rows:
            return set(READ_TOOLS)
        allowed = set()
        for slug, level, is_active, enabled in rows:
            level = getattr(level, "value", level)
            if not (is_active and enabled):
                continue
            if slug in READ_TOOLS and level != "none":
                allowed.add(slug)
            elif slug in WRITE_TOOLS and level in ("write", "execute", "approve"):
                allowed.add(slug)
        return allowed

    async def schemas(self) -> List[Dict[str, Any]]:
        """Function definitions to offer to the model."""
        allowed = await self.allowed_tools()
        return [s for s in ERP_TOOL_SCHEMAS if s["function"]["name"] in allowed]

    async def run(self, name: str, inputs: Optional[Dict[str, Any]] = None) -> Any:
        """
        Run a tool. Raises UnknownToolError, PermissionError or ErpValidationError.
        """
        if name not in READ_TOOLS | WRITE_TOOLS:
            raise UnknownToolError(f"Tool '{name}' has no implementation on this server.")
        if name not in await self.allowed_tools():
            raise PermissionError(f"This agent is not allowed to use '{name}'.")
        handler: Callable[[Dict[str, Any]], Awaitable[Any]] = getattr(self, f"_{name}")
        return await handler(dict(inputs or {}))

    # ── Read ──────────────────────────────────────────────────

    async def _get_inventory(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_get_inventory(self.organization_id, sku=inputs.get("sku") or None)

    async def _list_products(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_products(self.organization_id)

    async def _get_customers(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_customers(self.organization_id)

    async def _list_vendors(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_vendors(self.organization_id)

    async def _check_revenue(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_revenue_summary(self.organization_id)

    async def _check_pending_invoices(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_pending_invoices(self.organization_id)

    async def _list_sales_orders(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_sales_orders(self.organization_id)

    async def _list_purchase_orders(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_purchase_orders(self.organization_id)

    async def _list_accounts(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_list_accounts(self.organization_id)

    async def _search_knowledge(self, inputs: Dict[str, Any]) -> Any:
        from packages.rag.tenant_index import tenant_index

        question = str(_required(inputs, "question"))[:2000]
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, self.organization_id)
            engine = await tenant_index.engine_for(session, self.organization_id)
        chunks, _ = await asyncio.to_thread(
            engine.retrieve, question, tenant_id=str(self.organization_id), allowed_departments=self.readable_departments
        )
        return [{"document": c.document_title, "text": c.content} for c in chunks]

    # ── Write (approval required) ─────────────────────────────

    async def _create_purchase_order(self, inputs: Dict[str, Any]) -> Any:
        lines = inputs.get("lines")
        if not isinstance(lines, list) or not lines or not all(isinstance(line, dict) for line in lines):
            raise ErpValidationError("'lines' must list at least one product with quantity and unit_cost.")
        return await db_tools.tool_create_purchase_order(
            self.organization_id,
            vendor_id=to_uuid(_required(inputs, "vendor_id"), "Vendor"),
            lines=lines,
            requested_by_id=self.user_id,
        )

    async def _adjust_stock(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_adjust_stock(
            self.organization_id,
            product_id=to_uuid(_required(inputs, "product_id"), "Product"),
            warehouse_id=to_uuid(_required(inputs, "warehouse_id"), "Warehouse"),
            delta=_number(inputs, "delta"),
            reason=str(_required(inputs, "reason")),
            requested_by_id=self.user_id,
        )

    async def _record_payment(self, inputs: Dict[str, Any]) -> Any:
        return await db_tools.tool_record_payment(
            self.organization_id,
            invoice_id=to_uuid(_required(inputs, "invoice_id"), "Invoice"),
            amount=_number(inputs, "amount"),
            payment_method=str(inputs.get("payment_method") or "wire_transfer"),
            requested_by_id=self.user_id,
        )


def _required(inputs: Dict[str, Any], key: str) -> Any:
    value = inputs.get(key)
    if value is None or value == "":
        raise ErpValidationError(f"'{key}' is required.")
    return value


def _number(inputs: Dict[str, Any], key: str) -> float:
    try:
        return float(_required(inputs, key))
    except (TypeError, ValueError):
        raise ErpValidationError(f"'{key}' must be a number.") from None
