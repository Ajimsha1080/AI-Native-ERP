"""
Fixed replies from ERP data for servers without a language model.

With a model, packages.agents.assistant answers instead.
"""

import re
from typing import Any, Dict

from langchain_core.messages import AIMessage

from packages.agents.graph.state import ERPAgentState
from packages.agents.graph.tools.erp_tools import (
    tool_get_inventory, tool_list_accounts, tool_list_customers, tool_list_products,
    tool_list_vendors, tool_pending_invoices, tool_revenue_summary,
)


# First match wins: "purchase orders" must not count as (sales) orders
ROUTES = [
    ("purchasing_agent", "purchas(?:e|es|ing)|pos?|vendors?|suppliers?|procurement"),
    ("inventory_agent", "stock|inventory|products?|warehouses?|skus?"),
    ("sales_agent", "sales|customers?|invoices?|orders?|revenue"),
    ("finance_agent", "accounts?|journals?|financ(?:e|es|ial)|ledger|balances?|profit"),
]


class SupervisorAgent:

    @staticmethod
    def route(state: ERPAgentState) -> Dict[str, Any]:
        """Routes user intent to the appropriate specialist agent."""
        messages = state["messages"]
        last_message = messages[-1].content.lower() if messages else ""
        for agent, words in ROUTES:
            if re.search(rf"\b(?:{words})\b", last_message):
                return {"next_agent": agent}
        return {"next_agent": "general_agent"}


class SpecialistAgents:

    @staticmethod
    async def inventory_agent(state: ERPAgentState) -> Dict[str, Any]:
        org_id = state["organization_id"]
        messages = state["messages"]
        content = messages[-1].content.lower()

        if "list" in content or "show" in content or "product" in content:
            products = await tool_list_products(org_id)
            response_text = f"Retrieved {len(products)} products: " + ", ".join(f"{p['name']} (${p['unit_price']})" for p in products[:5])
            return {"messages": [AIMessage(content=response_text)]}
        else:
            levels = await tool_get_inventory(org_id)
            response_text = f"{len(levels)} stock records. " + "; ".join(
                f"{r['sku']} {r['name']}: {r['quantity']:g} in {r['warehouse']}" for r in levels[:10]
            )
            return {"messages": [AIMessage(content=response_text)]}

    @staticmethod
    async def sales_agent(state: ERPAgentState) -> Dict[str, Any]:
        org_id = state["organization_id"]
        messages = state["messages"]
        content = messages[-1].content.lower()

        if "invoice" in content:
            summary = (await tool_revenue_summary(org_id))["by_currency"]
            pending = await tool_pending_invoices(org_id)
            response_text = f"{len(pending)} invoices are awaiting payment. " + " ".join(
                f"{c['currency']}: {c['invoiced']:,.2f} invoiced, {c['outstanding']:,.2f} outstanding."
                for c in summary
            )
            return {"messages": [AIMessage(content=response_text)]}
        else:
            customers = await tool_list_customers(org_id)
            response_text = f"Found {len(customers)} active customer accounts."
            return {"messages": [AIMessage(content=response_text)]}

    @staticmethod
    async def purchasing_agent(state: ERPAgentState) -> Dict[str, Any]:
        org_id = state["organization_id"]
        vendors = await tool_list_vendors(org_id)
        response_text = f"Found {len(vendors)} registered suppliers."
        return {"messages": [AIMessage(content=response_text)]}

    @staticmethod
    async def finance_agent(state: ERPAgentState) -> Dict[str, Any]:
        org_id = state["organization_id"]
        accounts = await tool_list_accounts(org_id)
        response_text = f"Chart of Accounts contains {len(accounts)} configured accounts."
        return {"messages": [AIMessage(content=response_text)]}

    @staticmethod
    async def general_agent(state: ERPAgentState) -> Dict[str, Any]:
        return {
            "messages": [AIMessage(content="I am the ERP Master Agent. I can assist with Inventory, Sales, Purchasing, and Accounting queries.")],
        }
