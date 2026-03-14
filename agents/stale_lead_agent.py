"""
Stale Lead Agent
-----------------
Mission: Detect leads stuck past SLA at any pipeline stage and take corrective
         action — either progressing them, reactivating them, or archiving them.

Also handles cold-lead reactivation: closed-lost leads that have gone dormant
for 90+ days and are eligible for a fresh re-engagement sequence.

Trigger rules:
  - Runs on schedule every 6 hours
  - task_type = "scan_stale_leads"      → scans all stages for stuck leads
  - task_type = "reactivate_cold_leads" → finds closed-lost eligible for revival

SLA thresholds (from settings.STALE_LEAD_DAYS):
  lead_found: 2d → re-trigger enrichment
  lead_enriched: 2d → re-trigger scoring
  qualified: 3d → trigger offer matching + push to outreach
  contacted: 5d → trigger next follow-up touch
  responded: 2d → URGENT escalate to human
  meeting_booked: 7d → send reminder / check Calendly
  proposal_sent: 14d → trigger proposal follow-up

Output:
  - Tasks enqueued for downstream agents
  - reactivation_log entries
  - Notes on affected leads
  - pipeline_health snapshot updated
"""
import aiosqlite
from datetime import datetime, timedelta

from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from config.settings import settings
from prompts.prompts import REACTIVATION_SYSTEM, reactivation_prompt


class StaleLeadAgent(AgentBase):
    name = "stale_lead_agent"
    description = "Detects stuck leads, triggers corrections, and reactivates dormant prospects"

    async def handle_task(self, task: Task):
        if task.task_type == "scan_stale_leads":
            await self._scan_stale_leads()
        elif task.task_type == "reactivate_cold_leads":
            await self._reactivate_cold_leads()
        elif task.task_type == "reactivate_lead":
            await self._reactivate_single_lead(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _scan_stale_leads(self):
        """Scan all active pipeline stages and action any stale leads."""
        self.logger.info("Scanning pipeline for stale leads...")

        thresholds = settings.STALE_LEAD_DAYS
        total_actioned = 0

        for stage, days in thresholds.items():
            stale = await self.repo.get_stale_leads(stage, days)
            if not stale:
                continue

            self.logger.info(f"Stage '{stage}': {len(stale)} stale leads (>{days}d)")

            for lead in stale:
                actioned = await self._action_stale_lead(lead, stage, days)
                if actioned:
                    total_actioned += 1

        self.logger.info(f"Stale scan complete — {total_actioned} leads actioned")
        await self.log_event("stale_scan.complete", payload={"actioned": total_actioned})

    async def _action_stale_lead(self, lead, stage: str, days_threshold: int) -> bool:
        """Take the appropriate action for a stale lead at a given stage."""
        lead_id = lead.id

        if stage == "lead_found":
            await self.enqueue(
                agent_target="lead_enrichment_agent",
                task_type="enrich_lead",
                lead_id=lead_id,
                payload={"retry": True},
                priority=6,
            )
            self.logger.debug(f"Re-triggered enrichment for stale lead: {lead.display_name}")

        elif stage == "lead_enriched":
            await self.enqueue(
                agent_target="icp_qualification_agent",
                task_type="score_lead",
                lead_id=lead_id,
                payload={"retry": True},
                priority=5,
            )

        elif stage == "qualified":
            # Trigger offer matching if not done, then push to outreach
            if not lead.offer_match_id:
                await self.enqueue(
                    agent_target="offer_matching_agent",
                    task_type="match_offer",
                    lead_id=lead_id,
                    priority=4,
                )
            if not lead.email:
                self.logger.info(f"Stale qualified lead {lead.display_name} has no email — skipping outreach")
            else:
                history = await self.repo.get_outreach_history(lead_id)
                if not history:
                    await self.enqueue(
                        agent_target="outreach_personalization_agent",
                        task_type="generate_outreach",
                        lead_id=lead_id,
                        payload={"touch_number": 1},
                        priority=3,
                    )

        elif stage == "contacted":
            # Trigger next follow-up
            next_touch = (lead.sequence_touch_count or 0) + 1
            if next_touch <= settings.MAX_SEQUENCE_TOUCHES:
                await self.enqueue(
                    agent_target="follow_up_agent",
                    task_type="check_followup",
                    lead_id=lead_id,
                    payload={"next_touch_number": next_touch},
                    priority=4,
                )
            else:
                # Sequence exhausted — mark as closed lost for potential reactivation later
                await self.repo.update_lead(lead_id, {
                    "stage": PipelineStage.CLOSED_LOST,
                    "stage_entered_at": now_iso(),
                    "next_action_type": "reactivate_90_days",
                })
                await self.add_note(
                    lead_id,
                    f"Sequence complete — no response after {settings.MAX_SEQUENCE_TOUCHES} touches. "
                    f"Marked for reactivation in {settings.REACTIVATION_COOLDOWN_DAYS} days.",
                    note_type="general"
                )

        elif stage == "responded":
            # URGENT — someone replied and nobody handled it
            await self.repo.update_lead(lead_id, {
                "human_review_required": True,
                "human_review_reason": "URGENT: Reply received but not actioned — stale at responded stage",
            })
            await self.log_event("lead.stale_detected", lead_id, {
                "stage": stage,
                "days_stale": days_threshold,
                "urgency": "high"
            })

        elif stage == "meeting_booked":
            # Check if meeting needs reminder or reschedule
            meetings = await self.repo.get_meetings_for_lead(lead_id)
            if meetings:
                await self.enqueue(
                    agent_target="appointment_setter_agent",
                    task_type="send_booking_reminder",
                    lead_id=lead_id,
                    payload={"meeting_id": meetings[0].id},
                    priority=3,
                )

        elif stage == "proposal_sent":
            # Trigger proposal follow-up
            await self.enqueue(
                agent_target="proposal_support_agent",
                task_type="send_proposal_followup",
                lead_id=lead_id,
                priority=3,
            )

        await self.add_note(
            lead_id,
            f"Stale lead detected at stage '{stage}' ({days_threshold}+ days). "
            f"Automated correction triggered.",
            note_type="general"
        )
        return True

    async def _reactivate_cold_leads(self):
        """Find closed-lost leads eligible for reactivation and build re-engagement sequences."""
        cold_leads = await self.repo.get_leads_for_reactivation(
            days_dormant=settings.REACTIVATION_COOLDOWN_DAYS
        )

        self.logger.info(f"Cold lead reactivation: {len(cold_leads)} candidates found")

        for lead in cold_leads:
            await self._reactivate_single_lead(lead.id, {"context_type": "CLOSED_LOST_REACTIVATION"})

    async def _reactivate_single_lead(self, lead_id: str, payload: dict):
        """Generate a reactivation sequence for a single cold lead."""
        lead = await self.repo.get_lead(lead_id)
        if not lead or lead.do_not_contact:
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        audit = await self.repo.get_latest_audit_for_lead(lead_id)
        previous_history = await self.repo.get_outreach_history(lead_id)

        # Calculate days dormant
        stage_date = lead.stage_entered_at or lead.updated_at or lead.created_at
        try:
            dormant_since = datetime.fromisoformat(stage_date)
            days_dormant = (datetime.utcnow() - dormant_since).days
        except Exception:
            days_dormant = 90

        context_type = payload.get("context_type", "COLD_OUTREACH")
        audit_data = {}
        if audit:
            audit_data = {
                "outreach_hooks": audit.outreach_hooks,
                "service_angles": audit.service_angles,
                "opportunity_score": audit.opportunity_score,
            }

        prev_history = [
            {"touch": m.touch_number, "subject": m.subject, "body": m.body[:150]}
            for m in previous_history[-3:]  # Last 3 messages only
        ]

        lead_context = {
            "name": lead.display_name,
            "title": lead.title,
            "company": company_data.get("name", ""),
            "industry": company_data.get("industry", ""),
            "pain_point_tags": lead.pain_point_tags or [],
        }

        try:
            result = await self.call_claude_json(
                REACTIVATION_SYSTEM,
                reactivation_prompt(lead_context, company_data, audit_data,
                                    context_type, days_dormant, prev_history),
                max_tokens=600
            )
        except Exception as e:
            self.logger.error(f"Reactivation generation failed for {lead_id}: {e}")
            return

        confidence = result.get("confidence", 0)
        if confidence < 40:
            self.logger.info(
                f"Skipping reactivation for {lead.display_name} — low confidence ({confidence}%)"
            )
            return

        # Reset lead state for reactivation
        prev_stage = lead.stage
        await self.repo.update_lead(lead_id, {
            "stage": PipelineStage.QUALIFIED,
            "stage_entered_at": now_iso(),
            "last_reactivation_at": now_iso(),
            "reactivation_count": (getattr(lead, "reactivation_count", 0) or 0) + 1,
            "next_action_type": "reactivation_outreach",
        })

        await self.repo.log_reactivation(
            lead_id=lead_id,
            reason=result.get("reactivation_angle", context_type),
            prev_stage=prev_stage,
            new_stage=PipelineStage.QUALIFIED,
            days_dormant=days_dormant,
        )

        # Save the reactivation message as an approved outreach
        from database.models import OutreachMessage
        touch_num = (lead.sequence_touch_count or 0) + 1
        msg = OutreachMessage(
            lead_id=lead_id,
            touch_number=touch_num,
            channel=result.get("channel", "email"),
            subject=result.get("subject", ""),
            body=result.get("body", ""),
            status="approved" if not settings.HUMAN_APPROVAL_REQUIRED else "draft",
            agent_generated=self.name,
        )
        await self.repo.save_outreach_message(msg)

        if not settings.HUMAN_APPROVAL_REQUIRED:
            await self.enqueue(
                agent_target="outreach_execution_agent",
                task_type="send_outreach",
                lead_id=lead_id,
                payload={"message_id": msg.id},
                priority=4,
            )

        await self.add_note(
            lead_id,
            f"Reactivation initiated (dormant {days_dormant} days). "
            f"Context: {context_type}. "
            f"Angle: {result.get('reactivation_angle', '')}. "
            f"Confidence: {confidence}%",
            note_type="general"
        )

        await self.log_event("lead.reactivated", lead_id, {
            "context_type": context_type,
            "days_dormant": days_dormant,
            "confidence": confidence,
            "channel": result.get("channel", "email"),
        })

        self.logger.info(
            f"[cyan]Reactivated[/cyan] {lead.display_name} | "
            f"dormant:{days_dormant}d | confidence:{confidence}%"
        )

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else {}
