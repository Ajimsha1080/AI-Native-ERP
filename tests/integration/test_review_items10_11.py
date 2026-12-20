"""Tests for review Items 10 & 11: QB STARTPOSITION, Shopify Link cursor paging, and bank line sign check."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from packages.connectors.quickbooks import QuickBooksConnector
from packages.connectors.shopify import ShopifyConnector
from packages.erp.bank_reconciliation import parse_bank_csv


@pytest.mark.asyncio
async def test_quickbooks_uses_startposition_for_page_2():
    seen_queries = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_queries.append(req.url.params.get("query", ""))
        return httpx.Response(200, json={"QueryResponse": {"Customer": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        qb = QuickBooksConnector(str(uuid4()), str(uuid4()), {"realm_id": "1", "access_token": "t"}, client=hc)
        await qb.read("customers", {"limit": 50, "page": 1})
        await qb.read("customers", {"limit": 50, "page": 2})

    assert "startposition 1 maxresults 50" in seen_queries[0].lower()
    assert "startposition 51 maxresults 50" in seen_queries[1].lower()


@pytest.mark.asyncio
async def test_shopify_extracts_link_cursor_and_omits_filters_with_page_info():
    seen_urls = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        headers = {}
        if "page_info" not in req.url.params:
            headers["Link"] = '<https://demo.myshopify.com/admin/api/2024-04/products.json?limit=2&page_info=CURSOR_ABC>; rel="next"'
        return httpx.Response(200, json={"products": [{"id": 1}]}, headers=headers)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        sp = ShopifyConnector(str(uuid4()), str(uuid4()), {"shop_domain": "demo.myshopify.com", "access_token": "t"}, client=hc)
        await sp.read("products", {"limit": 2, "since": "2026-01-01T00:00:00+00:00"})
        assert sp.last_next_page_info == "CURSOR_ABC"
        await sp.read("products", {"limit": 2, "page_info": sp.last_next_page_info, "since": "2026-01-01T00:00:00+00:00"})
        assert sp.last_next_page_info is None

    assert "updated_at_min" in seen_urls[0]
    assert "page_info=CURSOR_ABC" in seen_urls[1]
    assert "updated_at_min" not in seen_urls[1]


def test_bank_reconciliation_never_matches_money_out_to_customer_payment():
    csv_text = "date,description,amount,currency\n2026-06-01,Vendor debit,-500.00,USD\n2026-06-01,Customer wire,500.00,USD\n"
    sess = parse_bank_csv(csv_text, "org-1")
    matched = sess.auto_match([{"id": "p1", "amount": Decimal("500.00"), "currency": "USD", "payment_date": date(2026, 6, 1)}])
    assert matched == 1
    debit_line = next(l for l in sess.lines if l.amount < 0)
    credit_line = next(l for l in sess.lines if l.amount > 0)
    assert debit_line.matched_payment_id is None
    assert credit_line.matched_payment_id == "p1"
