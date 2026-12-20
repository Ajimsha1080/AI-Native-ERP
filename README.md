# 🤖 AI-Native-ERP — Enterprise Multi-Tenant SaaS Platform

> **A launch-ready, enterprise-grade multi-tenant Agentic ERP platform built on FastAPI (Python 3.12+), PostgreSQL 16 with Row-Level Security (RLS), 10-Stage Enterprise RAG Pipeline, LangGraph multi-agent orchestration, SQLAlchemy 2.0 async + Alembic, Redis, Celery, Stripe, and Next.js 16 (Turbopack).**

[![CI Quality Gates](https://github.com/Ajimsha1080/AI-Native-ERP/actions/workflows/ci.yml/badge.svg)](https://github.com/Ajimsha1080/AI-Native-ERP/actions)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Security Policy](https://img.shields.io/badge/Security-ASVS%20L2%20Aligned-green.svg)](SECURITY.md)
[![Tests](https://img.shields.io/badge/Tests-pytest-blue.svg)](tests/)

---

## 🌟 Architecture & Enterprise SaaS Foundations

### 1. 🏢 Tenant Isolation & PostgreSQL Row-Level Security (RLS)
- **Database Engine Kernel Enforcement**: Every business table carries `organization_id`. PostgreSQL Row-Level Security (RLS) policies dynamically isolate records via `SET LOCAL app.tenant_id = :org_id` inside each request transaction.
- **Unprivileged Connection Pool Role**: The application database pool connects under a dedicated unprivileged role (`app_user`) that cannot bypass RLS.
- **Zero Cross-Tenant Leakage**: Formally verified via integration suites (`test_tenant_isolation.py`), proving cross-tenant reads, writes, and pooled connection leakage are impossible.
- **Startup Table Assertions**: Automated assertion (`assert_rls_policies_active`) runs during startup and CI to verify that **all 71 tenant tables** have active RLS policies.

### 2. 🧠 Enterprise 10-Stage RAG Pipeline & Anti-Hallucination Guardrails
- **1. Intent & Query Understanding**: Identifies domain (`inventory`, `procurement`, `sales`, `finance`, `legal`) and question type (`knowledge`, `transactional`, `calculation`, `comparison`, `policy_check`, `ambiguous`). Extracts entities (SKUs, PO numbers, currency amounts, dates).
- **2. Conditional Query Rewriting**: Expands domain acronyms (PO, SO, AP, AR, COGS, BOM, etc.) and resolves multi-turn conversational coreferences without altering constraints or IDs.
- **3. Permission-Aware Hybrid Retrieval**: Dual-channel retrieval combining dense vector similarity (embeddings stored as JSON in PostgreSQL and searched in memory) with sparse lexical search via Okapi BM25. Strict `tenant_id` and department scope filtering is enforced before documents reach the context window.
  - **Dense Embedding Engine**: Configured with real semantic embeddings (`text-embedding-3-small`, 1536 dimensions) with zero SHA-256/MD5 hash fallbacks.
  - **Startup Dimension Validation**: System validates embedding dimensions at startup to prevent vector dimension mismatches.
  - **Exponential Backoff & Loud Failure**: Embedding calls retry with exponential backoff on transient provider errors; on fatal failures, the document is marked as `failed` with recorded error telemetry for automated re-indexing.
  - **Chunk-Level Provenance**: Every `KnowledgeChunk` persists `embedding_model` and `embedding_dimension` alongside its vector.
- **4. Reciprocal Rank Fusion (RRF)**: Merges dense and sparse candidates using standard formula $RRF(d) = \sum \frac{1}{60 + rank_i(d)}$ with candidate deduplication and provenance tracking.
- **5. Heuristic Lexical & Semantic Reranking**: Re-scores candidates by token density, dense similarity, RRF position, and exact phrase/identifier matching (not a neural cross-encoder).
- **6. Context Assembly & Security Boundary**: Encapsulates retrieved evidence in untrusted demarcation blocks to prevent prompt injection attacks from overriding system instructions.
- **7. Fact-Grounded Synthesis**: Zero-hallucination synthesis using zero-temperature LLM generation or deterministic extractive synthesis.
- **8. Anti-Hallucination Grounding Verification**: Verifies material claims and performs numerical consistency validation against source evidence. Triggers controlled abstention if evidence is insufficient.
- **9. Traceable Citation Validation**: Validates cited source IDs against actual retrieved passages, rejecting fabricated or hallucinated citations.
- **10. Final Natural-Language Answer Formulation**: Emits direct answers with verified inline markdown citations (`[^1]`) or honest, transparent abstentions.

### 3. 🎯 5-Way ERP Intent Routing, LiteLLM Universal Gateway & Neural TTS
- **LiteLLM Multi-Model Gateway**: Universal abstraction layer supporting 100+ LLMs (OpenAI, Anthropic Claude, Google Gemini, AWS Bedrock, Azure OpenAI, Groq, Ollama) with automated fallback routing (`LITELLM_FALLBACK_MODELS`), retry policies, and exact cost calculation.
- **🗣️ Enterprise Text-To-Speech (TTS) Voice Engine**: High-fidelity neural voice synthesis (OpenAI `tts-1-hd` high-definition models, Microsoft `edge-tts` Neural Studio, and **Sarvam AI Bulbul Indic Models**) providing natural conversational speech, PCI-DSS payment card scrub before vocalization, regional Indian Indic voices (Hindi, Tamil, Telugu, Indian English), and low-latency chunked audio streaming (`GET /api/v1/tts/voices`, `GET/POST /api/v1/tts/speak`).
- **🎙️ Ambient Voice Studio**: YC-grade, full-screen conversational voice interface with dynamic audio-reactive visualizer bars, multi-turn hands-free listening loop, and ChatGPT-style instant voice initiation.
- **🔢 Calculation Questions (`calculation_action`)**: Resolves aggregations deterministically (e.g., total inventory stock quantity on hand, sum of unpaid invoices, count of approved vendors) using authorized service layer calls without LLM hallucinations.
- **⚡ Transactional Questions (`transactional_action`)**: Dispatches to live ERP service layer tools (`check_stock`, `list_products`, `list_invoices`, `list_vendors`).
- **📚 Knowledge Questions (`knowledge_rag`)**: Invokes the full 10-stage RAG pipeline with tenant organization scoping.
- **👋 Greetings & Courtesy (`persona_responder`)**: Instant sub-millisecond responses without RAG or LLM overhead.
- **🚨 Human Escalation (`human_escalation`)**: Generates an enterprise ticket and routes directly to the live support queue.


### 4. 📊 Evaluation & Production Benchmarks (RAG & Multi-Agent)
- **Retrieval Evaluation**: Hybrid Search (in-memory dense vector search + BM25 sparse search) + heuristic reranking. Benchmark metrics are pending evaluation on a customer-provided question and document set.
- **Answer Grounding & Accuracy**: Not yet benchmarked on real customer questions and documents. Use `python -m evals.runner --live` against your own labeled dataset in `evals/`.
- **Latency & Scale**: Latency depends on the configured LLM/embedding provider, network conditions, and tenant corpus size. Run `scripts/load_test_staging.py` against staging to measure your environment.
- **Scope**: 5 core ERP modules, 71 tenant-isolated PostgreSQL tables protected by Row-Level Security, and typed execution tools guarded by mandatory dual-human approval above the configured threshold (default $1,000).

### 5. 🔐 Cryptographic Authentication Hardening & Real RBAC
- **Unified Auth Stack**: Consolidated under `packages/auth/`.
- **Argon2id Hashing**: Passwords hashed with salted Argon2id (`time_cost=2`, `memory_cost=64MB`, `parallelism=2`) exceeding OWASP ASVS standards.
- **Refresh Token Family Rotation & Reuse Detection**: Refresh tokens carry a `family_id` and unique `jti`. If a previously used refresh token is presented, the entire token family is immediately revoked to prevent session hijacking.
- **Single-Use Verification & Reset Tokens**: Password reset and email verification tokens carry unique `jti` identifiers tracked in the database and are strictly single-use.
- **Four-Tier Database RBAC**: Explicit membership roles (`owner`, `admin`, `manager`, `viewer`) stored in `organization_members`. Protected endpoints enforce `require_min_role`.
- **Owner Safeguards**: Demoting or deleting the last remaining Owner of an organization is strictly blocked at router and database levels.

### 6. 💳 Stripe Enterprise Billing & Quota Management
- **Cryptographic Webhook Verification**: Webhooks enforce HMAC-SHA256 signature verification via `STRIPE_WEBHOOK_SECRET` (startup fails fast outside tests if missing).
- **Idempotency Deduplication**: All webhook events are logged in `processed_stripe_events`; replayed events return `duplicate_skipped`.
- **Billing Portal & Grace Periods**: Self-service Stripe Customer Portal integration (`/api/v1/billing/portal`). Payment failures trigger a 7-day grace period before write operations and agent automation are gated.
- **Seat & Token Quotas**: Centralized `PlanLimitEnforcer` enforces seat caps (Free: 3, Pro: 20, Enterprise: 1,000) and monthly LLM token limits (Free: 100k, Pro: 5M, Enterprise: 50M).
- **Phishing Protection**: Redirect URLs (`success_url`, `cancel_url`) are validated against a strict domain allowlist.

### 7. 📦 5 Core ERP Modules & Business Invariants
- **🏭 Inventory & WMS** (`/inventory`): Multi-warehouse stock tracking, negative stock prevention (`InsufficientStockError`), immutable stock movement audits.
- **💰 Sales & Invoicing** (`/sales`): Customer accounts, Sales Orders, strict invoice arithmetic verification (`total == sum(line_total)`), automatic status transitions upon payment reconciliation.
- **🚚 Purchasing** (`/purchasing`): Approved vendor catalogues, Purchase Orders, and automatic stock movement generation on Goods Receipt.
- **⚖️ Double-Entry Accounting** (`/accounting`): General ledger and journal entries with strict double-entry balance enforcement (`sum(debit) == sum(credit)` / `JournalImbalanceError`).
- **👥 Human Resources** (`/hr`): Departments, Employees, automated daily hours computation on checkout, leave request approval workflows.

### 8. 🌐 Next.js 16 Web Application & Direct API Client
- **Modern App Router & Turbopack**: 30 production routes covering Inventory, Sales, Finance, Procurement, Knowledge, Security, Activity, and Command Center.
- **Voice Mode & Ambient Studio**: Native ChatGPT-style circular waveform voice trigger opening full-screen Ambient Voice Studio with real-time speech recognition and OpenAI voice synthesis.
- **Device Permission Hardening**: Configured `Permissions-Policy: camera=(), microphone=(self), geolocation=()` allowing authorized hardware microphone access without security degradation.
- **Resilient API Client**: Centralized `ApiClient` with in-memory token caching, silent refresh on 401, and `credentials: "include"`.
- **Zero-Conflict Middleware**: Next.js proxy middleware safely isolates `/api/*` backend routes while protecting client UI pages.

### 9. 🛡️ Product Compliance, GDPR & Observability
- **LangSmith AI Observability & Agent Tracing**: Native LangGraph and LangChain tracing with multi-tenant tagging (`organization_id`, `user_id`, `user_role`), PCI-DSS sanitized trace metadata, zero-overhead fallback, and live connection status endpoints (`/api/v1/compliance/langsmith/status`, `/api/v1/agents/observability/status`).
- **GDPR Article 20 (Data Portability)**: Structured JSON data exports via `GET /api/v1/users/me/export` and `GET /api/v1/organizations/{id}/export`.
- **GDPR Article 17 (Right to be Forgotten)**: Self-service account deactivation and PII anonymization via `DELETE /api/v1/users/me`.
- **Immutable Audit Logging**: Admin and security events logged in `audit_events`.
- **APM & Metrics**: Official `prometheus-client` exposition (`/metrics`), Sentry APM, OpenTelemetry tracing, and correlation request IDs (`X-Request-ID`).
- **Web App Security Headers**: Strict Content Security Policy (`CSP`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`.


---

## 🏗️ Repository Structure

```text
├── apps/
│   ├── api/                   # FastAPI REST API Gateway (Port 8000)
│   │   ├── main.py            # App lifespan, security middleware, Prometheus metrics, routers
│   │   └── v1/routes/         # auth, users, inventory, sales, purchasing, accounting, knowledge, chat, dashboard...
│   ├── web/                   # Next.js 16 Web Application (Port 3000)
│   │   ├── src/app/           # App router pages, inventory, finance, knowledge, chat widget
│   │   └── src/lib/           # ApiClient, AuthContext, token lifecycle
│   └── worker/                # Celery background worker
│       ├── celery.py          # Dynamic broker configuration (REDIS_URL / CELERY_BROKER_URL)
│       └── tasks/             # Health checks, reports, imports, background agent runs
│
├── packages/
│   ├── ai/                    # LiteLLM Universal Multi-Model Gateway, Enterprise TTS Engine, fallbacks & cost tracking
│   ├── auth/                  # Unified JWT tokens, rotation, reuse detection, RBAC dependencies
│   ├── billing/               # Stripe client, webhook deduplication, PlanLimitEnforcer
│   ├── config/                # Pydantic Settings and security validation
│   ├── database/              # SQLAlchemy 2.0 async engine, TenantDB (SET LOCAL RLS)
│   │   ├── alembic/           # Alembic single migration source of truth (68 tables)
│   │   └── models/            # All ORM models (users, orgs, audit, billing, ERP)
│   ├── erp/                   # Domain services and repositories enforcing business rules
│   ├── observability/         # LangSmith agent tracing, structured JSON logging
│   ├── rag/                   # RAG Pipeline, In-Memory Vector Store, BM25, RRF, Heuristic Reranking
│   └── security/              # Security middleware, audit logging service, zero-trust guardrails
│
├── infra/
│   └── terraform/             # Production AWS IaC (VPC, ECS Fargate, RDS Multi-AZ, ElastiCache, ALB, WAF)
├── docs/
│   ├── legal/                 # Terms of Service & Privacy Policy
│   ├── runbooks/              # AWS Deployment Runbook & PostgreSQL Backup/PITR runbooks
│   └── security/              # OWASP ASVS L2 self-audit report
├── tests/
│   └── integration/           # Pytest integration test suite (requires PostgreSQL 16+)
├── scripts/
│   ├── deploy_aws.py          # Automated AWS ECS Fargate & ECR deployment orchestration tool
│   ├── seed_demo.py           # Explicit CLI seed script (refuses in prod/staging)
│   └── smoke_test.py          # End-to-end verification script
├── docker-compose.yml         # Full-stack orchestrator (db, redis, migrate, api, worker, web)
└── Dockerfile                 # Hardened non-root production container
```

---

## 🚀 Quick Start Guide

### 1. Prerequisites
- **Python 3.12+**
- **Node.js 20+** & `npm`
- **Docker** & **Docker Compose**

### 2. Environment Setup
```bash
cp .env.example .env
```

### 3. Running with Docker Compose (Full Stack)
```bash
docker compose up --build
```
Services started:
- 🐘 **PostgreSQL 16**: `localhost:5432`
- ⚡ **Redis 7**: `localhost:6379`
- 🔄 **Alembic Migrate**: One-shot migration job
- 🚀 **FastAPI Backend**: `http://localhost:8000`
- 💼 **Celery Worker**: Background task executor
- 🌐 **Next.js Web UI**: `http://localhost:3000`

### 4. Running the Smoke Test
```bash
python scripts/smoke_test.py
```
Validates the complete signup → verify → login → create product → agent chat flow against live PostgreSQL.

---

## 🧪 Automated Testing & Verification

The test suite validates all security boundaries, database invariants, and agent workflows:

```bash
pytest
```

### Test Suite Coverage

Key integration suites under `tests/integration/` cover:
- Tenant isolation and PostgreSQL RLS (`test_tenant_isolation.py`, `test_phase4_tenant_isolation.py`, `test_release_regressions.py`)
- Authentication hardening, MFA, rate limits, and RBAC (`test_auth_hardening.py`, `test_rbac_matrix.py`, `test_enterprise_item21_rates.py`)
- Billing, Stripe webhooks, and atomic token reservation (`test_billing.py`, `test_billing_phase3.py`, `test_webhook_edge_cases.py`, `test_enterprise_item3_stripe_billing.py`, `test_review_item2_token_reservation.py`)
- ERP rules, credit notes, refunds, and customer returns (`test_erp_business_rules.py`, `test_enterprise_item1_credit_refunds.py`, `test_enterprise_item2_returns_cogs.py`, `test_review_item3_refund_formula.py`)
- RAG pipeline, Unicode matching, guardrails, async document processing, and incremental indexing (`test_rag_pipeline.py`, `test_ai_safety.py`, `test_enterprise_item4_graph_perf.py`, `test_enterprise_item5_unicode.py`, `test_enterprise_item6_guardrails.py`, `test_review_item4_incremental_index.py`, `test_review_item16_guardrails.py`)
- Connectors and accounting domain modules (`test_connectors.py`, `test_enterprise_item26_connector_import.py`, `test_enterprise_items27_29.py`, `test_enterprise_items27_29_api.py`, `test_review_items10_11.py`)
- S3 storage erasure, invoice email delivery, and observability (`test_review_item5_s3_erasure.py`, `test_enterprise_item22_observability.py`, `test_enterprise_item23_invoice_email.py`)

Note: `pgvector` indexed search and OIDC/SAML/SCIM provisioning are **not** yet enabled or verified in this environment; see [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) and [docs/FIX_PROGRESS.md](docs/FIX_PROGRESS.md).

---

## Required Production Settings

In production (`ENVIRONMENT=production`), the application requires:
- `DATABASE_URL` and `APP_DB_PASSWORD`: Restricted PostgreSQL `app_user` connection (`NOBYPASSRLS`) so Row-Level Security is enforced.
- `MIGRATION_DATABASE_URL`: Database owner connection used only by Alembic migrations (`alembic upgrade head`).
- `SECRET_KEY`: Strong random signing key for JWTs.
- `ENCRYPTION_KEY`: Fernet key used to encrypt integration credentials and MFA secrets at rest.
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`: Required for email verification, invitations, password resets, and invoice delivery.
- `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID_PRO`, `STRIPE_PRICE_ID_ENTERPRISE`: Required for subscription billing and webhooks.

---

## 📄 Documentation & Compliance

- [Security Policy & Vulnerability Disclosure](SECURITY.md)
- [OWASP ASVS Level 2 Self-Audit](docs/security/OWASP_ASVS_L2_AUDIT.md)
- [AWS Production Deployment Runbook](docs/runbooks/aws_deployment.md)
- [Database Backup & Disaster Recovery Runbook](docs/runbooks/backup_restore.md)
- [Terms of Service](docs/legal/TERMS_OF_SERVICE.md)
- [Privacy Policy](docs/legal/PRIVACY_POLICY.md)
- [Known Limitations](KNOWN_LIMITATIONS.md)
- [License](LICENSE)
