"""
Webhook Server — receives real-time signals from external services.

Handles incoming webhooks from:
- Instantly.ai: reply notifications, open tracking, bounce alerts
- Calendly: meeting booked / cancelled
- Generic: open pixel tracking

Runs as an async HTTP server alongside the agents (starlette + uvicorn).
"""
import json
import hmac
import hashlib
import asyncio
from datetime import datetime

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, JSONResponse
from starlette.routing import Route
import uvicorn

from config.settings import settings
from database.repository import Repository
from database.models import now_iso, new_id
from core.logger import get_logger

logger = get_logger("webhook_server")


class WebhookServer:

    def __init__(self, repo: Repository, host: str = "0.0.0.0",
                 port: int = 8765, instantly_secret: str = None):
        self.repo = repo
        self.host = host
        self.port = port
        self.webhook_secret = instantly_secret or settings.WEBHOOK_SECRET
        self.app = Starlette(routes=self._build_routes())

    def _build_routes(self):
        return [
            Route("/webhook/instantly", self.handle_instantly, methods=["POST"]),
            Route("/webhook/calendly", self.handle_calendly, methods=["POST"]),
            Route("/webhook/open/{message_id}", self.handle_open_tracking, methods=["GET"]),
            Route("/webhook/reply", self.handle_generic_reply, methods=["POST"]),
            Route("/health", self.health_check, methods=["GET"]),
        ]

    # ── INSTANTLY WEBHOOK ─────────────────────────────────────────
    async def handle_instantly(self, request: Request) -> Response:
        """Handle Instantly.ai webhook events."""
        try:
            body = await request.body()

            # Verify signature if secret is set
            if self.webhook_secret:
                sig = request.headers.get("X-Instantly-Signature", "")
                expected = hmac.new(
                    self.webhook_secret.encode(),
                    body,
                    hashlib.sha256
                ).hexdigest()
                if not hmac.compare_digest(sig, expected):
                    logger.warning("Instantly webhook signature mismatch")
                    return Response(status_code=401)

            payload = json.loads(body)
            event_type = payload.get("event_type", "")

            logger.info(f"Instantly webhook: {event_type}")

            if event_type == "email_reply":
                await self._handle_reply(payload)
            elif event_type == "email_open":
                await self._handle_open(payload)
            elif event_type == "email_bounce":
                await self._handle_bounce(payload)
            elif event_type == "email_click":
                await self._handle_click(payload)

            return Response("OK", status_code=200)

        except Exception as e:
            logger.error(f"Instantly webhook error: {e}", exc_info=True)
            return Response(status_code=500)

    # ── CALENDLY WEBHOOK ──────────────────────────────────────────
    async def handle_calendly(self, request: Request) -> Response:
        """Handle Calendly booking/cancellation webhooks."""
        try:
            body = await request.body()
            payload = json.loads(body)
            event = payload.get("event", "")

            from integrations.calendly_client import CalendlyClient
            calendly = CalendlyClient()
            booking = calendly.parse_booking_webhook(payload)

            if not booking:
                return Response("OK", status_code=200)

            invitee_email = booking["invitee_email"]
            logger.info(f"Calendly {event}: {booking['invitee_name']} <{invitee_email}>")

            lead = await self.repo.get_lead_by_email(invitee_email)
            if not lead:
                logger.warning(f"Calendly booking from unknown email: {invitee_email}")
                return Response("OK", status_code=200)

            if booking["canceled"]:
                await self._handle_meeting_cancelled(lead.id, booking)
            else:
                await self._handle_meeting_booked(lead.id, booking)

            return Response("OK", status_code=200)

        except Exception as e:
            logger.error(f"Calendly webhook error: {e}", exc_info=True)
            return Response(status_code=500)

    # ── OPEN TRACKING ─────────────────────────────────────────────
    async def handle_open_tracking(self, request: Request) -> Response:
        """Serve 1x1 pixel and record email open."""
        message_id = request.path_params.get("message_id", "")
        if message_id:
            await self._handle_open({"message_id": message_id})

        # Return 1x1 transparent GIF
        pixel = (
            b"\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00"
            b"\xff\xff\xff\x00\x00\x00\x21\xf9\x04\x00\x00\x00\x00\x00"
            b"\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b"
        )
        return Response(content=pixel, media_type="image/gif")

    # ── GENERIC REPLY ─────────────────────────────────────────────
    async def handle_generic_reply(self, request: Request) -> Response:
        """Handle a manually-posted reply (for testing or SMTP reply parsing)."""
        try:
            payload = await request.json()
            await self._handle_reply(payload)
            return Response("OK", status_code=200)
        except Exception as e:
            return Response(str(e), status_code=400)

    # ── HEALTH CHECK ──────────────────────────────────────────────
    async def health_check(self, request: Request) -> Response:
        return JSONResponse({
            "status": "ok",
            "timestamp": now_iso(),
            "service": "centflow-webhook-server"
        })

    # ── INTERNAL HANDLERS ─────────────────────────────────────────
    async def _handle_reply(self, payload: dict):
        """Process an inbound reply — find the lead and trigger follow-up agent."""
        from_email = payload.get("from_email") or payload.get("email", "")
        reply_content = payload.get("body") or payload.get("reply", "") or payload.get("text", "")
        message_id = payload.get("message_id") or payload.get("lead_id", "")

        if not from_email:
            logger.warning("Reply webhook missing from_email")
            return

        lead = await self.repo.get_lead_by_email(from_email)
        if not lead:
            logger.warning(f"Reply from unknown email: {from_email}")
            return

        import aiosqlite
        async with aiosqlite.connect(self.repo.db_path) as db:
            await db.execute("""
                UPDATE outreach_messages
                SET replied=1, replied_at=?, reply_content=?
                WHERE lead_id=? AND status='sent'
                ORDER BY touch_number DESC LIMIT 1
            """, (now_iso(), reply_content[:2000], lead.id))

            conv_id = new_id()
            await db.execute("""
                INSERT INTO conversations
                    (id, lead_id, channel, direction, content, subject, timestamp)
                VALUES (?,?,?,?,?,?,?)
            """, (conv_id, lead.id, "email", "inbound",
                  reply_content, payload.get("subject", "Re:"), now_iso()))
            await db.commit()

        from database.models import Task
        task = Task(
            task_type="classify_reply",
            agent_target="follow_up_agent",
            lead_id=lead.id,
            payload={"reply_content": reply_content, "from_email": from_email},
            priority=1
        )
        await self.repo.enqueue_task(task)
        logger.info(f"Reply queued for classification: {from_email} | lead:{lead.id}")

        from integrations.slack_client import SlackClient
        slack = SlackClient()
        await slack.send_message(
            f"Reply from {lead.display_name} <{from_email}>\n"
            f"Preview: {reply_content[:150]}"
        )

    async def _handle_open(self, payload: dict):
        """Record an email open event."""
        message_id = payload.get("message_id", "")
        from_email = payload.get("email", "")

        import aiosqlite
        async with aiosqlite.connect(self.repo.db_path) as db:
            if message_id:
                await db.execute(
                    "UPDATE outreach_messages SET opened=1, opened_at=? WHERE id=?",
                    (now_iso(), message_id)
                )
            elif from_email:
                lead = await self.repo.get_lead_by_email(from_email)
                if lead:
                    await db.execute("""
                        UPDATE outreach_messages SET opened=1, opened_at=?
                        WHERE lead_id=? AND status='sent' AND opened=0
                        ORDER BY touch_number DESC LIMIT 1
                    """, (now_iso(), lead.id))
            await db.commit()

        logger.debug(f"Email open recorded: message:{message_id} | email:{from_email}")

    async def _handle_click(self, payload: dict):
        """Record a link click event."""
        message_id = payload.get("message_id", "")

        import aiosqlite
        async with aiosqlite.connect(self.repo.db_path) as db:
            if message_id:
                await db.execute(
                    "UPDATE outreach_messages SET clicked=1, clicked_at=? WHERE id=?",
                    (now_iso(), message_id)
                )
            await db.commit()

        logger.debug(f"Email click recorded: {message_id}")

    async def _handle_bounce(self, payload: dict):
        """Handle email bounce — add to DNC if hard bounce."""
        email = payload.get("email", "")
        bounce_type = payload.get("bounce_type", "soft").lower()

        if not email:
            return

        lead = await self.repo.get_lead_by_email(email)
        if lead:
            from core.guardrails import GuardrailsEngine
            guards = GuardrailsEngine(self.repo.db_path)
            await guards.record_bounce(
                lead_id=lead.id,
                email=email,
                bounce_type=bounce_type
            )
            logger.warning(f"Bounce: {email} ({bounce_type}) | lead:{lead.id}")

    async def _handle_meeting_booked(self, lead_id: str, booking: dict):
        """Process a Calendly booking confirmation."""
        from database.models import Meeting, PipelineStage

        meeting = Meeting(
            lead_id=lead_id,
            scheduled_at=booking["start_time"],
            meeting_type="discovery",
            status="scheduled",
            meeting_link=booking.get("meeting_link", settings.CALENDLY_LINK),
            calendar_event_id=booking.get("event_uuid", "")
        )
        await self.repo.save_meeting(meeting)
        await self.repo.update_lead(lead_id, {
            "stage": PipelineStage.MEETING_BOOKED,
            "stage_entered_at": now_iso()
        })

        from database.models import Task
        task = Task(
            task_type="prepare_brief",
            agent_target="appointment_setter_agent",
            lead_id=lead_id,
            payload={"meeting_id": meeting.id, "booking": booking}
        )
        await self.repo.enqueue_task(task)

        from integrations.slack_client import SlackClient
        lead = await self.repo.get_lead(lead_id)
        if lead:
            slack = SlackClient()
            await slack.notify_meeting_booked(
                lead_name=lead.display_name,
                company=str(lead.company_id or ""),
                meeting_time=booking["start_time"],
                meeting_link=booking.get("meeting_link", "")
            )
        logger.info(f"Meeting booked: {booking['invitee_name']} at {booking['start_time']}")

    async def _handle_meeting_cancelled(self, lead_id: str, booking: dict):
        """Handle a meeting cancellation."""
        import aiosqlite
        async with aiosqlite.connect(self.repo.db_path) as db:
            await db.execute("""
                UPDATE meetings SET status='cancelled', updated_at=?
                WHERE lead_id=? AND status='scheduled'
            """, (now_iso(), lead_id))
            await db.commit()

        from database.models import Task
        task = Task(
            task_type="handle_noshow",
            agent_target="appointment_setter_agent",
            lead_id=lead_id,
            payload={"noshow_count": 1, "reason": "cancelled"}
        )
        await self.repo.enqueue_task(task)
        logger.info(f"Meeting cancelled for lead {lead_id}")

    # ── SERVER LIFECYCLE ──────────────────────────────────────────
    async def run(self):
        """Run the webhook server as an asyncio coroutine (used with create_task)."""
        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        logger.info(f"Webhook server started on http://{self.host}:{self.port}")
        await server.serve()
