"""
Notification tasks: account emails, alerts and run notifications over SMTP.
"""

import asyncio
import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from typing import Any, Dict, List, Optional
from urllib.parse import quote
from uuid import UUID

from celery import shared_task
from sqlalchemy import select

from apps.worker.runtime import async_task, tenant_session
from packages.config import get_settings
from packages.database.models import AuditEvent, AuditEventType, User, Workflow, WorkflowExecution
from packages.database.models.erp.agent_runs import AgentRun

logger = logging.getLogger("worker.notifications")
settings = get_settings()


def _dispatch_smtp_sync(
    recipient_email: str,
    subject: str,
    html_content: str,
    text_content: Optional[str] = None,
    attachment_name: Optional[str] = None,
    attachment_bytes: Optional[bytes] = None,
) -> bool:
    """Send one email. Returns False when it was not sent."""
    if not settings.smtp_host:
        if settings.is_production:
            logger.error("Email was not sent: SMTP_HOST is not configured")
            return False
        logger.info("[no SMTP_HOST] Email not sent. Subject: '%s'. Text: %s", subject, text_content)
        return True

    msg = MIMEMultipart("mixed" if attachment_bytes else "alternative")
    msg["From"] = settings.email_from
    msg["To"] = recipient_email
    msg["Subject"] = " ".join(subject.split())
    msg.attach(MIMEText(text_content or subject, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))
    if attachment_bytes and attachment_name:
        from email.mime.application import MIMEApplication
        part = MIMEApplication(attachment_bytes, _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=attachment_name)
        msg.attach(part)

    try:
        context = ssl.create_default_context()
        if settings.smtp_port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10, context=context)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
        with server:
            if settings.smtp_port != 465 and (settings.smtp_user or server.ehlo()[0] and server.has_extn("starttls")):
                server.starttls(context=context)
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.sendmail(settings.email_from, [recipient_email], msg.as_string())
        return True
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Email '%s' was not sent: %s", msg["Subject"], type(exc).__name__)
        return False


async def send_email_async(
    recipient_email: str,
    subject: str,
    html_content: str,
    text_content: Optional[str] = None
) -> bool:
    """Send one email without blocking the event loop."""
    return await asyncio.to_thread(_dispatch_smtp_sync, recipient_email, subject, html_content, text_content)


def _page(title: str, paragraphs: List[str], button: Optional[str] = None, url: Optional[str] = None) -> str:
    """HTML email. All arguments are plain text and are escaped here."""
    body = "".join(
        f'<p style="color: #475569; font-size: 15px; line-height: 1.6;">{escape(p)}</p>' for p in paragraphs
    )
    link = (
        f'<div style="margin: 28px 0;"><a href="{escape(url, quote=True)}" style="background: #2563eb; color: #ffffff; '
        f'padding: 12px 24px; border-radius: 8px; text-decoration: none; font-weight: 600; display: inline-block;">'
        f"{escape(button or 'Open')}</a></div>"
        if url
        else ""
    )
    return (
        '<!DOCTYPE html><html><body style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, '
        'sans-serif; background: #f8fafc; padding: 30px;"><div style="max-width: 540px; margin: 0 auto; '
        'background: #ffffff; border-radius: 12px; padding: 32px; border: 1px solid #e2e8f0;">'
        f'<h2 style="color: #0f172a; margin-top: 0;">{escape(title)}</h2>{body}{link}</div></body></html>'
    )


def _web_url(path: str, token: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}{path}?token={quote(token, safe='')}"


def _send_link(email: str, subject: str, title: str, paragraphs: List[str], button: str, url: str) -> Dict[str, Any]:
    sent = _dispatch_smtp_sync(
        email, subject, _page(title, paragraphs, button, url), "\n\n".join([title, *paragraphs, url])
    )
    return {"status": "sent" if sent else "failed", "recipient": email}


@shared_task(bind=True, name="notifications.send_verification_email")
def send_verification_email_task(self, email: str, verification_token: str, user_name: str) -> Dict[str, Any]:
    """Sends email verification link to newly registered user."""
    return _send_link(
        email,
        "Verify your Agentic ERP account",
        f"Welcome to Agentic ERP, {user_name}!",
        [
            "Please confirm your email address to activate your workspace.",
            "If you did not sign up for an account, you can ignore this email.",
        ],
        "Verify email address",
        _web_url("/verify", verification_token),
    )


@shared_task(bind=True, name="notifications.send_password_reset_email")
def send_password_reset_email_task(self, email: str, reset_token: str, user_name: str) -> Dict[str, Any]:
    """Sends password reset link to user."""
    return _send_link(
        email,
        "Reset your Agentic ERP password",
        "Password reset",
        [
            f"Hello {user_name}, we received a request to reset your password.",
            "The link works for 60 minutes. If you did not request this, you can ignore this email.",
        ],
        "Reset password",
        _web_url("/reset-password", reset_token),
    )


@shared_task(bind=True, name="notifications.send_invitation_email")
def send_invitation_email_task(
    self, email: str, invite_token: str, user_name: str, organization_name: str
) -> Dict[str, Any]:
    """Sends an invited user the link to choose a password."""
    return _send_link(
        email,
        f"You have been invited to {organization_name} on Agentic ERP",
        f"Join {organization_name}",
        [
            f"Hello {user_name}, you have been invited to work with {organization_name} on Agentic ERP.",
            "Choose a password to activate your account. The link works for 72 hours.",
        ],
        "Choose a password",
        _web_url("/reset-password", invite_token),
    )


@async_task(bind=True, max_retries=3, name="notifications.send_invoice_email")
async def send_invoice_email_task(self, organization_id: str, invoice_id: str) -> Dict[str, Any]:
    """Send an invoice PDF by email via Celery with retries and duplicate-send protection."""
    from uuid import UUID

    from sqlalchemy import select

    from apps.worker.runtime import tenant_session
    from packages.database.models import AuditEvent, AuditEventType
    from packages.erp.pdf import build_invoice_pdf
    from packages.erp.repositories.sales_repo import SalesRepository

    try:
        org_id = UUID(organization_id)
        inv_id = UUID(invoice_id)

        async with tenant_session(org_id) as session:
            repo = SalesRepository(session)
            invoice = await repo.get_invoice(inv_id)
            if not invoice or invoice.organization_id != org_id:
                return {"status": "missing", "invoice_id": invoice_id}

            # Idempotency guard: never send the same invoice email twice.
            existing = (
                await session.execute(
                    select(AuditEvent.id).where(
                        AuditEvent.organization_id == org_id,
                        AuditEvent.event_name == f"Invoice Emailed: {invoice.invoice_number}",
                        AuditEvent.result == "success",
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return {"status": "duplicate_skipped", "invoice_id": invoice_id}

            if not invoice.customer_id:
                return {"status": "no_customer", "invoice_id": invoice_id}
            customer = await repo.get_customer(invoice.customer_id)
            if not customer or not customer.email:
                return {"status": "no_email", "invoice_id": invoice_id}

            recipient = customer.email
            inv_num = invoice.invoice_number
            currency = invoice.currency
            total = invoice.total_amount
            pdf_bytes = build_invoice_pdf(invoice, customer.name)

        sent = _dispatch_smtp_sync(
            recipient_email=recipient,
            subject=f"Invoice {inv_num}",
            html_content=f"<p>Please find attached invoice {inv_num} for {currency} {total}.</p>",
            text_content=f"Please find attached invoice {inv_num} for {currency} {total}.",
            attachment_name=f"invoice-{inv_num}.pdf",
            attachment_bytes=pdf_bytes,
        )
        if not sent:
            raise RuntimeError(f"SMTP delivery failed for invoice {inv_num}")

        async with tenant_session(org_id) as session:
            session.add(
                AuditEvent(
                    organization_id=org_id,
                    event_type=AuditEventType.ACTION_EXECUTE,
                    event_name=f"Invoice Emailed: {inv_num}",
                    description=f"Invoice {inv_num} PDF emailed to {recipient}.",
                    result="success",
                    meta_data={"invoice_id": str(inv_id), "recipient": recipient},
                )
            )
            await session.commit()
        return {"status": "sent", "invoice_id": invoice_id, "recipient": recipient}
    except Exception as exc:
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=2 ** self.request.retries)
        return {"status": "failed", "invoice_id": invoice_id, "error": str(exc)}


@async_task(bind=True, name="notifications.send_alerts")
async def send_alerts_task(
    self,
    organization_id: str,
    alert_type: str,
    recipient_ids: List[str],
    alert_data: Dict[str, Any]
) -> Dict[str, Any]:
    """Email an alert to members of one organization and record it in the audit log."""
    title = str(alert_data.get("title") or f"Alert: {alert_type}")
    message = str(alert_data.get("message") or "An alert has been triggered")
    sent, failures = 0, []
    async with tenant_session(organization_id) as session:
        users = {
            user.id: user
            for user in (
                await session.execute(select(User).where(User.id.in_([UUID(r) for r in recipient_ids])))
            ).scalars()
        }
        for recipient_id in recipient_ids:
            user = users.get(UUID(recipient_id))
            if user is None:
                failures.append(f"User {recipient_id} not found")
                continue
            delivered = await send_email_async(user.email, title, _page(title, [message]), message)
            if delivered:
                sent += 1
            else:
                failures.append(f"Email to user {recipient_id} was not sent")
            session.add(
                AuditEvent(
                    organization_id=UUID(organization_id),
                    user_id=user.id,
                    user_email=user.email,
                    event_type=AuditEventType.SECURITY_ALERT,
                    event_name=title[:255],
                    description=message,
                    result="success" if delivered else "failure",
                    meta_data=alert_data,
                )
            )
        await session.commit()
    return {
        "status": "completed" if not failures else ("partial" if sent else "failed"),
        "alert_type": alert_type,
        "recipients": len(recipient_ids),
        "successful": sent,
        "failed": len(failures),
        "failures": failures,
    }


@async_task(bind=True, name="notifications.send_workflow_notifications")
async def send_workflow_notifications_task(
    self, organization_id: str, workflow_execution_id: str
) -> Dict[str, Any]:
    """Email the person who started a workflow about its result."""
    async with tenant_session(organization_id) as session:
        row = (
            await session.execute(
                select(WorkflowExecution, Workflow, User.email)
                .join(Workflow, Workflow.id == WorkflowExecution.workflow_id)
                .join(User, User.id == WorkflowExecution.triggered_by_id, isouter=True)
                .where(
                    WorkflowExecution.id == UUID(workflow_execution_id),
                    Workflow.organization_id == UUID(organization_id),
                )
            )
        ).first()
    if row is None:
        raise ValueError(f"Workflow execution {workflow_execution_id} not found")
    execution, workflow, recipient = row
    title = f"Workflow '{workflow.name}': {execution.status}"
    lines = [f"Run {execution.id} ended with status {execution.status}."]
    if execution.error_message:
        lines.append(execution.error_message)
    return await _notify(recipient, title, lines, {"workflow_execution_id": workflow_execution_id})


@async_task(bind=True, name="notifications.send_agent_notifications")
async def send_agent_notifications_task(self, organization_id: str, agent_execution_id: str) -> Dict[str, Any]:
    """Email the person who started an agent run about its result."""
    async with tenant_session(organization_id) as session:
        row = (
            await session.execute(
                select(AgentRun, User.email)
                .join(User, User.id == AgentRun.user_id, isouter=True)
                .where(AgentRun.id == UUID(agent_execution_id), AgentRun.organization_id == UUID(organization_id))
            )
        ).first()
    if row is None:
        raise ValueError(f"Agent run {agent_execution_id} not found")
    run, recipient = row
    lines = [f"Your request '{run.prompt[:500]}' ended with status {run.status}."]
    return await _notify(recipient, f"Agent run: {run.status}", lines, {"agent_execution_id": agent_execution_id})


async def _notify(recipient: Optional[str], title: str, lines: List[str], reference: Dict[str, str]) -> Dict[str, Any]:
    if not recipient:
        return {"status": "skipped", "reason": "The run was not started by a user", **reference}
    sent = await send_email_async(recipient, title, _page(title, lines), "\n".join(lines))
    return {"status": "completed" if sent else "failed", "recipient": recipient, "email_sent": sent, **reference}
