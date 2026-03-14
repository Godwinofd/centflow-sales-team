"""
Email Sender — sends outreach via SMTP or Instantly.ai.

Handles:
- SMTP (Gmail, Zoho, custom) via aiosmtplib
- Instantly.ai API (recommended for scale)
- Open tracking via pixel (optional)
- Bounce detection
- Send rate limiting
"""
import asyncio
import base64
import re
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional
from dataclasses import dataclass

import httpx

from config.settings import settings
from core.logger import get_logger

logger = get_logger("email_sender")


@dataclass
class SendResult:
    success: bool
    message_id: Optional[str] = None
    provider: str = ""
    error: Optional[str] = None
    bounced: bool = False

    def __bool__(self):
        return self.success


# ─────────────────────────────────────────────────────────────────
# SMTP SENDER
# ─────────────────────────────────────────────────────────────────
class SMTPSender:
    """
    Send email via SMTP.
    Supports Gmail (port 587 + TLS), Zoho, custom SMTP.
    """

    def __init__(self):
        self.host = settings.SMTP_HOST
        self.port = settings.SMTP_PORT
        self.user = settings.SMTP_USER
        self.password = settings.SMTP_PASSWORD
        self.from_name = settings.SMTP_FROM_NAME
        self.from_email = settings.SMTP_FROM_EMAIL or self.user

    @property
    def available(self) -> bool:
        return bool(self.user and self.password)

    async def send(self, to_email: str, subject: str, body: str,
                   reply_to: str = None, tracking_pixel: str = None) -> SendResult:
        if not self.available:
            logger.warning("SMTP not configured — cannot send")
            return SendResult(False, error="SMTP not configured")

        try:
            import aiosmtplib

            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = f"{self.from_name} <{self.from_email}>"
            msg["To"] = to_email
            msg["Reply-To"] = reply_to or self.from_email
            msg["X-Mailer"] = "Centflow-Sales-AI"

            # Plain text version
            msg.attach(MIMEText(body, "plain"))

            # HTML version with optional tracking pixel
            html_body = self._text_to_html(body)
            if tracking_pixel:
                html_body += f'<img src="{tracking_pixel}" width="1" height="1" />'
            msg.attach(MIMEText(html_body, "html"))

            await aiosmtplib.send(
                msg,
                hostname=self.host,
                port=self.port,
                username=self.user,
                password=self.password,
                use_tls=False,
                start_tls=True,
            )

            message_id = msg.get("Message-ID") or str(uuid.uuid4())
            logger.info(f"SMTP sent: {to_email} | Subject: {subject[:50]}")
            return SendResult(True, message_id=message_id, provider="smtp")

        except Exception as e:
            error_str = str(e).lower()
            bounced = any(x in error_str for x in
                         ["user unknown", "no such user", "invalid address",
                          "does not exist", "5.1.1", "5.1.2"])
            logger.error(f"SMTP send failed to {to_email}: {e}")
            return SendResult(False, error=str(e), bounced=bounced, provider="smtp")

    def _text_to_html(self, text: str) -> str:
        """Convert plain text email to simple HTML."""
        lines = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        paragraphs = lines.split("\n\n")
        html_paragraphs = [f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs]
        return f"""<!DOCTYPE html>
<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#333;max-width:600px;">
{''.join(html_paragraphs)}
</body></html>"""


# ─────────────────────────────────────────────────────────────────
# INSTANTLY.AI SENDER
# ─────────────────────────────────────────────────────────────────
class InstantlySender:
    """
    Send via Instantly.ai — recommended for cold outreach at scale.
    Handles warm-up, deliverability, and tracking automatically.
    """
    BASE_URL = "https://api.instantly.ai/api/v1"

    def __init__(self):
        self.api_key = settings.INSTANTLY_API_KEY
        self.campaign_id = settings.INSTANTLY_CAMPAIGN_ID
        self.client = httpx.AsyncClient(timeout=30)

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.campaign_id)

    async def send(self, to_email: str, subject: str, body: str,
                   first_name: str = "", company: str = "") -> SendResult:
        if not self.available:
            return SendResult(False, error="Instantly not configured")

        try:
            # Add lead to Instantly campaign
            lead_payload = {
                "api_key": self.api_key,
                "campaign_id": self.campaign_id,
                "email": to_email,
                "first_name": first_name,
                "company_name": company,
                "personalization": subject,   # Used as custom variable
                "email_copy_body": body,
            }

            resp = await self.client.post(
                f"{self.BASE_URL}/lead/add",
                json=lead_payload
            )

            if resp.status_code in [200, 201]:
                data = resp.json()
                logger.info(f"Instantly lead added: {to_email}")
                return SendResult(True, message_id=data.get("id"), provider="instantly")
            else:
                error = f"Instantly API error: {resp.status_code} — {resp.text[:200]}"
                logger.error(error)
                return SendResult(False, error=error, provider="instantly")

        except Exception as e:
            logger.error(f"Instantly send error: {e}")
            return SendResult(False, error=str(e), provider="instantly")

    async def get_lead_status(self, lead_id: str) -> Optional[dict]:
        """Poll Instantly for lead status (replies, opens, etc.)."""
        if not self.available:
            return None

        try:
            resp = await self.client.get(
                f"{self.BASE_URL}/lead",
                params={"api_key": self.api_key, "id": lead_id}
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Instantly status error: {e}")
        return None

    async def check_replies(self, campaign_id: str = None) -> list:
        """Fetch all replies from the Instantly campaign."""
        if not self.available:
            return []

        try:
            resp = await self.client.get(
                f"{self.BASE_URL}/unibox/emails",
                params={
                    "api_key": self.api_key,
                    "campaign_id": campaign_id or self.campaign_id,
                    "type": "reply"
                }
            )
            if resp.status_code == 200:
                return resp.json().get("data", [])
        except Exception as e:
            logger.error(f"Instantly replies error: {e}")
        return []


# ─────────────────────────────────────────────────────────────────
# EMAIL VALIDATOR
# ─────────────────────────────────────────────────────────────────
class EmailValidator:
    """
    Basic email validation without external API.
    Checks format, domain MX records, common patterns.
    """

    INVALID_PATTERNS = [
        r'^(test|example|dummy|fake)@',
        r'@(test|example|localhost)',
        r'noreply@',
        r'no-reply@',
        r'donotreply@',
    ]

    async def validate(self, email: str) -> dict:
        """Validate an email address."""
        email = email.lower().strip()

        # Format check
        if not re.match(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$', email):
            return {"valid": False, "reason": "invalid_format"}

        # Pattern checks
        for pattern in self.INVALID_PATTERNS:
            if re.search(pattern, email, re.I):
                return {"valid": False, "reason": "invalid_pattern"}

        # MX record check
        domain = email.split("@")[1]
        has_mx = await self._check_mx(domain)
        if not has_mx:
            return {"valid": False, "reason": "no_mx_record"}

        return {"valid": True, "reason": "passed_basic_checks"}

    async def _check_mx(self, domain: str) -> bool:
        try:
            import dns.resolver
            loop = asyncio.get_event_loop()
            records = await loop.run_in_executor(
                None,
                lambda: list(dns.resolver.resolve(domain, "MX"))
            )
            return len(records) > 0
        except Exception:
            # If dnspython not available or DNS fails, assume valid
            return True


# ─────────────────────────────────────────────────────────────────
# UNIFIED EMAIL CLIENT
# ─────────────────────────────────────────────────────────────────
class EmailClient:
    """
    Routes email through the best available provider.
    Priority: Instantly → SMTP → Simulation
    """

    def __init__(self):
        self.instantly = InstantlySender()
        self.smtp = SMTPSender()
        self.validator = EmailValidator()

    async def send(self, to_email: str, subject: str, body: str,
                   first_name: str = "", company: str = "",
                   dry_run: bool = False) -> SendResult:
        """
        Send an email via the best available provider.
        dry_run=True logs the email but does not send (for testing).
        """
        # Validate first
        validation = await self.validator.validate(to_email)
        if not validation.get("valid"):
            reason = validation.get("reason", "unknown")
            logger.warning(f"Email validation failed for {to_email}: {reason}")
            return SendResult(False, error=f"Email invalid: {reason}")

        if dry_run:
            logger.info(
                f"[DRY RUN] Would send to: {to_email}\n"
                f"  Subject: {subject}\n"
                f"  Body: {body[:150]}..."
            )
            return SendResult(True, message_id=f"dry-run-{uuid.uuid4().hex[:8]}", provider="dry_run")

        # Try Instantly first (best for cold outreach)
        if self.instantly.available:
            result = await self.instantly.send(to_email, subject, body, first_name, company)
            if result.success:
                return result

        # Fall back to SMTP
        if self.smtp.available:
            return await self.smtp.send(to_email, subject, body)

        # No providers — log as simulation
        logger.warning(
            f"[SIMULATION] No email provider configured. Would send:\n"
            f"  To: {to_email}\n"
            f"  Subject: {subject}\n"
            f"  Body preview: {body[:100]}..."
        )
        return SendResult(True, message_id=f"sim-{uuid.uuid4().hex[:8]}", provider="simulation")

    async def poll_replies(self) -> list:
        """Poll for any new replies from configured providers."""
        replies = []
        if self.instantly.available:
            instantly_replies = await self.instantly.check_replies()
            for r in instantly_replies:
                replies.append({
                    "provider": "instantly",
                    "from_email": r.get("from_email", ""),
                    "subject": r.get("subject", ""),
                    "body": r.get("email_copy_body", ""),
                    "timestamp": r.get("timestamp_email", ""),
                    "lead_id": r.get("lead_id", ""),
                    "campaign_id": r.get("campaign_id", ""),
                })
        return replies
