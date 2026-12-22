# AWS Production Deployment Runbook

This runbook matches the actual Terraform configuration in `infra/terraform/` and the CI/CD workflow in `.github/workflows/deploy-aws.yml`.

## Architecture

- **Edge:** Route 53 -> ALB (HTTPS 443 via ACM) -> Target Groups for `api` (port 8000) and `web` (port 3000)
- **Compute (Private App Subnets):** ECS Fargate services:
  - `${environment}-erp-api-service` (auto-scaling, `desired_count = 2`)
  - `${environment}-erp-web-service` (auto-scaling, `desired_count = 2`)
  - `${environment}-erp-worker-service` (Celery worker, `desired_count = 1`)
  - `${environment}-erp-beat-service` (Celery beat, **must remain 1**, `minimum_healthy_percent = 0`, `maximum_percent = 100`)
  - `${environment}-erp-migrate` (one-off Fargate task run before updating services)
- **Networking:** Multi-AZ VPC with one NAT gateway per availability zone (see `infra/terraform/vpc.tf`).
- **Data (Private Data Subnets):**
  - RDS PostgreSQL 16 (Row-Level Security enforced for `app_user`; note: `pgvector` extension is **not** required or enabled by default — vectors are currently stored as JSON and searched in memory)
  - ElastiCache Redis 7 (Celery broker/backend, rate limiting, caching)
  - Private S3 bucket (`S3_BUCKET`) with AES-256 SSE for original uploaded documents (workers do **not** share disk with the API)

All four ECS services have `deployment_circuit_breaker { enable = true, rollback = true }` and `lifecycle { ignore_changes = [task_definition] }`, so `terraform apply` does not revert commit-SHA revisions deployed by CI.

---

## 1. Provision Infrastructure

```bash
cd infra/terraform
terraform init
terraform plan \
  -var="environment=production" \
  -var="image_tag=<COMMIT_SHA>" \
  -var="acm_certificate_arn=arn:aws:acm:us-east-1:<ACCOUNT_ID>:certificate/<CERT_ID>" \
  -var="smtp_host=email-smtp.us-east-1.amazonaws.com" \
  -var="smtp_port=587" \
  -var="email_from=no-reply@example.com" \
  -out=tfplan
terraform apply tfplan
```

---

## 2. Configure Secrets in AWS Secrets Manager

Never put the RDS owner/superuser credentials in `DATABASE_URL`. The API and workers connect as the restricted `app_user` role (`NOSUPERUSER NOBYPASSRLS`) so PostgreSQL Row-Level Security applies. Only the one-off migrate task uses `MIGRATION_DATABASE_URL`.

```bash
aws secretsmanager put-secret-value \
  --secret-id "production/agentic-erp/app-secrets" \
  --secret-string '{
    "DATABASE_URL": "postgresql+asyncpg://app_user:<APP_DB_PASSWORD>@<RDS_ENDPOINT>:5432/agentic_platform",
    "MIGRATION_DATABASE_URL": "postgresql+asyncpg://<OWNER_USER>:<OWNER_PASSWORD>@<RDS_ENDPOINT>:5432/agentic_platform",
    "APP_DB_PASSWORD": "<APP_DB_PASSWORD>",
    "SECRET_KEY": "<MIN_32_CHAR_RANDOM_SECRET>",
    "ENCRYPTION_KEY": "<FERNET_KEY>",
    "REDIS_URL": "rediss://<REDIS_ENDPOINT>:6379/0",
    "STORAGE_TYPE": "s3",
    "S3_BUCKET": "<PRIVATE_UPLOADS_BUCKET>",
    "SMTP_HOST": "<SMTP_HOST>",
    "SMTP_PORT": "587",
    "SMTP_USER": "<SMTP_USER>",
    "SMTP_PASSWORD": "<SMTP_PASSWORD>",
    "EMAIL_FROM": "no-reply@example.com",
    "STRIPE_SECRET_KEY": "<STRIPE_SECRET_KEY>",
    "STRIPE_WEBHOOK_SECRET": "<STRIPE_WEBHOOK_SECRET>",
    "STRIPE_PRICE_ID_PRO": "<PRICE_ID_PRO>",
    "STRIPE_PRICE_ID_ENTERPRISE": "<PRICE_ID_ENTERPRISE>",
    "OPENAI_API_KEY": "<OPENAI_API_KEY>",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "METRICS_TOKEN": "<RANDOM_TOKEN>"
  }'
```

Every key listed in `backend_secrets` (`infra/terraform/ecs.tf`) must exist, or the tasks do not start. Leave unused ones as an empty string.

---

## 3. Automated Deployment (Commit-SHA Tag)

`.github/workflows/deploy-aws.yml` performs:
1. Build and push `api` and `web` images tagged with the exact commit SHA (`$IMAGE_TAG`), **never** `:latest`.
2. Record current task definition ARNs for `api`, `web`, `worker`, and `beat`.
3. Register new task definition revisions pointing to `:$IMAGE_TAG` for `migrate`, `api`, `web`, `worker`, and `beat`.
4. Run `${environment}-erp-migrate` with the new revision and wait for exit code `0` before touching services.
5. Update `api`, `web`, `worker`, and `beat` services to the new revisions and wait for `services-stable`.
6. On stabilization failure, automatically roll all four services back to their previous task definition ARNs.

---

## 4. Database Backup & Restore

### Automated / On-Demand Snapshot
```bash
aws rds create-db-snapshot \
  --db-instance-identifier <RDS_INSTANCE_ID> \
  --db-snapshot-identifier "erp-manual-$(date +%Y%m%d%H%M)"
```

### Logical Backup (`pg_dump`)
```bash
pg_dump --format=custom --no-owner --no-privileges "$MIGRATION_DATABASE_URL" -f backup.dump
```

### Restore & Re-Apply App Role Grants
1. Restore the RDS snapshot to a **new** DB instance (or restore `backup.dump` with `pg_restore --clean --if-exists --no-owner --dbname="$RESTORE_URL" backup.dump`).
2. Re-run Alembic migrations (`python -m alembic upgrade head`) as the owner role.
3. Verify `app_user` exists with `NOSUPERUSER NOBYPASSRLS` and has `SELECT, INSERT, UPDATE, DELETE` on all tables and `USAGE, SELECT` on all sequences in `public`.
4. Verify RLS is active on tenant tables (`SELECT relname, relrowsecurity FROM pg_class WHERE relkind = 'r' AND relrowsecurity = true;`).
5. Point `DATABASE_URL` and `MIGRATION_DATABASE_URL` to the restored endpoint and force a new deployment of `api`, `worker`, and `beat`.

---

## 5. Manual Rollback

1. List previous task definition revisions:
   ```bash
   aws ecs list-task-definitions --family-prefix production-erp-api --sort DESC --max-items 5
   ```
2. Update each service back to its previous known-good revision ARN:
   ```bash
   for svc in api web worker beat; do
     aws ecs update-service \
       --cluster production-agentic-erp-cluster \
       --service "production-erp-${svc}-service" \
       --task-definition "<PREVIOUS_${svc}_TD_ARN>" \
       --force-new-deployment
   done
   aws ecs wait services-stable --cluster production-agentic-erp-cluster \
     --services production-erp-api-service production-erp-web-service production-erp-worker-service production-erp-beat-service
   ```
3. Only downgrade Alembic migrations if a schema change is explicitly backwards-incompatible and you have a verified snapshot.

---

## 6. Post-Deploy Verification

- `GET https://<ALB_DNS>/health` returns HTTP `200`.
- `GET https://<ALB_DNS>/ready` returns HTTP `200` (DB and Redis reachable).
- CloudWatch alarms in `infra/terraform/cloudwatch.tf` show `OK`.
- Confirm Celery `worker` and `beat` each have running count `1` (never 2 beat tasks).
