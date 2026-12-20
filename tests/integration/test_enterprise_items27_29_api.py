"""Integration & cross-tenant RLS tests for Items 27, 28, and 29 accounting API endpoints."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import app
from tests.conftest import member_token


@pytest.mark.asyncio
async def test_bank_fx_budgets_assets_api_and_cross_tenant_isolation():
    org1, org2 = uuid4(), uuid4()
    tok1 = await member_token(uuid4(), org1, "manager")
    tok2 = await member_token(uuid4(), org2, "manager")
    h1 = {"Authorization": f"Bearer {tok1}"}
    h2 = {"Authorization": f"Bearer {tok2}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # ── Item 27: Bank reconciliation CSV ──
        csv_body = "date,description,amount,currency,reference\n2026-06-01,Deposit,250.00,USD,REF-1\n"
        r_up = await client.post(
            "/api/v1/accounting/bank-statements/upload",
            headers=h1,
            json={"csv_text": csv_body, "default_currency": "USD", "auto_match": True},
        )
        assert r_up.status_code == 201, r_up.text
        line_id = r_up.json()["lines"][0]["id"]

        assert len((await client.get("/api/v1/accounting/bank-statements", headers=h1)).json()) == 1
        assert len((await client.get("/api/v1/accounting/bank-statements", headers=h2)).json()) == 0

        r_undo = await client.post(f"/api/v1/accounting/bank-statements/{line_id}/undo", headers=h1)
        assert r_undo.status_code == 200
        # Cross-tenant undo must 404
        assert (await client.post(f"/api/v1/accounting/bank-statements/{line_id}/undo", headers=h2)).status_code == 404

        # ── Item 28: FX rates & conversion ──
        r_fx = await client.post(
            "/api/v1/accounting/fx-rates",
            headers=h1,
            json={"rate_date": "2026-06-01", "from_currency": "EUR", "to_currency": "USD", "rate": "1.10"},
        )
        assert r_fx.status_code == 201, r_fx.text
        assert len((await client.get("/api/v1/accounting/fx-rates", headers=h2)).json()) == 0

        r_conv = await client.get(
            "/api/v1/accounting/fx-rates/convert?amount=100&from_currency=EUR&to_currency=USD&rate_date=2026-06-01",
            headers=h1,
        )
        assert r_conv.status_code == 200
        assert Decimal(r_conv.json()["converted_amount"]) == Decimal("110.00")
        # Cross-tenant convert has no rate -> 404
        assert (
            await client.get(
                "/api/v1/accounting/fx-rates/convert?amount=100&from_currency=EUR&to_currency=USD&rate_date=2026-06-01",
                headers=h2,
            )
        ).status_code == 404

        # ── Item 29: Budgets & Fixed Assets ──
        r_acct = await client.post(
            "/api/v1/accounting/accounts",
            headers=h1,
            json={"code": "5000", "name": "Operating Expenses", "account_type": "expense", "currency": "USD"},
        )
        assert r_acct.status_code == 201, r_acct.text
        r_b = await client.post(
            "/api/v1/accounting/budgets",
            headers=h1,
            json={"account_code": "5000", "period": "2026-Q2", "currency": "USD", "amount": "1000.00"},
        )
        assert r_b.status_code == 201, r_b.text
        assert len((await client.get("/api/v1/accounting/budgets/variance?period=2026-Q2", headers=h1)).json()) == 1
        assert len((await client.get("/api/v1/accounting/budgets/variance?period=2026-Q2", headers=h2)).json()) == 0

        r_fa = await client.post(
            "/api/v1/accounting/fixed-assets",
            headers=h1,
            json={
                "name": "Server Rack",
                "purchase_date": date(2026, 1, 1).isoformat(),
                "cost": "1200.00",
                "salvage_value": "0.00",
                "useful_life_months": 12,
                "currency": "USD",
            },
        )
        assert r_fa.status_code == 201, r_fa.text
        asset_id = r_fa.json()["id"]
        assert len((await client.get("/api/v1/accounting/fixed-assets", headers=h2)).json()) == 0
        r_sched = await client.get(f"/api/v1/accounting/fixed-assets/{asset_id}/schedule", headers=h1)
        assert r_sched.status_code == 200
        assert len(r_sched.json()["schedule"]) == 12
        assert Decimal(r_sched.json()["schedule"][-1]["net_book_value"]) == Decimal("0.00")
        assert (await client.get(f"/api/v1/accounting/fixed-assets/{asset_id}/schedule", headers=h2)).status_code == 404
