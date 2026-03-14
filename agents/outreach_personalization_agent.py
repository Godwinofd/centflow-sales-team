"""
Outreach Personalization Agent
-------------------------------
Mission: Generate highly personalized outreach copy for each lead.

Trigger: Lead qualified AND approved for outreach.
Output: Personalized email/LinkedIn message stored in outreach_messages.
        Routes to outreach_execution_agent (or human review queue).
"""
import aiosqlite
import json
from database.models import Task, OutreachMessage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import OUTREACH_SYSTEM, outreach_prompt
from config.settings import settings


class OutreachPersonalizationAgent(AgentBase):
    name = "outreach_personalization_agent"
    description = "Generates personalized outreach copy for each lead"

    async def handle_task(self, task: Task):
        if task.task_type == "generate_outreach":
            await self._generate_outreach(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _generate_outreach(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead not found: {lead_id}")
            return

        if lead.do_not_contact:
            self.logger.warning(f"Lead {lead_id} is DNC — skipping outreach")
            return

        locked = await self.repo.lock_lead(lead_id, self.name, duration_minutes=30)
        if not locked:
            self.logger.warning(f"Could not lock {lead_id}")
            return

        try:
            touch_number = payload.get("touch_number", 1)
            self.logger.info(f"Generating touch #{touch_number} for: {lead.display_name}")

            company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
            previous_messages = await self._get_previous_messages(lead_id)

            # Pull website audit hooks for personalisation
            audit = await self.repo.get_latest_audit_for_lead(lead_id)
            audit_hooks = []
            audit_context = {}
            if audit and audit.status in ("complete", "partial"):
                audit_hooks = audit.outreach_hooks or []
                audit_context = {
                    "outreach_hooks": audit_hooks,
                    "follow_up_angles": audit.follow_up_angles or [],
                    "service_angles": audit.service_angles or [],
                    "opportunity_narrative": audit.opportunity_narrative or "",
                    "recommended_cta": audit.recommended_cta or "",
                    "quality_score": audit.quality_score,
                    "opportunity_score": audit.opportunity_score,
                    "design_assessment": audit.design_assessment,
                    "page_speed_signal": audit.page_speed_signal,
                    "seo_signal": audit.seo_signal,
                    "has_google_analytics": audit.has_google_analytics,
                    "top_issue": (audit.priority_issues or [{}])[0].get("issue", "") if audit.priority_issues else "",
                }

            # Pull offer match for richer pitch context
            offer_match = await self.repo.get_offer_match(lead_id)
            offer_context = {}
            if offer_match:
                offer_context = {
                    "pitch_angle": offer_match.get("pitch_angle", ""),
                    "roi_narrative": offer_match.get("roi_narrative", ""),
                    "urgency_trigger": offer_match.get("urgency_trigger", ""),
                    "price_anchor": offer_match.get("price_anchor", ""),
                }

            lead_context = {
                "name": lead.display_name,
                "first_name": lead.first_name or lead.display_name.split()[0],
                "title": lead.title,
                "email": lead.email,
                "company": company_data.get("name", ""),
                "industry": company_data.get("industry", ""),
                "location": company_data.get("location", ""),
                "pain_point_tags": lead.pain_point_tags or [],
                "buying_signal_tags": lead.buying_signal_tags or [],
                "icp_score": lead.icp_score,
                "icp_tier": lead.icp_tier,
                "recommended_services": lead.recommended_services or [],
                "scoring_rationale": lead.scoring_rationale or "",
                "outreach_angle": payload.get("outreach_angle", ""),
                # V2 ICP signals — give Claude richer context for personalisation
                "website_quality_score": getattr(lead, "website_quality_score", None),
                "digital_maturity_score": getattr(lead, "digital_maturity_score", None),
                "growth_signals": getattr(lead, "growth_signals", []) or [],
                "opportunity_score": getattr(lead, "opportunity_score", None),
                "website_audit": audit_context,
                "offer_match": offer_context,
                # V2.2 Redesign prediction
                "redesign_likelihood_score": getattr(lead, "redesign_likelihood_score", None),
                "redesign_time_horizon": getattr(lead, "redesign_time_horizon", None),
                "redesign_signals": getattr(lead, "redesign_signals_detected", []) or [],
                # V2.3 Value assets — structured insights for outreach personalisation
                "value_assets": [
                    {
                        "type": a.asset_type,
                        "headline": a.headline,
                        "observation": a.observation,
                        "improvement": a.improvement,
                        "service_angle": a.service_angle,
                        "impact": a.impact_estimate,
                    }
                    for a in (await self.repo.get_top_value_assets(lead_id, limit=3, unused_only=True, context="outreach"))
                ],
            }

            prev_msgs_context = [
                {
                    "touch_number": m.touch_number,
                    "subject": m.subject,
                    "body": m.body[:300]
                }
                for m in previous_messages
            ]

            result = await self.call_claude_json(
                OUTREACH_SYSTEM,
                outreach_prompt(lead_context, company_data, touch_number, prev_msgs_context),
                max_tokens=1000
            )

            quality_score = result.get("quality_score", 3)
            if quality_score < 3:
                self.logger.warning(f"Low quality score ({quality_score}) for lead {lead_id} — regenerating")
                result = await self.call_claude_json(
                    OUTREACH_SYSTEM,
                    outreach_prompt(lead_context, company_data, touch_number, prev_msgs_context),
                    max_tokens=1000
                )

            # Create outreach message record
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

            # Mark value assets as consumed so follow-up uses fresh ones
            if touch_number == 1:
                used_assets = await self.repo.get_top_value_assets(lead_id, limit=3, unused_only=False, context="outreach")
                for asset in used_assets[:3]:
                    if not asset.used_in_outreach:
                        await self.repo.mark_asset_used(asset.id, context="outreach")

            await self.add_note(
                lead_id,
                f"Touch #{touch_number} generated. Quality: {quality_score}/5. "
                f"Personalization: {result.get('personalization_elements', [])}. "
                f"Subject: {result.get('subject', '')}",
                note_type="general"
            )

            await self.log_event("outreach.generated", lead_id, {
                "touch_number": touch_number,
                "quality_score": quality_score,
                "message_id": msg.id,
                "status": status
            })

            if settings.HUMAN_APPROVAL_REQUIRED:
                # Flag for human review
                await self.repo.update_lead(lead_id, {
                    "human_review_required": True,
                    "human_review_reason": f"Touch #{touch_number} needs approval before sending",
                    "human_approved": None
                })
                self.logger.info(f"Touch #{touch_number} queued for human approval | lead:{lead_id}")
            else:
                # Auto-route to execution
                await self.enqueue(
                    agent_target="outreach_execution_agent",
                    task_type="send_outreach",
                    lead_id=lead_id,
                    payload={"message_id": msg.id},
                    priority=3
                )

        except Exception as e:
            self.logger.error(f"Outreach generation failed for {lead_id}: {e}", exc_info=True)
        finally:
            await self.repo.unlock_lead(lead_id)

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else {}

    async def _get_previous_messages(self, lead_id: str) -> list:
        return await self.repo.get_outreach_history(lead_id)
