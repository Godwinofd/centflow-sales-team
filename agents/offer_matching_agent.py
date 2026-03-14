"""
Offer Matching Agent
---------------------
Mission: Map each qualified lead's specific situation to the most compelling
         Centflow service offer — with specific pitch angles, ROI framing,
         price anchoring, and urgency triggers.

Trigger: After ICP qualification (lead stage = qualified)
         OR on demand when outreach is being generated

Output:
  - offer_matches table record
  - lead.offer_match_id updated
  - Note added to CRM
  - Feeds directly into outreach personalization and proposal support

Decision rules:
  - Primary service = the one that solves the biggest visible pain first
  - Supporting services = natural upgrades / complements
  - Confidence < 60 → still save match but flag lower quality
  - Uses segment_performance to validate which angles work for this industry
"""
import aiosqlite
import json
from database.models import Task, now_iso
from core.agent_base import AgentBase
from prompts.prompts import OFFER_MATCHING_SYSTEM, offer_matching_prompt
from config.icp_criteria import SERVICE_FIT_MAP


class OfferMatchingAgent(AgentBase):
    name = "offer_matching_agent"
    description = "Maps lead profile to optimal service offer with pitch angles and ROI framing"

    async def handle_task(self, task: Task):
        if task.task_type in ("match_offer", "generate_offer_match"):
            await self._match_offer(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _match_offer(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead {lead_id} not found")
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        audit = await self.repo.get_latest_audit_for_lead(lead_id)
        audit_data = {}
        if audit:
            audit_data = {
                "quality_score": audit.quality_score,
                "opportunity_score": audit.opportunity_score,
                "service_angles": audit.service_angles,
                "priority_issues": audit.priority_issues,
                "page_speed_signal": audit.page_speed_signal,
                "seo_signal": audit.seo_signal,
                "has_google_analytics": audit.has_google_analytics,
                "has_lead_capture": audit.has_lead_capture,
                "cta_quality": audit.cta_quality,
                "design_assessment": audit.design_assessment,
                "opportunity_narrative": audit.opportunity_narrative,
            }

        industry = company_data.get("industry", lead.icp_tier or "")
        segment_data = await self.repo.get_segment_performance(industry=industry)

        lead_context = {
            "name": lead.display_name,
            "title": lead.title,
            "industry": industry,
            "location": company_data.get("location", ""),
            "country": company_data.get("country", "UK"),
            "revenue": company_data.get("revenue_estimate", "unknown"),
            "employees": company_data.get("employee_count", "unknown"),
            "pain_point_tags": lead.pain_point_tags or [],
            "buying_signal_tags": lead.buying_signal_tags or [],
            "icp_score": lead.icp_score,
            "icp_tier": lead.icp_tier,
            "recommended_services": lead.recommended_services or [],
            "scoring_rationale": lead.scoring_rationale or "",
        }

        self.logger.info(f"Matching offer for {lead.display_name} | industry:{industry}")

        try:
            result = await self.call_claude_json(
                OFFER_MATCHING_SYSTEM,
                offer_matching_prompt(lead_context, company_data, audit_data, segment_data[:5]),
                max_tokens=1200
            )
        except Exception as e:
            self.logger.error(f"Offer matching failed for {lead_id}: {e}")
            return

        primary_service = result.get("primary_service", "growth_retainer")
        supporting = result.get("supporting_services", [])
        pitch_angle = result.get("pitch_angle", "")
        price_anchor = result.get("price_anchor", "")
        roi_narrative = result.get("roi_narrative", "")
        urgency_trigger = result.get("urgency_trigger", "")
        confidence = result.get("confidence", 50)

        offer_id = await self.repo.save_offer_match(
            lead_id=lead_id,
            primary_service=primary_service,
            supporting_services=supporting,
            pitch_angle=pitch_angle,
            price_anchor=price_anchor,
            roi_narrative=roi_narrative,
            urgency_trigger=urgency_trigger,
            confidence=confidence,
        )

        # Update lead's segment key for performance tracking
        country = company_data.get("country", "UK").lower()
        segment_key = f"{industry.lower()}:{primary_service}:{country}"
        await self.repo.update_lead(lead_id, {"segment_key": segment_key})

        note = (
            f"Offer match (confidence:{confidence}%)\n"
            f"Primary: {primary_service} | Supporting: {', '.join(supporting)}\n"
            f"Pitch angle: {pitch_angle[:200]}\n"
            f"ROI narrative: {roi_narrative[:200]}\n"
            f"Urgency: {urgency_trigger[:150]}\n"
            f"Likely objection: {result.get('objection_preview', 'unknown')}"
        )
        await self.add_note(lead_id, note, note_type="scoring")

        await self.log_event("offer.matched", lead_id, {
            "primary_service": primary_service,
            "supporting": supporting,
            "confidence": confidence,
            "offer_id": offer_id,
        })

        self.logger.info(
            f"[green]Offer matched[/green] {lead.display_name} | "
            f"primary:{primary_service} | confidence:{confidence}%"
        )

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    if d.get("tech_stack"):
                        try:
                            d["tech_stack"] = json.loads(d["tech_stack"])
                        except Exception:
                            pass
                    return d
        return {}
