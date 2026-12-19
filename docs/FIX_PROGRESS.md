# Enterprise Readiness Fix Progress

Branch: `fix/enterprise-readiness` (branched from `fix/release-readiness`)
Throwaway Test DB: PostgreSQL 16.11 on `127.0.0.1:55432/agentic_erp_enterprise_test` (never `localhost:9527`)

| # | Section | Item | Status | Test | Commit | Notes |
|---|---|---|---|---|---|---|
| 1 | A. Money & Billing | Credit notes & refunds validation, balance reduction, 2nd-person approval | done | `test_enterprise_item1_credit_refunds.py` | `a9457e8` | 4/4 passed on throwaway PG16:55432 |
| 2 | A. Money & Billing | Customer returns inventory/COGS ledger posting & over-return guard | done | `test_enterprise_item2_returns_cogs.py` | `5a679dc` | 1/1 passed; migration `a7b8c9d0e1f2` added; legacy rows shipped pre-migration fall back to `Product.cost_price` |
| 3 | A. Money & Billing | Stripe webhook ordering, current sub guard, price-id plan, reuse customer, upgrade in place, Free AI allowance | done | `test_enterprise_item3_stripe_billing.py` | `80b3049` | 18/18 passed (incl. existing billing tests) |
| 4 | B. AI & RAG | `graph_rag.py` O(1) edge dict + incremental non-blocking index updates (<60s for 20k chunks) | todo | - | - | |
| 5 | B. AI & RAG | Unicode-aware matching in `grounding.py`, `bm25.py`, `pipeline.py` (Hindi, Tamil, Arabic, German, English) | todo | - | - | |
| 6 | B. AI & RAG | `guardrails.py` false positives/negatives (40 allowed / 40 blocked tests) | todo | - | - | |
| 7 | B. AI & RAG | Graph retrieval whole-name/id matching (no substring false positives) | todo | - | - | |
| 8 | B. AI & RAG | Approvals show names, line items, quantities, prices, currency, reason | todo | - | - | |
| 9 | B. AI & RAG | AI tools return currency with every amount; AI POs set currency | todo | - | - | |
| 10 | B. AI & RAG | Move parsing, OCR, embedding to Celery with status, retry, errors in UI | todo | - | - | |
| 11 | B. AI & RAG | Do not hold DB connection while waiting for an AI model | todo | - | - | |
| 12 | B. AI & RAG | Re-index command; never mix vectors from different embedding models | todo | - | - | |
| 13 | B. AI & RAG | pgvector indexed search with department filter & RLS | todo | - | - | Check extension availability |
| 14 | B. AI & RAG | Plan limits on `/speak`, single source of truth for token limits, atomic parallel cap | todo | - | - | |
| 15 | B. AI & RAG | `verify_fact_grounding` flags every unmatched number (or remove if unused) | todo | - | - | |
| 16 | B. AI & RAG | Paginate knowledge docs list; stream Command Center answers with pre-send output filter | todo | - | - | |
| 17 | B. AI & RAG | Store original uploads in private per-tenant S3 storage with deletion | todo | - | - | |
| 18 | B. AI & RAG | `evals/` runner + 20 samples (real model only with explicit flag) | todo | - | - | |
| 19 | C. Deploy & Ops | `deploy-aws.yml` & `scripts/deploy_aws.py` ECS revision register, migrate, rolling update, rollback | todo | - | - | |
| 20 | C. Deploy & Ops | Rewrite `docs/runbooks/aws_deployment.md` to match real Terraform, secrets, `app_user`, restore & rollback | todo | - | - | |
| 21 | C. Deploy & Ops | `security/rates.py` limit cookie sessions per verified user, IP limits for login, forged tokens | todo | - | - | |
| 22 | C. Deploy & Ops | `configure_structlog()` in API & workers, AI cost log for CloudWatch, OTel trace export | todo | - | - | |
| 23 | C. Deploy & Ops | Send invoice email through Celery with retries and idempotency | todo | - | - | |
| 24 | C. Deploy & Ops | One NAT gateway per AZ, DB pool size vs RDS limit check, staging load-test script | todo | - | - | |
| 25 | D. Enterprise | OIDC SSO per org, then SAML, then SCIM provisioning | todo | - | - | |
| 26 | D. Enterprise | Real Shopify & QuickBooks import (paging, mapping, dedup, incremental, retries, errors) | todo | - | - | |
| 27 | D. Enterprise | Bank reconciliation from CSV statements (auto match, manual match, undo) | todo | - | - | |
| 28 | D. Enterprise | Currency conversion (daily rates, base currency, realised FX gains/losses) | todo | - | - | |
| 29 | D. Enterprise | Budgets vs actuals & fixed assets with straight-line depreciation | todo | - | - | |
| 30 | D. Enterprise | Payroll documented as not supported (country-law dependent) | todo | - | - | |
| 31 | E. Honesty | Align README, KNOWN_LIMITATIONS, UI with reality (test counts, 3-tier memory, cross-encoder, connectors) | todo | - | - | |
| 32 | E. Honesty | List every third party receiving data (incl. TTS) for legal review | todo | - | - | |
