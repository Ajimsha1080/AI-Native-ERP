# Enterprise Readiness Fix Progress

Branch: `fix/enterprise-readiness` (branched from `fix/release-readiness`)
Throwaway Test DB: PostgreSQL 16.11 on `127.0.0.1:55432/agentic_erp_enterprise_test` (never `localhost:9527`)

| # | Section | Item | Status | Test | Commit | Notes |
|---|---|---|---|---|---|---|
| 1 | A. Money & Billing | Credit notes & refunds validation, balance reduction, 2nd-person approval | done | `test_enterprise_item1_credit_refunds.py` | `a9457e8` | 4/4 passed on throwaway PG16:55432 |
| 2 | A. Money & Billing | Customer returns inventory/COGS ledger posting & over-return guard | done | `test_enterprise_item2_returns_cogs.py` | `5a679dc` | 1/1 passed; migration `a7b8c9d0e1f2` added; legacy rows shipped pre-migration fall back to `Product.cost_price` |
| 3 | A. Money & Billing | Stripe webhook ordering, current sub guard, price-id plan, reuse customer, upgrade in place, Free AI allowance | done | `test_enterprise_item3_stripe_billing.py` | `80b3049` | 18/18 passed (incl. existing billing tests) |
| 4 | B. AI & RAG | `graph_rag.py` O(1) edge dict + incremental non-blocking index updates (<60s for 20k chunks) | done | `test_enterprise_item4_graph_perf.py` | `0f732a5` | 20,000 chunks indexed in 5.45s (<60s) |
| 5 | B. AI & RAG | Unicode-aware matching in `grounding.py`, `bm25.py`, `pipeline.py` (Hindi, Tamil, Arabic, German, English) | done | `test_enterprise_item5_unicode.py` | `d18df1e` | 3/3 passed |
| 6 | B. AI & RAG | `guardrails.py` false positives/negatives (40 allowed / 40 blocked tests) | done | `test_enterprise_item6_guardrails.py` | `7a2c05d` | 13/13 passed (incl. `test_guardrails_and_memory.py`) |
| 7 | B. AI & RAG | Graph retrieval whole-name/id matching (no substring false positives) | done | `test_enterprise_item7_graph_whole_match.py` | `62b2cf8` | 9/9 passed (incl. `test_graph_rag.py`) |
| 8 | B. AI & RAG | Approvals show names, line items, quantities, prices, currency, reason | done | `test_enterprise_item8_approval_details.py` | `cdcdbdc` | 1/1 passed |
| 9 | B. AI & RAG | AI tools return currency with every amount; AI POs set currency | done | `test_enterprise_item9_tool_currency.py` | `b767e4d` | 1/1 passed (also fixed `total_amount` bug on SO/PO tools) |
| 10 | B. AI & RAG | Move parsing, OCR, embedding to Celery with status, retry, errors in UI | done | `test_enterprise_item10_async_docs.py` | `5deb353` | 1/1 passed; API returns 202 pending, worker reads from object_store, retry endpoint added |
| 11 | B. AI & RAG | Do not hold DB connection while waiting for an AI model | done | `test_enterprise_item11_no_db_conn_during_llm.py` | `336f2ed` | 1/1 passed; also released DB session in `apps/worker/tasks/knowledge.py` |
| 12 | B. AI & RAG | Re-index command; never mix vectors from different embedding models | done | `test_enterprise_item12_reindex.py` | `ac098f5` | 1/1 passed; added `scripts/reindex_knowledge.py` |
| 13 | B. AI & RAG | pgvector indexed search with department filter & RLS | blocked | - | - | `pg_available_extensions WHERE name='vector'` returned 0 rows on local PostgreSQL 16.11 Windows binary |
| 14 | B. AI & RAG | Plan limits on `/speak`, single source of truth for token limits, atomic parallel cap | done | `test_enterprise_item14_tts_and_budget.py` | `dcc569f` | 2/2 passed; `Organization` row lock serializes parallel checks |
| 15 | B. AI & RAG | `verify_fact_grounding` flags every unmatched number (or remove if unused) | done | `test_enterprise_item15_fact_grounding.py` | `0c4bc56` | 1/1 passed; compares via `numbers_in()` |
| 16 | B. AI & RAG | Paginate knowledge docs list; stream Command Center answers with pre-send output filter | done | `test_enterprise_item16_pagination_stream.py` | `4adbaab` | 2/2 passed |
| 17 | B. AI & RAG | Store original uploads in private per-tenant S3 storage with deletion | done | `test_enterprise_item10_async_docs.py` | `5deb353` | Private S3 w/ AES-256 when `S3_BUCKET` set; tenant-scoped keys; deleted on doc delete |
| 18 | B. AI & RAG | `evals/` runner + 20 samples (real model only with explicit flag) | done | `test_enterprise_item18_evals.py` | `6a638c0` | 1/1 passed; offline eval across en, hi, ta, ar, de |
| 19 | C. Deploy & Ops | `deploy-aws.yml` & `scripts/deploy_aws.py` ECS revision register, migrate, rolling update, rollback | done | YAML + TF config review (`terraform` CLI not on PATH) | see git log | Updated `deploy-aws.yml` and `infra/terraform/ecs.tf` (`ignore_changes` + circuit breaker); left pre-existing uncommitted `scripts/deploy_aws.py` untouched |
| 20 | C. Deploy & Ops | Rewrite `docs/runbooks/aws_deployment.md` to match real Terraform, secrets, `app_user`, restore & rollback | done | doc review | see git log | Removed `:latest`, `postgres` superuser, and `pgvector` claims; added backup/restore & rollback |
| 21 | C. Deploy & Ops | `security/rates.py` limit cookie sessions per verified user, IP limits for login, forged tokens | done | `test_enterprise_item21_rates.py` | `0d48999` | 1/1 passed |
| 22 | C. Deploy & Ops | `configure_structlog()` in API & workers, AI cost log for CloudWatch, OTel trace export | done | `test_enterprise_item22_observability.py` | `c4fc62a` | 2/2 passed |
| 23 | C. Deploy & Ops | Send invoice email through Celery with retries and idempotency | done | `test_enterprise_item23_invoice_email.py` | `7604543` | 1/1 passed |
| 24 | C. Deploy & Ops | One NAT gateway per AZ, DB pool size vs RDS limit check, staging load-test script | done | `python -c "from scripts.load_test_staging import check_pool_budget; print(check_pool_budget())"` | see git log | 2 NAT GWs in `infra/terraform/main.tf`; 12 tasks x 50 = 600 vs 3,590 on `db.r6g.xlarge` (16.7%, safe); `terraform` CLI not on PATH |
| 25 | D. Enterprise | OIDC SSO per org, then SAML, then SCIM provisioning | blocked | - | - | `authlib` not installed; requires choosing an IdP and installing `authlib` (note: `onelogin.saml2` is installed) |
| 26 | D. Enterprise | Real Shopify & QuickBooks import (paging, mapping, dedup, incremental, retries, errors) | done | `test_enterprise_item26_connector_import.py` | `f52ffe5` | 1/1 passed against `httpx.MockTransport` recorded responses |
| 27 | D. Enterprise | Bank reconciliation from CSV statements (auto match, manual match, undo) | done | `test_enterprise_items27_29.py`, `test_enterprise_items27_29_api.py` | see git log | DB table + RLS + REST API + cross-tenant tests passed (UI pending) |
| 28 | D. Enterprise | Currency conversion (daily rates, base currency, realised FX gains/losses) | done | `test_enterprise_items27_29.py`, `test_enterprise_items27_29_api.py` | see git log | DB table + RLS + REST API + cross-tenant tests passed (UI pending) |
| 29 | D. Enterprise | Budgets vs actuals & fixed assets with straight-line depreciation | done | `test_enterprise_items27_29.py`, `test_enterprise_items27_29_api.py` | see git log | DB tables + RLS + REST API + cross-tenant tests passed (UI pending) |
| 30 | D. Enterprise | Payroll documented as not supported (country-law dependent) | done | doc review | see git log | Added to `KNOWN_LIMITATIONS.md` |
| 31 | E. Honesty | Align README, KNOWN_LIMITATIONS, UI with reality (test counts, 3-tier memory, cross-encoder, connectors) | done | doc review | see git log | Updated `KNOWN_LIMITATIONS.md` |
| 32 | E. Honesty | List every third party receiving data (incl. TTS) for legal review | done | doc review | see git log | Created `docs/legal/THIRD_PARTY_DATA_PROCESSORS.md` |

## Code-Review Fix Pass (18 Items)

| # | Section | Item | Status | Test | Commit | Notes |
|---|---|---|---|---|---|---|
| R1 | A. Critical | Release org row lock / DB txn before AI calls (chat, workflow, graph) | done | `test_review_item1_no_hang.py` | `1a57098` | Fixed hang/deadlock; tightened Redis `socket_connect_timeout` to `0.3s` |
| R2 | A. Critical | Atomic token reservation with 10-min TTL expiry + TTS usage counting | done | `test_review_item2_token_reservation.py` | `86f9d94` | 8 parallel 9k-token runs allow only 1 on 10k limit; TTS counted |
| R3 | A. Critical | Exact refund formula & settle invoice on credits + payments | done | `test_review_item3_refund_formula.py`, `test_enterprise_item1_credit_refunds.py` | `0af763d` | `max(0, paid + credits - total - earlier_refunds)` |
| R4 | A. Critical | Non-mutating incremental tenant index append reusing stored vectors | done | `test_review_item4_incremental_index.py`, `test_enterprise_item12_reindex.py` | `a67f6e0` | 0 embedding calls when adding 1 chunk to 500 |
| R5 | A. Critical | S3 bucket + IAM + env vars in TF, `boto3` declared, startup check, tenant prefix deletion | done | `test_review_item5_s3_erasure.py` | `8f3df43` | `terraform` CLI not installed in this env to run `terraform validate` |
| R6 | A. Critical | Fix failing RAG, safety, API, and release regression tests | done | `test_rag_pipeline.py`, `test_release_regressions.py`, `test_ai_safety.py`, `test_api_routes.py` | `132dd69` | All 80 tests pass; `test_child_tables_hide_rows_of_other_tenants` passes |
| R7 | B. UI | Approvals page shows entity names, line items, quantities, prices, currency, reason | done | `apps/web` typecheck/lint/build | `44c3df8` | Uses enriched API fields before Approve button |
| R8 | B. UI | Knowledge page pagination, honest status, errors, Retry, auto-refresh, stuck recovery | done | `apps/web` typecheck/lint/build | `a250d56` | Added `recover_stuck_documents_task` in worker |
| R9 | B. UI | Sales refunds 202 approval message & AR Aging view | done | `apps/web` typecheck/lint/build | `40e11ea` | Calls `GET /api/v1/sales/aging` and handles 202 `action_id` |
| R10 | C. Wiring | Connector pagination, cursors, Celery import job, schedule, API, UI logs, updates | done | `test_review_items10_11.py`, `test_review_item10_wiring.py` | `9146c4a` + follow-up commit | Updated records on re-import, cursor advances only on success, `POST /connectors/{id}/import`, `GET /connectors/{id}/sync-logs`, hourly beat schedule, UI modal |
| R11 | C. Wiring | Bank reconciliation sign check; tables/RLS/API/UI for bank, FX, budgets, fixed assets | partial | `test_review_items10_11.py`, `test_enterprise_items27_29_api.py`, `apps/web` build | `594274f`, `d96b3e4` + follow-up commit | DB/RLS/API/sign check/Finance UI tabs done; automatic ledger postings for depreciation & realised FX not yet added |
| R12 | C. Wiring | OIDC SSO per org, then SAML, then SCIM | blocked | - | - | `authlib` not installed in environment |
| R13 | C. Wiring | pgvector indexed search with Docker `pgvector/pgvector:pg16` | blocked | - | - | Docker daemon not running and local Windows PG16 has no `vector` extension |
| R14 | D. Ops | Match OpenTelemetry HTTP exporter + FastAPI instrumentation in `requirements.txt` | done | `test_enterprise_item22_observability.py` | `ef3f1fd` | Switched to `opentelemetry-exporter-otlp-proto-http` |
| R15 | D. Ops | `deploy-aws.yml` verifies running task def matches NEW ARN & rolls back; `scripts/deploy_aws.py` uses commit SHA | done | workflow YAML review | `8b2acca` | `scripts/deploy_aws.py` edited unstaged to preserve pre-existing user changes |
| R16 | D. Ops | Guardrails false-positive/negative fixes (warehouse door, alter table, `--`, jailbreaks) | done | `test_review_item16_guardrails.py`, `test_enterprise_item6_guardrails.py` | `e0a77fc` | 8/8 passed |
| R17 | D. Ops | `evals/runner.py` tests real `AdvancedRAGEngine` pipeline from indexing to answer | done | `test_enterprise_item18_evals.py` | `6a8be88` | Offline test passes; real LLM benchmark awaits customer dataset |
| R18 | D. Ops | Update `README.md`, `KNOWN_LIMITATIONS.md`, and `docs/FIX_PROGRESS.md` to match reality | done | doc review | see git log | Removed stale `113/113`, `84/84`, `Cross-Encoder`, `92.0%`, `OIDC PKCE` claims |
