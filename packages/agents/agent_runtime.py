"""
Layer 2: Intent Classification & 4-Way Routing Engine.

Dispatches requests across:
1. Transactional Action -> Tool Registry (e.g. check_order, adjust_stock, refund)
2. Greeting / Thanks -> Persona Responder (0ms LLM / 0 RAG instant response)
3. Human Escalation -> Live Support Queue Trigger
4. Knowledge Question -> Proceed to RAG Pipeline

With a language model, it sorts the questions and answers those about records through the ERP
tools. Without one, the patterns and fixed replies below are used.
"""

import asyncio
import logging
import re
import time
from typing import Any, Collection, Dict, List, Optional
from uuid import uuid4
from pydantic import BaseModel

from packages.agents.assistant import run_assistant
from packages.ai.litellm_gateway import litellm_gateway, llm_configured
from packages.rag.access import GLOBAL
from packages.rag.rag_engine import GroundedRAGResult, HybridRAGEngine
from packages.rag.tenant_index import tenant_index
from packages.agents.graph.tools.erp_tools import (
    tool_check_stock, tool_count_records, tool_list_products, tool_pending_invoices,
    tool_revenue_summary, tool_list_vendors, tool_list_accounts
)
from packages.database.core import AsyncSessionLocal
from packages.database.models import AuditEvent, AuditEventType
from packages.database.tenant_context import set_tenant_context


logger = logging.getLogger("agent.runtime")


class AgentRuntimeResponse(BaseModel):
    branch: str  # "transactional_action", "persona_responder", "human_escalation", "knowledge_rag"
    intent_description: str
    response_text: str
    latency_ms: float
    data: Optional[Dict[str, Any]] = None
    citations: List[Dict[str, Any]] = []
    groundedness_score: Optional[float] = None


class AgentRuntimeRouter:
    """Layer 2 Intent Classifier & 4-Way Dispatcher."""

    GREETING_PATTERNS = [
        r"^(hi|hello|hey|greetings|good morning|good afternoon|good evening)\b",
        r"\b(thank you|thanks|thx|appreciate it)\b",
        r"^how are you",
        r"^who are you"
    ]

    # Only a wish to reach a person. Questions about managers, agents or disputes are knowledge.
    ESCALATION_PATTERNS = [
        r"\b(?:speak|talk|chat|connect me|transfer me|put me through)\b.{0,20}\b(?:human|person|agent|representative|manager|supervisor|someone|support)\b",
        r"\b(?:need|want|get me|give me|call)\b.{0,12}\b(?:human|real person|live agent|representative|support ticket)\b",
        r"\bescalate (?:this|it|my|to a (?:human|person))\b",
        r"\b(?:file|make|submit|raise|open) a (?:complaint|support ticket)\b",
    ]

    CALCULATION_PATTERNS = [
        r"\b(calculate|total value|total inventory|total stock|sum of|total invoice|total outstanding|total balance|average price)\b"
    ]

    TRANSACTIONAL_PATTERNS = [
        r"\b(check stock|list products|show inventory|check order|view invoice|list vendors)\b",
        # A request to change something, not a question about how it is done
        r"^(?:please |can you |could you |i want to |i need to )*(?:adjust|create|update|refund|delete|cancel|change)\b",
    ]

    @staticmethod
    def _is_change_request(query: str) -> bool:
        return bool(re.search(r"\b(adjust|create|update|refund|delete|cancel|change)\b", query))

    def classify_intent(self, query: str) -> str:
        """Classifies query into one of 5 architecture branches."""
        q = query.strip().lower()

        # 1. Greeting / Thanks (0ms LLM / 0 RAG)
        if any(re.search(p, q) for p in self.GREETING_PATTERNS) and len(q.split()) <= 6:
            return "persona_responder"

        # 2. Human Escalation Trigger
        if any(re.search(p, q) for p in self.ESCALATION_PATTERNS):
            return "human_escalation"

        # 3. Calculation Action -> Deterministic Aggregations
        if any(re.search(p, q) for p in self.CALCULATION_PATTERNS):
            return "calculation_action"

        # 4. Transactional Action
        if any(re.search(p, q) for p in self.TRANSACTIONAL_PATTERNS):
            return "transactional_action"

        # 5. Knowledge Question -> RAG Pipeline
        return "knowledge_rag"

    async def dispatch(
        self,
        query: str,
        organization_id: Any,
        chat_history: Optional[List[Dict[str, str]]] = None,
        scope: Optional[str] = None,
        user_id: Any = None,
        user_role: str = "viewer",
        readable_departments: Optional[Collection[str]] = None,
    ) -> AgentRuntimeResponse:
        """
        Executes 5-way dispatch according to classified intent.

        Without `readable_departments` only documents for the whole organization are used.
        """
        started = time.perf_counter()
        departments = readable_departments if readable_departments is not None else {GLOBAL}
        response = await self._dispatch(
            query, organization_id, chat_history, scope, user_id, user_role, departments
        )
        response.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return response

    async def _classify_with_model(self, query: str, chat_history: Any) -> Optional[str]:
        """Let a model decide where a question is answered. None when it gives no usable reply."""
        recent = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in (chat_history or [])[-4:])
        try:
            response = await litellm_gateway.acompletion(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Sort the last message of a user of a business system. Reply with one word:\n"
                            "DATA - asks about, or wants to change, the company's current records: stock, products, "
                            "customers, vendors, orders, invoices, payments, accounts, totals\n"
                            "DOCUMENT - asks what a policy, rule, contract, procedure or other document says, or anything else\n"
                            "PERSON - wants to be put in contact with a person"
                        ),
                    },
                    {"role": "user", "content": f"{recent}\nLast message: {query}".strip()},
                ],
                max_tokens=10,
            )
            answer = (response.choices[0].message.content or "").upper()
        except Exception:
            logger.warning("Could not classify the question with a model", exc_info=True)
            return None
        found = [
            branch
            for word, branch in (
                ("DATA", "transactional_action"), ("DOCUMENT", "knowledge_rag"), ("PERSON", "human_escalation"),
            )
            if word in answer
        ]
        return found[0] if len(found) == 1 else None

    async def _ask_assistant(
        self, query: str, organization_id: Any, chat_history: Any, user_id: Any, user_role: str,
        readable_departments: Collection[str],
    ) -> AgentRuntimeResponse:
        result = await run_assistant(
            query, organization_id, user_id, user_role, history=chat_history, readable_departments=readable_departments
        )
        return AgentRuntimeResponse(
            branch="transactional_action",
            intent_description="Answered from ERP records",
            response_text=result["output"],
            latency_ms=0.0,
            data={"tools": [{"tool": c["tool"], "status": c["status"]} for c in result["tool_calls"]]},
        )

    async def _request_human(self, query: str, organization_id: Any, user_id: Any) -> str:
        """Store the request where administrators see it (audit log) and return its reference."""
        event_id = uuid4()
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, organization_id)
            session.add(
                AuditEvent(
                    id=event_id,
                    organization_id=organization_id,
                    user_id=user_id,
                    event_type=AuditEventType.SUPPORT_REQUEST,
                    event_name="Person requested in chat",
                    description=query[:1000],
                    result="success",
                )
            )
            await session.commit()
        return f"ESC-{str(event_id)[:8].upper()}"

    async def _dispatch(
        self, query: str, organization_id: Any, chat_history: Any, scope: Optional[str], user_id: Any,
        user_role: str, readable_departments: Collection[str],
    ) -> AgentRuntimeResponse:
        branch = self.classify_intent(query)
        if llm_configured() and branch not in ("persona_responder", "human_escalation"):
            branch = await self._classify_with_model(query, chat_history) or branch
            if branch in ("calculation_action", "transactional_action"):
                return await self._ask_assistant(
                    query, organization_id, chat_history, user_id, user_role, readable_departments
                )

        # BRANCH 1: Persona Responder (0ms LLM / 0 RAG)
        if branch == "persona_responder":
            q_lower = query.lower()
            if "thank" in q_lower or "thx" in q_lower:
                msg = "You're very welcome! Let me know if you need assistance with ERP workflows, inventory, or financial documents."
            else:
                msg = "Hello! I am your AI-Native ERP Assistant. How can I assist you with inventory, sales orders, procurement, or enterprise documents today?"
            return AgentRuntimeResponse(
                branch="persona_responder",
                intent_description="Instant Greeting & Conversational Courtesy (0ms LLM / 0 RAG)",
                response_text=msg,
                latency_ms=0.5,
                data={"cached": True}
            )

        # BRANCH 2: Human Escalation Trigger
        if branch == "human_escalation":
            ticket_id = await self._request_human(query, organization_id, user_id)
            msg = (
                f"I have recorded your request for a person to help you (reference {ticket_id}). Your organization's "
                "administrators can see it in the audit log. If it is urgent, please also contact them directly."
            )
            return AgentRuntimeResponse(
                branch="human_escalation",
                intent_description="Request for a person, recorded for administrators",
                response_text=msg,
                latency_ms=2.0,
                data={"ticket_id": ticket_id, "status": "recorded"}
            )

        # BRANCH 3: Calculation Action -> Deterministic Arithmetic Aggregation
        if branch == "calculation_action":
            q_lower = query.lower()
            calc_data = {}
            if "stock" in q_lower or "inventory" in q_lower:
                items = await tool_check_stock(organization_id)
                total_qty = sum(item.get("quantity", 0.0) for item in items)
                msg = f"Calculated total inventory stock on hand: {total_qty:,.2f} units across {len(items)} warehouse records."
                calc_data = {"calculation": "sum_inventory_quantity", "total_units": total_qty, "records": len(items)}
            elif "invoice" in q_lower:
                totals = (await tool_revenue_summary(organization_id))["by_currency"]
                msg = "Calculated invoice totals: " + (
                    "; ".join(
                        f"{t['currency']} {t['invoiced']:,.2f} invoiced on {t['invoice_count']} invoices, "
                        f"{t['collected']:,.2f} collected, {t['outstanding']:,.2f} outstanding"
                        for t in totals
                    )
                    or "there are no issued invoices yet"
                ) + "."
                calc_data = {"calculation": "invoice_totals", "by_currency": totals}
            elif "vendor" in q_lower or "supplier" in q_lower:
                count = await tool_count_records(organization_id, "vendors")
                msg = f"Calculated count of approved vendors: {count} vendors."
                calc_data = {"calculation": "count_vendors", "count": count}
            elif "customer" in q_lower:
                count = await tool_count_records(organization_id, "customers")
                msg = f"Calculated count of registered customers: {count} customers."
                calc_data = {"calculation": "count_customers", "count": count}
            elif "account" in q_lower:
                accs = await tool_list_accounts(organization_id)
                msg = f"Retrieved chart of accounts: {len(accs)} active general ledger accounts."
                calc_data = {"calculation": "count_accounts", "count": len(accs)}
            else:
                msg = (
                    "I can calculate totals for stock, invoices, vendors, customers and accounts. "
                    "Which of these do you need?"
                )
                calc_data = {"status": "needs_clarification"}

            return AgentRuntimeResponse(
                branch="calculation_action",
                intent_description="Deterministic ERP Aggregation & Calculation Service",
                response_text=msg,
                latency_ms=10.0,
                data=calc_data
            )

        # BRANCH 4: Transactional Action -> Tool Registry
        if branch == "transactional_action":
            q_lower = query.lower()
            tool_data = {}
            if not self._is_change_request(q_lower) and ("stock" in q_lower or "inventory" in q_lower):
                items = await tool_check_stock(organization_id)
                msg = f"Retrieved live inventory stock across {len(items)} warehouse locations."
                tool_data = {"tool": "check_stock", "records": len(items)}
            elif not self._is_change_request(q_lower) and "product" in q_lower:
                prods = await tool_list_products(organization_id)
                msg = f"Found {len(prods)} products" + (": " + ", ".join(p["name"] for p in prods[:10]) if prods else "") + "."
                tool_data = {"tool": "list_products", "records": len(prods), "items": prods[:10]}
            elif not self._is_change_request(q_lower) and "invoice" in q_lower:
                invs = await tool_pending_invoices(organization_id)
                msg = f"{len(invs)} invoices are awaiting payment" + (
                    ": " + "; ".join(
                        f"{i['invoice_number']} ({i['currency']} {i['outstanding']:,.2f} due {i['due_date']})" for i in invs[:10]
                    ) if invs else ""
                ) + "."
                tool_data = {"tool": "check_pending_invoices", "records": len(invs), "items": invs[:10]}
            elif not self._is_change_request(q_lower) and ("vendor" in q_lower or "supplier" in q_lower):
                vends = await tool_list_vendors(organization_id)
                msg = f"Found {len(vends)} approved enterprise vendors."
                tool_data = {"tool": "list_vendors", "records": len(vends)}
            else:
                msg = (
                    "I can't make this change from chat, and nothing was changed. Please create the request on the "
                    "relevant page; changes to stock, purchase orders, payments and journals then go through approval."
                )
                tool_data = {"status": "not_executed"}

            return AgentRuntimeResponse(
                branch="transactional_action",
                intent_description="Direct ERP Tool Registry Execution",
                response_text=msg,
                latency_ms=12.0,
                data=tool_data
            )

        # BRANCH 5: Knowledge Question -> Proceed to 10-Stage RAG Pipeline
        async with AsyncSessionLocal() as session:
            await set_tenant_context(session, organization_id)
            pipeline = await tenant_index.engine_for(session, organization_id)
        # Synchronous pipeline (embeddings, model): keep it off the event loop
        rag_result: GroundedRAGResult = await asyncio.to_thread(
            HybridRAGEngine(pipeline=pipeline).execute_rag,
            query=query,
            chat_history=chat_history,
            scope=scope,
            organization_id=organization_id,
            allowed_departments=readable_departments,
        )

        return AgentRuntimeResponse(
            branch="knowledge_rag",
            intent_description="10-Stage Hybrid RAG Pipeline & Anti-Hallucination Gate",
            response_text=rag_result.answer,
            latency_ms=45.0,
            citations=rag_result.citations,
            groundedness_score=rag_result.groundedness_score,
            data={
                "status": rag_result.status,
                "is_grounded": rag_result.is_grounded,
                "reformulated_query": rag_result.reformulated_query,
                "pipeline_layers": rag_result.pipeline_layers
            }
        )


# Global Agent Runtime Instance
agent_runtime = AgentRuntimeRouter()
