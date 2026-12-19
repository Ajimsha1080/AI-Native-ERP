"""Tests for Item 21: rate limit cookie sessions per verified user, IP for login, forged tokens share IP."""

from types import SimpleNamespace
from uuid import uuid4

from packages.auth.tokens import create_access_token
from packages.security.rates import RateLimiter


def _req(path="/api/v1/sales/invoices", headers=None, cookies=None, ip="203.0.113.10"):
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        method="GET",
        headers=headers or {},
        cookies=cookies or {},
        client=SimpleNamespace(host=ip),
    )


def test_rate_limiter_uses_verified_user_for_cookie_and_bearer_and_ip_for_forged():
    u1, u2, org = uuid4(), uuid4(), uuid4()
    tok1 = create_access_token(user_id=u1, org_id=org, email="a@example.com", role="viewer")
    tok2 = create_access_token(user_id=u2, org_id=org, email="b@example.com", role="viewer")

    # Cookie sessions behind same shared IP get distinct per-user keys
    k1 = RateLimiter._caller(_req(cookies={"access_token": tok1}, ip="10.0.0.1"), per_session=True)
    k2 = RateLimiter._caller(_req(cookies={"access_token": tok2}, ip="10.0.0.1"), per_session=True)
    assert k1 == f"u:{u1}"
    assert k2 == f"u:{u2}"
    assert k1 != k2

    # Same verified user via Bearer and Cookie shares ONE bucket
    k1_bearer = RateLimiter._caller(_req(headers={"Authorization": f"Bearer {tok1}"}, ip="10.0.0.2"), per_session=True)
    assert k1_bearer == k1

    # Forged tokens NEVER get fresh buckets — they all collapse to caller IP
    kf1 = RateLimiter._caller(_req(headers={"Authorization": "Bearer forged-token-1"}, ip="198.51.100.7"), per_session=True)
    kf2 = RateLimiter._caller(_req(headers={"Authorization": "Bearer forged-token-2"}, ip="198.51.100.7"), per_session=True)
    assert kf1 == "ip:198.51.100.7"
    assert kf2 == "ip:198.51.100.7"

    # Login endpoint (per_session=False) always uses IP even with a valid token
    kl = RateLimiter._caller(_req(path="/api/v1/auth/login", cookies={"access_token": tok1}, ip="198.51.100.9"), per_session=False)
    assert kl == "ip:198.51.100.9"
