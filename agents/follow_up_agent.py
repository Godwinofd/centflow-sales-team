"""
Follow-Up Agent
---------------
Mission: Execute multi-touch follow-up sequences and classify inbound replies.

Trigger: Scheduled timer fires OR reply webhook received.
Output: Follow-up message generated and sent, OR reply classified and routed.
"""
from datetime import datetime, timedelta
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import FOLLOW_UP_SYSTEM, classify_reply_prompt, OUTREACH_SYSTEM, outreach_prompt
from config.settings import settings
import aiosqlite


class FollowUpAgent(AgentBase):
    name = "follow_up_agent"
    description = "Manages follow-up sequences and classifies inbound replies"

    def __init__(self, repo):
        super().__init__(repo)
        # Seed objection library in background on first run
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._seed_objections())
        except Exception:
            pass

    async def _seed_objections(self):
        try:
            await self.repo.seed_objection_library()
        except Exception:
            pass

    async def handle_task(self, task: Task):
        if task.task_type == "check_followup":
            await self._check_and_send_followup(task.lead_id, task.payload or {})
        elif task.task_type == "classify_reply":
            await self._classify_reply(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _check_and_send_followup(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        # Guard: if they already replied, stop sequence
        if lead.stage in [PipelineStage.RESPONDED, PipelineStage.MEETING_BOOKED,
                           PipelineStage.CLOSED_WON, PipelineStage.CLOSED_LOST,
                           PipelineStage.DISQUALIFIED]:
            self.logger.info(f"Lead {lead_id} already at {lead.stage} — skipping follow-up")
            return

        if lead.do_not_contact:
            return

        touch_number = payload.get("next_touch_number", lead.sequence_touch_count + 1)

        # Check max touches
        if touch_number > settings.MAX_SEQUENCE_TOUCHES:
            self.logger.info(f"Lead {lead_id} reached max touches ({settings.MAX_SEQUENCE_TOUCHES}) — moving to cold")
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.CLOSED_LOST,
                "stage_entered_at": now_iso(),
                "next_action_type": "re_engage_90_days"
            })
            await self.add_note(lead_id, "Sequence complete — no response. Marked for re-engagement in 90 days.")
            return

        locked = await self.repo.lock_lead(lead_id, self.name, duration_minutes=20)
        if not locked:
            return

        try:
            company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
            previous_messages = await self.repo.get_outreach_history(lead_id)

            # Pull offer match + audit hooks for richer follow-ups
            offer_match = await self.repo.get_offer_match(lead_id)
            audit = await self.repo.get_latest_audit_for_lead(lead_id)
            audit_context = {}
            if audit:
                hooks = audit.follow_up_angles or audit.outreach_hooks or []
                audit_context = {
                    "follow_up_angles": hooks,
                    "service_angles": audit.service_angles,
                    "opportunity_score": audit.opportunity_score,
                    "top_issue": (audit.priority_issues or [{}])[0].get("issue", "")
                    if audit.priority_issues else "",
                }
            offer_context = {}
            if offer_match:
                offer_context = {
                    "pitch_angle": offer_match.get("pitch_angle", ""),
                    "roi_narrative": offer_match.get("roi_narrative", ""),
                    "urgency_trigger": offer_match.get("urgency_trigger", ""),
                }

            # Pull unused value assets for this follow-up touch
            followup_assets = await self.repo.get_top_value_assets(
                lead_id, limit=2, unused_only=True, context="followup"
            )
            followup_asset_context = [
                {
                    "type": a.asset_type,
                    "headline": a.headline,
                    "observation": a.observation,
                    "improvement": a.improvement,
                    "service_angle": a.service_angle,
                    "impact": a.impact_estimate,
                }
                for a in followup_assets
            ]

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
                "scoring_rationale": lead.scoring_rationale or "",
                "website_audit": audit_context,
                "offer_match": offer_context,
                # V2.3 Value assets — fresh insights for follow-up touches
                "value_assets": followup_asset_context,
            }

            prev_msgs_context = [
                {"touch_number": m.touch_number, "subject": m.subject, "body": m.body[:300]}
                for m in previous_messages
            ]

            result = await self.call_claude_json(
                OUTREACH_SYSTEM,
                outreach_prompt(lead_context, company_data, touch_number, prev_msgs_context),
                max_tokens=800
            )

            from database.models import OutreachMessage
            status = "draft" if settings.HUMAN_APPROVAL_REQUIRED else "approved"
            msg = OutreachMessage(
                lead_id=lead_id,
                touch_number=touch_number,
                channel=result.get("channel", "email"),
                subject=result.get("subject", ""),
                body=result.get("body", ""),
                status=status,
                agent_generated=self.name
            )
            await self.repo.save_outreach_message(msg)

            # Mark value assets as used in follow-up so they aren't reused
            for asset in followup_assets:
                await self.repo.mark_asset_used(asset.id, context="followup")

            if not settings.HUMAN_APPROVAL_REQUIRED:
                await self.enqueue(
                    agent_target="outreach_execution_agent",
                    task_type="send_outreach",
                    lead_id=lead_id,
                    payload={"message_id": msg.id},
                    priority=4
                )

            await self.log_event("followup.generated", lead_id, {
                "touch_number": touch_number,
                "message_id": msg.id
            })
            self.logger.info(f"Follow-up #{touch_number} generated for {lead.display_name}")

        except Exception as e:
            self.logger.error(f"Follow-up generation failed for {lead_id}: {e}", exc_info=True)
        finally:
            await self.repo.unlock_lead(lead_id)

    async def _classify_reply(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        reply_content = payload.get("reply_content", "")
        self.logger.info(f"Classifying reply from {lead.display_name}: {reply_content[:100]}...")

        previous_messages = await self.repo.get_outreach_history(lead_id)
        conv_history = [
            {"touch": m.touch_number, "subject": m.subject, "body": m.body[:200]}
            for m in previous_messages
        ]

        lead_context = {
            "name": lead.display_name,
            "company": lead.company_id,
            "stage": lead.stage,
            "icp_tier": lead.icp_tier
        }

        result = await self.call_claude_json(
            FOLLOW_UP_SYSTEM,
            classify_reply_prompt(reply_content, lead_context, conv_history),
            max_tokens=800
        )

        intent = result.get("intent", "unclear")
        confidence = result.get("confidence", 0)
        requires_human = result.get("requires_human", True)
        next_action = result.get("next_action", "escalate")
        suggested_response = result.get("suggested_response", "")

        await self.add_note(
            lead_id,
            f"Reply received. Intent: {intent} (confidence: {confidence}%). "
            f"Summary: {result.get('summary', '')}. Next action: {next_action}",
            note_type="general"
        )

        await self.log_event("reply.classified", lead_id, {
            "intent": intent,
            "confidence": confidence,
            "next_action": next_action
        })

        # Record outcome for learning loop
        await self.enqueue(
            agent_target="sales_learning_agent",
            task_type="record_outcome",
            lead_id=lead_id,
            payload={"event_type": "replied", "intent": intent},
            priority=9,
        )

        # Route based on intent
        if intent == "not_interested":
            await self.repo.update_lead(lead_id, {
                "do_not_contact": True,
                "stage": PipelineStage.CLOSED_LOST,
                "stage_entered_at": now_iso()
            })
            await self.add_note(lead_id, "Marked DNC — prospect indicated not interested", note_type="general")
            self.logger.info(f"Lead {lead_id} → DNC (not interested)")

        elif intent == "out_of_office":
            resume_date = result.get("resume_date")
            if resume_date:
                await self.repo.update_lead(lead_id, {"next_contact_date": resume_date})
                await self.enqueue(
                    agent_target="follow_up_agent",
                    task_type="check_followup",
                    lead_id=lead_id,
                    payload={"next_touch_number": lead.sequence_touch_count + 1},
                    scheduled_for=resume_date
                )
            self.logger.info(f"Lead {lead_id} → OOO, resuming at {resume_date}")

        elif intent == "positive" and not requires_human and confidence >= 70:
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.RESPONDED,
                "stage_entered_at": now_iso()
            })
            await self.enqueue(
                agent_target="appointment_setter_agent",
                task_type="set_appointment",
                lead_id=lead_id,
                payload={"reply_content": reply_content, "suggested_response": suggested_response},
                priority=1
            )

        elif requires_human or confidence < 70 or intent in ["question", "objection"]:
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.RESPONDED,
                "human_review_required": True,
                "human_review_reason": f"Reply needs human attention: {intent} (confidence:{confidence}%)",
            })
            self.logger.info(f"Lead {lead_id} escalated to human — intent:{intent}")

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else {}
