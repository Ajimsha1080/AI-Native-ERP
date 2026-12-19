import hashlib
import hmac
import os
import sys
import time

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from sqlalchemy.engine import make_url

# DATABASE_URL names the owner of the test database. The application under test connects as
# the restricted app_user role instead, as in production, so Row-Level Security applies.
APP_ROLE, APP_ROLE_PASSWORD = "app_user", "app_pass"
_owner_url = make_url(
    os.environ.get("TEST_OWNER_DATABASE_URL")
    or os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:9527/agentic_erp")
).set(drivername="postgresql+asyncpg")
ASYNC_TEST_DB_URL = _owner_url.render_as_string(hide_password=False)
APP_DB_URL = _owner_url.set(username=APP_ROLE, password=APP_ROLE_PASSWORD).render_as_string(hide_password=False)

STRIPE_TEST_WEBHOOK_SECRET = "whsec_test_secret"
os.environ.update(
    TEST_OWNER_DATABASE_URL=ASYNC_TEST_DB_URL,
    DATABASE_URL=APP_DB_URL,
    ENVIRONMENT="testing",
    RATE_LIMIT_ENABLED="false",
    STRIPE_WEBHOOK_SECRET=STRIPE_TEST_WEBHOOK_SECRET,
    # Tests must never reach a paid provider or a real mail server with a developer's keys
    OPENAI_API_KEY="",
    ANTHROPIC_API_KEY="",
    GOOGLE_API_KEY="",
    GEMINI_API_KEY="",
    SARVAM_API_KEY="",
    STRIPE_SECRET_KEY="",
    LANGCHAIN_TRACING_V2="false",
    LANGCHAIN_API_KEY="",
    SENTRY_DSN="",
    SMTP_HOST="",
)

from packages.auth.tokens import create_access_token
from packages.database.core import create_rls_policies, assert_rls_policies_active
from packages.database.models import Organization, OrganizationMember, User
from packages.database.models.base import Base


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_test_database():
    """Create the schema, the app_user role and the RLS policies as the database owner."""
    owner_engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    async with owner_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        exists = (await conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = 'app_user'"))).scalar()
        await conn.execute(
            text(
                f"{'ALTER' if exists else 'CREATE'} ROLE {APP_ROLE} WITH LOGIN PASSWORD '{APP_ROLE_PASSWORD}' "
                "NOSUPERUSER NOBYPASSRLS"
            )
        )
        await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}"))
        await conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"))
        await conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}"))
    await create_rls_policies(owner_engine)
    await owner_engine.dispose()
    await assert_rls_policies_active()
    yield


async def member_token(user_id, org_id, role: str, email: str = "", **claims) -> str:
    """
    Access token of a real member.

    The API reads the role from the database, so a token for a user who does not exist is
    refused. Missing organization, user and membership rows are created here.
    """
    engine = create_async_engine(ASYNC_TEST_DB_URL, echo=False)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
            if await session.get(Organization, org_id) is None:
                session.add(Organization(id=org_id, name="Test organization", slug=f"org-{org_id.hex}"))
                await session.flush()
            user = await session.get(User, user_id)
            if user is None:
                user = User(
                    id=user_id, email=email or f"{user_id.hex}@example.com", organization_id=org_id,
                    password_hash="not-a-login", first_name="Test", last_name="Member", is_active=True,
                )
                session.add(user)
                await session.flush()
            member = (
                await session.execute(
                    select(OrganizationMember).where(
                        OrganizationMember.user_id == user_id, OrganizationMember.organization_id == org_id
                    )
                )
            ).scalar_one_or_none()
            if member is None:
                session.add(OrganizationMember(organization_id=org_id, user_id=user_id, role=role))
            else:
                member.role = role
            await session.commit()
            email = user.email
    finally:
        await engine.dispose()
    return create_access_token(user_id=user_id, org_id=org_id, role=role, email=email, **claims)


def stripe_signature(payload: bytes) -> str:
    """Stripe-Signature header for a webhook body, as Stripe would send it."""
    timestamp = int(time.time())
    digest = hmac.new(
        STRIPE_TEST_WEBHOOK_SECRET.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


@pytest.fixture(autouse=True)
def mock_embedding_for_offline_tests(monkeypatch):
    """Provides test vectors for offline test runs when OpenAI API key is unset."""
    from packages.rag.embedding_service import embedding_service
    from packages.config.settings import settings
    import math

    api_key = getattr(settings, "openai_api_key", None)
    if not api_key or not str(api_key).startswith("sk-"):
        def _mock_call(texts, max_retries=3):
            import hashlib
            vectors = []
            for t in texts:
                words = t.lower().split()
                vec = [0.0] * embedding_service.dimension
                for w in words:
                    h = int(hashlib.md5(w.encode('utf-8')).hexdigest(), 16)
                    idx = h % embedding_service.dimension
                    sign = 1.0 if (h >> 4) % 2 == 0 else -1.0
                    vec[idx] += sign
                norm = math.sqrt(sum(x * x for x in vec))
                if norm > 0:
                    vec = [x / norm for x in vec]
                vectors.append(vec)
            return vectors

        monkeypatch.setattr(embedding_service, "_call_provider_with_retry", _mock_call)
