"""
Outreach Execution Agent (REAL)
--------------------------------
Sends approved outreach messages via:
  - Instantly.ai (if configured — best for cold email at scale)
  - SMTP (Gmail/Zoho/custom — direct send)
  - Simulation (if neither configured — logs to console)

Enforces ALL guardrails immediately before send.
Tracks delivery and schedules follow-ups.
"""
import aiosqlite
from datetime import datetime, timedelta
from database.models import Task, PipelineStage, now_iso, new_id
from core.agent_base import AgentBase
from core.guardrails import GuardrailsEngine
from integrations.email_sender import EmailClient
from config.settings import settings


class OutreachExecutionAgent(AgentBase):
    name = "outreach_execution_agent"
    description = "Sends approved outreach via Instantly/SMTP with full guardrails"

    # Days to wait between each follow-up touch
    FOLLOWUP_SCHEDULE = {1: 3, 2: 7, 3: 5, 4: 6, 5: None}

    def __init__(self, repo):
        super().__init__(repo)
        self.email_client = EmailClient()
        self.guards = GuardrailsEngine(repo.db_path)

    async def handle_task(self, task: Task):
        if task.task_type == "send_outreach":
            await self._send_outreach(task.lead_id, task.payload or {})
        elif task.task_type == "mark_replied":
            await self._handle_reply(task.lead_id, task.payload or {})
        elif task.task_type == "poll_replies":
            await self._poll_replies()
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _send_outreach(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead {lead_id} not found")
            return

        message_id = payload.get("message_id")
        if not message_id:
            self.logger.error(f"No message_id in payload for lead {lead_id}")
            return

        # Get message
        history = await self.repo.get_outreach_history(lead_id)
        message = next((m for m in history if m.id == message_id), None)
        if not message:
            self.logger.error(f"Message {message_id} not found")
            return

        # ── GUARDRAIL: Final safety check before EVERY send ──────────
        guard = await self.guards.check_outreach(lead_id, channel=message.channel)
        if not guard.allowed:
            self.logger.warning(f"SEND BLOCKED for {lead_id}: {guard}")
            if guard.code == "daily_limit":
                # Reschedule for tomorrow
                tomorrow = (datetime.utcnow() + timedelta(days=1)).replace(
                    hour=8, minute=0, second=0
                ).isoformat()
                await self.enqueue(
                    agent_target="outreach_execution_agent",
                    task_type="send_outreach",
                    lead_id=lead_id,
                    payload=payload,
                    scheduled_for=tomorrow,
                    priority=5
                )
                self.logger.info(f"Rescheduled for tomorrow: {lead.display_name}")
            elif guard.code in ["dnc_lead", "dnc_email", "dnc_domain"]:
                await self.repo.update_lead(lead_id, {"do_not_contact": True})
            return

        # ── EMAIL VALIDATION ─────────────────────────────────────────
        if not lead.email:
            self.logger.warning(f"No email for {lead.display_name} — cannot send")
            await self.add_note(lead_id, "Cannot send — no email address", note_type="general")
            return

        # ── SEND ─────────────────────────────────────────────────────
        company_name = await self._get_company_name(lead.company_id)
        result = await self.email_client.send(
            to_email=lead.email,
            subject=message.subject or "",
            body=message.body,
            first_name=lead.first_name or "",
            company=company_name,
            dry_run=False
        )

        # ── POST-SEND ────────────────────────────────────────────────
        sent_at = now_iso()

        if result.success:
            # Update message record
            async with aiosqlite.connect(self.repo.db_path) as db:
                await db.execute("""
                    UPDATE outreach_messages
                    SET status='sent', sent_at=?
                    WHERE id=?
                """, (sent_at, message_id))
                await db.commit()

            # Update lead
            touch_number = message.touch_number
            days_until_next = self.FOLLOWUP_SCHEDULE.get(touch_number)
            next_contact = None
            if days_until_next:
                next_contact = (datetime.utcnow() + timedelta(days=days_until_next)).isoformat()

            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.CONTACTED,
                "stage_entered_at": sent_at,
                "last_contact_date": sent_at,
                "sequence_touch_count": touch_number,
                "next_contact_date": next_contact,
                "next_action_type": (f"follow_up_{touch_number + 1}"
                                    if days_until_next else "sequence_complete"),
                "human_review_required": False,
                "human_approved": None,
            })

            # Log conversation
            await self._log_conversation(lead_id, message)

            # Schedule follow-up
            if days_until_next and touch_number < settings.MAX_SEQUENCE_TOUCHES:
                await self.enqueue(
                    agent_target="follow_up_agent",
                    task_type="check_followup",
                    lead_id=lead_id,
                    payload={"next_touch_number": touch_number + 1},
                    scheduled_for=next_contact,
                    priority=5
                )

            await self.log_event("outreach.sent", lead_id, {
                "touch_number": touch_number,
                "channel": message.channel,
                "subject": message.subject,
                "provider": result.provider,
                "message_id": result.message_id
            })

            # Record for learning loop
            company_id = lead.company_id
            industry = ""
            if company_id:
                async with aiosqlite.connect(self.repo.db_path) as db2:
                    async with db2.execute(
                        "SELECT industry FROM companies WHERE id=?", (company_id,)
                    ) as cur2:
                        row2 = await cur2.fetchone()
                        industry = row2[0] if row2 else ""
            service_angle = (lead.recommended_services or ["unknown"])[0] \
                if lead.recommended_services else "unknown"
            await self.repo.save_message_outcome(
                message_id=message_id,
                lead_id=lead_id,
                service_angle=service_angle,
                industry=industry,
                touch_number=touch_number,
                subject_len=len(message.subject or ""),
                body_len=len(message.body or ""),
            )
            await self.enqueue(
                agent_target="sales_learning_agent",
                task_type="record_outcome",
                lead_id=lead_id,
                payload={"event_type": "email_sent", "message_id": message_id,
                         "sent_at": sent_at},
                priority=9,
            )

            self.logger.info(
                f"[green]✓ SENT[/green] touch #{touch_number} → {lead.email} "
                f"| Subject: {message.subject[:50]} "
                f"| Provider: {result.provider}"
            )

        else:
            # Handle failure
            self.logger.error(f"Send failed: {lead.email} — {result.error}")

            if result.bounced:
                await self.guards.record_bounce(lead_id, lead.email, "hard")
                await self.add_note(lead_id,
                    f"Hard bounce on {message.channel} send. Email marked invalid.",
                    note_type="general")
            else:
                async with aiosqlite.connect(self.repo.db_path) as db:
                    await db.execute(
                        "UPDATE outreach_messages SET status='failed' WHERE id=?",
                        (message_id,)
                    )
                    await db.commit()
                await self.add_note(lead_id,
                    f"Send failed (touch #{message.touch_number}): {result.error}",
                    note_type="general")

    async def _poll_replies(self):
        """
        Poll email provider for new replies and enqueue them for classification.
        Called periodically by the orchestrator.
        """
        replies = await self.email_client.poll_replies()
        self.logger.info(f"Reply poll: {len(replies)} new replies found")

        for reply in replies:
            from_email = reply.get("from_email", "")
            if not from_email:
                continue

            lead = await self.repo.get_lead_by_email(from_email)
            if not lead:
                self.logger.debug(f"Reply from unknown: {from_email}")
                continue

            # Enqueue for classification
            from database.models import Task as T
            task = T(
                task_type="classify_reply",
                agent_target="follow_up_agent",
                lead_id=lead.id,
                payload={
                    "reply_content": reply.get("body", ""),
                    "from_email": from_email,
                    "subject": reply.get("subject", ""),
                },
                priority=1
            )
            await self.repo.enqueue_task(task)

    async def _handle_reply(self, lead_id: str, payload: dict):
        """Direct reply handler (for webhook-triggered replies)."""
        reply_content = payload.get("reply_content", "")
        await self.repo.update_lead(lead_id, {
            "stage": PipelineStage.RESPONDED,
            "stage_entered_at": now_iso()
        })
        await self.enqueue(
            agent_target="follow_up_agent",
            task_type="classify_reply",
            lead_id=lead_id,
            payload={"reply_content": reply_content},
            priority=1
        )

    async def _get_company_name(self, company_id: str) -> str:
        if not company_id:
            return ""
        async with aiosqlite.connect(self.repo.db_path) as db:
            async with db.execute("SELECT name FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return row[0] if row else ""

    async def _log_conversation(self, lead_id: str, message):
        async with aiosqlite.connect(self.repo.db_path) as db:
            conv_id = new_id()
            await db.execute("""
                INSERT INTO conversations
                    (id, lead_id, channel, direction, content, subject, timestamp)
                VALUES (?,?,?,?,?,?,?)
            """, (conv_id, lead_id, message.channel, "outbound",
                  message.body, message.subject, now_iso()))
            await db.commit()
