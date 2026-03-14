"""
Appointment Setter Agent
-------------------------
Mission: Convert positive replies into booked discovery calls.

Trigger: Follow-up agent detects positive intent.
Output: Booking message sent with Calendly link, meeting brief prepared, lead → meeting_booked.
"""
import aiosqlite
from database.models import Task, Meeting, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import APPOINTMENT_SYSTEM, appointment_message_prompt
from config.settings import settings


class AppointmentSetterAgent(AgentBase):
    name = "appointment_setter_agent"
    description = "Converts positive replies into booked meetings with briefs"

    async def handle_task(self, task: Task):
        if task.task_type == "set_appointment":
            await self._set_appointment(task.lead_id, task.payload or {})
        elif task.task_type == "send_booking_reminder":
            await self._send_reminder(task.lead_id, task.payload or {})
        elif task.task_type == "handle_noshow":
            await self._handle_noshow(task.lead_id, task.payload or {})
        elif task.task_type == "sync_meetings":
            await self._sync_meetings()
        elif task.task_type == "prepare_brief":
            await self._set_appointment(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _sync_meetings(self):
        """Sync meeting statuses from Calendly and check for no-shows."""
        from integrations.calendly_client import CalendlyClient
        calendly = CalendlyClient()
        if not calendly.available:
            self.logger.debug("Calendly not configured — skipping sync")
            return
        try:
            events = await calendly.get_scheduled_events()
            self.logger.info(f"Calendly sync: {len(events)} upcoming events")
        except Exception as e:
            self.logger.warning(f"Meeting sync failed: {e}")

    async def _set_appointment(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        locked = await self.repo.lock_lead(lead_id, self.name, duration_minutes=20)
        if not locked:
            return

        try:
            company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
            reply_content = payload.get("reply_content", "")

            lead_context = {
                "name": lead.display_name,
                "first_name": lead.first_name or lead.display_name.split()[0],
                "title": lead.title,
                "email": lead.email,
                "company": company_data.get("name", ""),
                "industry": company_data.get("industry", ""),
                "pain_point_tags": lead.pain_point_tags or [],
                "buying_signal_tags": lead.buying_signal_tags or [],
                "recommended_services": lead.recommended_services or [],
                "icp_score": lead.icp_score,
                "scoring_rationale": lead.scoring_rationale or "",
            }

            result = await self.call_claude_json(
                APPOINTMENT_SYSTEM,
                appointment_message_prompt(lead_context, company_data, settings.CALENDLY_LINK, reply_content),
                max_tokens=1500
            )

            reply_message = result.get("reply_message", "")
            meeting_brief = result.get("meeting_brief", {})

            # Create meeting record
            meeting = Meeting(
                lead_id=lead_id,
                meeting_type="discovery",
                status="pending_booking",
                meeting_link=settings.CALENDLY_LINK,
                brief_generated=True,
                brief_content=str(meeting_brief)
            )
            await self.repo.save_meeting(meeting)

            # Store brief as note
            brief_text = (
                f"MEETING BRIEF\n"
                f"Company: {meeting_brief.get('company_summary', '')}\n"
                f"Contact: {meeting_brief.get('contact_summary', '')}\n"
                f"Pain Points: {', '.join(meeting_brief.get('pain_points', []))}\n"
                f"Services to pitch: {', '.join(meeting_brief.get('recommended_services', []))}\n"
                f"Buying signals: {', '.join(meeting_brief.get('buying_signals', []))}\n\n"
                f"DISCOVERY QUESTIONS:\n" +
                "\n".join(f"- {q}" for q in meeting_brief.get("suggested_questions", [])) +
                f"\n\nTHINGS TO LISTEN FOR:\n" +
                "\n".join(f"- {t}" for t in meeting_brief.get("things_to_listen_for", []))
            )
            await self.add_note(lead_id, brief_text, note_type="meeting")

            # Save appointment message
            from database.models import OutreachMessage
            msg = OutreachMessage(
                lead_id=lead_id,
                touch_number=lead.sequence_touch_count + 1,
                channel="email",
                subject="Re: [continuing conversation]",
                body=reply_message,
                status="approved" if not settings.HUMAN_APPROVAL_REQUIRED else "draft",
                agent_generated=self.name
            )
            await self.repo.save_outreach_message(msg)

            # Send or queue
            if not settings.HUMAN_APPROVAL_REQUIRED:
                await self.enqueue(
                    agent_target="outreach_execution_agent",
                    task_type="send_outreach",
                    lead_id=lead_id,
                    payload={"message_id": msg.id},
                    priority=1
                )
            else:
                await self.repo.update_lead(lead_id, {
                    "human_review_required": True,
                    "human_review_reason": "Appointment booking reply ready — review before sending",
                })

            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.MEETING_BOOKED,
                "stage_entered_at": now_iso(),
                "next_action_type": "confirm_meeting"
            })

            # Trigger enhanced meeting brief generation
            await self.enqueue(
                agent_target="proposal_support_agent",
                task_type="prepare_meeting_brief",
                lead_id=lead_id,
                payload={"meeting_id": meeting.id},
                priority=2,
            )

            # Update segment learning
            await self.enqueue(
                agent_target="sales_learning_agent",
                task_type="record_outcome",
                lead_id=lead_id,
                payload={"event_type": "meeting_booked"},
                priority=9,
            )

            await self.log_event("appointment.initiated", lead_id, {
                "meeting_id": meeting.id,
                "calendly_link": settings.CALENDLY_LINK
            })

            self.logger.info(f"[green]Appointment set[/green] for {lead.display_name} | Meeting ID: {meeting.id}")

        except Exception as e:
            self.logger.error(f"Appointment setting failed for {lead_id}: {e}", exc_info=True)
        finally:
            await self.repo.unlock_lead(lead_id)

    async def _send_reminder(self, lead_id: str, payload: dict):
        """Send 24h reminder before meeting."""
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        from database.models import OutreachMessage
        meeting_time = payload.get("meeting_time", "your upcoming call")
        msg = OutreachMessage(
            lead_id=lead_id,
            touch_number=0,
            channel="email",
            subject="Quick reminder — our call tomorrow",
            body=f"Hi {lead.first_name or 'there'},\n\nJust a quick reminder about our discovery call tomorrow. "
                 f"Looking forward to learning more about {payload.get('company', 'your business')}.\n\n"
                 f"Here's the link: {settings.CALENDLY_LINK}\n\nSpeak soon,\nCentflow",
            status="approved",
            agent_generated=self.name
        )
        await self.repo.save_outreach_message(msg)
        await self.enqueue(
            agent_target="outreach_execution_agent",
            task_type="send_outreach",
            lead_id=lead_id,
            payload={"message_id": msg.id},
            priority=2
        )

    async def _handle_noshow(self, lead_id: str, payload: dict):
        """Handle no-show — trigger recovery sequence."""
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        noshow_count = payload.get("noshow_count", 1)
        if noshow_count >= 2:
            # Second no-show — flag for human
            await self.repo.update_lead(lead_id, {
                "human_review_required": True,
                "human_review_reason": f"No-show #{noshow_count} — decide whether to continue pursuing"
            })
            await self.add_note(lead_id, f"No-show #{noshow_count} — flagged for human decision", note_type="meeting")
            return

        # First no-show — send recovery
        from database.models import OutreachMessage
        msg = OutreachMessage(
            lead_id=lead_id,
            touch_number=lead.sequence_touch_count + 1,
            channel="email",
            subject="Missed you — happy to reschedule",
            body=f"Hi {lead.first_name or 'there'},\n\nLooked like we missed each other — no worries at all. "
                 f"Happy to find another time if you're still keen.\n\n"
                 f"You can grab a slot here: {settings.CALENDLY_LINK}\n\nBest,\nCentflow",
            status="approved",
            agent_generated=self.name
        )
        await self.repo.save_outreach_message(msg)
        await self.enqueue(
            agent_target="outreach_execution_agent",
            task_type="send_outreach",
            lead_id=lead_id,
            payload={"message_id": msg.id},
            priority=2
        )

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else {}
