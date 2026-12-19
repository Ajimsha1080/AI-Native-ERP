# Third-Party Data Processors Inventory (For Legal Review)

> **Notice:** This document is a technical inventory only, not legal advice or a legal commitment. Legal counsel must review, verify sub-processor DPAs, SCCs, retention periods, and regional residency requirements before publishing customer-facing privacy terms.

| Category | Third Party / Service | When Enabled | Data Potentially Sent |
|---|---|---|---|
| **LLM Inference** | OpenAI API | `OPENAI_API_KEY` set | User prompts, retrieved ERP records/document passages, conversation history |
| **LLM Inference** | Anthropic API | `ANTHROPIC_API_KEY` set | User prompts, retrieved ERP records/document passages, conversation history |
| **LLM Inference** | Google Gemini API | `GOOGLE_API_KEY` / `GEMINI_API_KEY` set | User prompts, retrieved ERP records/document passages, conversation history |
| **Embeddings** | OpenAI Embeddings API (or configured provider) | `OPENAI_API_KEY` / embedding provider set | Chunked text extracted from uploaded documents |
| **Text-to-Speech (TTS)** | Microsoft Edge TTS (`edge-tts`) | Default voice fallback when called via `POST /api/v1/tts/speak` | Sanitized chat/assistant response text sent for speech synthesis |
| **Text-to-Speech (TTS)** | OpenAI Audio / TTS API | `OPENAI_API_KEY` set & OpenAI voice selected | Sanitized chat/assistant response text |
| **Text-to-Speech (TTS)** | Sarvam AI TTS API | `SARVAM_API_KEY` set & Indic voice selected | Sanitized chat/assistant response text |
| **Billing** | Stripe | `STRIPE_SECRET_KEY` set | Organization ID, customer billing email, subscription metadata |
| **Email Delivery** | Configured SMTP server (e.g. AWS SES) | `SMTP_HOST` set | Recipient emails, names, verification/reset/invite links, invoice PDF attachments |
| **Observability** | Sentry | `SENTRY_DSN` set | Exception stack traces, request metadata, error context |
| **LLM Tracing** | LangSmith | `LANGCHAIN_TRACING_V2=true` & `LANGCHAIN_API_KEY` set | LLM inputs/outputs, tool call traces, latency |
| **OTLP Tracing** | Configured OTLP Collector | `OTEL_EXPORTER_OTLP_ENDPOINT` set | Distributed trace spans and service metadata |
| **Cloud Hosting & Storage** | AWS (ECS, RDS, ElastiCache, S3, CloudWatch, Secrets Manager) | Production deployment on AWS | Database records, uploaded original files (AES-256 SSE private S3), application/cost logs |
| **External ERP Connectors** | Shopify Admin API | Tenant connects Shopify credentials | Product catalog, customer, and order sync payloads |
| **External ERP Connectors** | QuickBooks Online API | Tenant connects QuickBooks credentials | Customer, item, invoice, and payment sync payloads |
| **External ERP Connectors** | Generic REST targets (SAP, Salesforce, NetSuite) | Tenant configures endpoint & credentials | Tenant-configured sync payloads |

## Open Items for Legal Counsel
1. Confirm whether each enabled processor requires a signed Data Processing Agreement (DPA) and Standard Contractual Clauses (SCCs).
2. Confirm explicit user consent/disclosure for **Text-to-Speech (TTS)** providers, especially `edge-tts` if used in production.
3. Confirm data retention timelines (30-day workspace deletion grace period, audit log retention, S3 object deletion propagation).
4. Confirm sub-processor list wording in `docs/legal/PRIVACY_POLICY.md` and `apps/web/src/app/privacy/page.tsx`.
