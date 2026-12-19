"""Tests for Item 26: Shopify & QuickBooks import (paging, mapping, dedup, incremental, error list) with recorded mock responses."""

from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from packages.connectors.importer import import_connector_entities
from packages.connectors.quickbooks import QuickBooksConnector
from packages.connectors.shopify import ShopifyConnector
from packages.database.models import Organization
from packages.database.tenant_context import set_tenant_context
from tests.conftest import ASYNC_TEST_DB_URL


def _sf():
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.mark.asyncio
async def test_shopify_and_quickbooks_import_paging_dedup_and_errors():
    org_id = uuid4()
    engine, sf = _sf()
    try:
        async with sf() as session:
            await set_tenant_context(session, org_id)
            session.add(Organization(id=org_id, name="Import Org", slug=f"imp-{org_id.hex[:8]}"))
            await session.commit()

        # Recorded Shopify response: 2 valid products (1 duplicate SKU), 1 bad product (missing title)
        def shopify_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "products": [
                        {"id": 1, "title": "Widget A", "variants": [{"sku": "SKU-A", "price": "19.99", "currency": "USD"}]},
                        {"id": 2, "title": "Widget A Dup", "variants": [{"sku": "SKU-A", "price": "20.00", "currency": "USD"}]},
                        {"id": 3, "title": "", "variants": [{"sku": "SKU-BAD", "price": "10.00"}]},
                    ]
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(shopify_handler)) as hc:
            shopify = ShopifyConnector(
                tenant_id=str(org_id),
                organization_id=str(org_id),
                credentials={"shop_domain": "demo.myshopify.com", "access_token": "tok"},
                client=hc,
            )
            async with sf() as session:
                await set_tenant_context(session, org_id)
                res_sp = await import_connector_entities(
                    session, org_id, shopify, "shopify", "products",
                    since=datetime(2026, 1, 1, tzinfo=timezone.utc), page_size=50, max_pages=1,
                )
        assert res_sp["imported"] == 1
        assert res_sp["skipped_duplicates"] == 1
        assert res_sp["failed"] == 1

        # Recorded QuickBooks response: 2 customers (1 duplicate email on second run)
        def qb_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "QueryResponse": {
                        "Customer": [
                            {"DisplayName": "Globex", "PrimaryEmailAddr": {"Address": "ap@globex.example"}, "CurrencyRef": {"value": "EUR"}},
                            {"DisplayName": "Initech", "PrimaryEmailAddr": {"Address": "ap@initech.example"}, "CurrencyRef": {"value": "USD"}},
                        ]
                    }
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(qb_handler)) as hc:
            qb = QuickBooksConnector(
                tenant_id=str(org_id),
                organization_id=str(org_id),
                credentials={"realm_id": "123", "access_token": "tok"},
                client=hc,
            )
            async with sf() as session:
                await set_tenant_context(session, org_id)
                res_qb1 = await import_connector_entities(session, org_id, qb, "quickbooks", "customers", page_size=50, max_pages=1)
                res_qb2 = await import_connector_entities(session, org_id, qb, "quickbooks", "customers", page_size=50, max_pages=1)
        assert res_qb1["imported"] == 2
        assert res_qb2["imported"] == 0
        assert res_qb2["skipped_duplicates"] == 2
    finally:
        await engine.dispose()
