"""
Webhooks sent by connected providers.

Every connector has its own address and its own signing secret, so an event always belongs
to exactly one tenant. Accepted events are stored in the tenant's audit log.
"""
import base64
import hashlib
import hmac
import json
import logging
from typing import Optional
from uuid import UUID, uuid5

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from packages.database.models import AuditEvent, AuditEventType, Connector, ConnectorConfig
from packages.database.tenant_context import RawDB, set_tenant_context

logger = logging.getLogger("api.webhooks")

router = APIRouter(prefix="/webhooks", tags=["Enterprise Webhooks"])

MAX_BODY_BYTES = 1024 * 1024
_SIGNATURE_HEADERS = {
    "shopify": "x-shopify-hmac-sha256",
    "quickbooks": "intuit-signature",
}
_EVENT_HEADERS = ("x-shopify-topic", "x-event-type")


def signature_is_valid(payload: bytes, signature: Optional[str], secret: str) -> bool:
    """Check an HMAC-SHA256 signature given as hex, "sha256=<hex>" or base64."""
    if not signature:
        return False
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    given = signature.strip().removeprefix("sha256=").encode("utf-8")
    matches_hex = hmac.compare_digest(digest.hex().encode(), given.lower())
    matches_base64 = hmac.compare_digest(base64.b64encode(digest), given)
    return matches_hex or matches_base64


@router.post("/{organization_id}/{connector_id}", status_code=status.HTTP_202_ACCEPTED)
async def receive_webhook(organization_id: UUID, connector_id: UUID, request: Request, db: RawDB):
    """Verify, deduplicate and store one event."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Webhook body is too large")

    await set_tenant_context(db, organization_id)
    row = (
        await db.execute(
            select(Connector, ConnectorConfig.api_secret)
            .join(ConnectorConfig, ConnectorConfig.connector_id == Connector.id)
            .where(
                Connector.id == connector_id,
                Connector.organization_id == organization_id,
                Connector.is_active == True,  # noqa: E712
                ConnectorConfig.config_type == "credentials",
            )
        )
    ).first()
    secret = row[1] if row else None
    header = _SIGNATURE_HEADERS.get(row[0].provider if row else "", "x-webhook-signature")
    # The same answer for an unknown connector and a wrong signature reveals nothing
    if not secret or not signature_is_valid(body, request.headers.get(header), secret):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    connector = row[0]
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Webhook body is not valid JSON") from None

    # The same delivery always gets the same id, so a retry by the provider is stored once
    delivery = request.headers.get("x-shopify-webhook-id") or hashlib.sha256(body).hexdigest()
    event_id = uuid5(connector.id, delivery)
    if await db.get(AuditEvent, event_id):
        return {"status": "duplicate", "event_id": str(event_id)}
    event_name = next((request.headers[h] for h in _EVENT_HEADERS if h in request.headers), None)
    if not event_name and isinstance(payload, dict):
        event_name = payload.get("event") or payload.get("event_type")
    db.add(
        AuditEvent(
            id=event_id,
            organization_id=organization_id,
            event_type=AuditEventType.WEBHOOK_RECEIVED,
            event_name=f"Webhook: {str(event_name or 'event')[:200]}",
            description=f"Received from connector {connector.name}",
            meta_data={"connector_id": str(connector.id), "payload": payload},
            result="success",
        )
    )
    await db.commit()
    return {"status": "accepted", "event_id": str(event_id)}
