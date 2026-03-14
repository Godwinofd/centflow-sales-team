"""
ICP Qualification Agent
-----------------------
Mission: Score each enriched lead against Centflow's ICP and tier them.

Trigger: Lead reaches stage 'lead_enriched'.
Output: ICP score, tier, recommended services, routing decision → stage 'qualified'.
"""
import aiosqlite
import json
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import ICP_SYSTEM, icp_scoring_prompt
from config.icp_criteria import ICP_TIERS
from config.redesign_signals import ICP_REDESIGN_BONUS, get_likelihood_band
from config.settings import settings


class ICPQualificationAgent(AgentBase):
    name = "icp_qualification_agent"
    description = "Scores leads against Centflow ICP and decides routing"

    async def handle_task(self, task: Task):
        if task.task_type == "score_lead":
            await self._score_lead(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _score_lead(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead not found: {lead_id}")
            return

        locked = await self.repo.lock_lead(lead_id, self.name, duration_minutes=20)
        if not locked:
            self.logger.warning(f"Could not lock {lead_id}")
            return

        try:
            self.logger.info(f"Scoring lead: {lead.display_name}")

            company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}

            # Pull in website audit data if available (adds richer context for scoring)
            audit = await self.repo.get_latest_audit_for_lead(lead_id)
            audit_context = {}
            if audit:
                audit_context = {
                    "website_quality_score": audit.quality_score,
                    "website_opportunity_score": audit.opportunity_score,
                    "design_assessment": audit.design_assessment,
                    "page_speed_signal": audit.page_speed_signal,
                    "cta_quality": audit.cta_quality,
                    "seo_signal": audit.seo_signal,
                    "has_google_analytics": audit.has_google_analytics,
                    "has_lead_capture": audit.has_lead_capture,
                    "priority_issues_count": len(audit.priority_issues or []),
                    "service_angles": audit.service_angles,
                    "top_priority_issue": (audit.priority_issues or [{}])[0].get("issue", "") if audit.priority_issues else "",
                }

            # Redesign prediction bonus — inject if prediction already ran
            redesign_score = getattr(lead, "redesign_likelihood_score", None)
            redesign_band = get_likelihood_band(redesign_score) if redesign_score is not None else "low"
            redesign_bonus = ICP_REDESIGN_BONUS.get(redesign_band, 0)

            lead_context = {
                "name": lead.display_name,
                "title": lead.title,
                "email": lead.email,
                "seniority": lead.seniority,
                "company": company_data.get("name", ""),
                "industry": company_data.get("industry", ""),
                "revenue": company_data.get("revenue_estimate", "unknown"),
                "employees": company_data.get("employee_count", "unknown"),
                "location": company_data.get("location", ""),
                "country": company_data.get("country", ""),
                "tech_stack": company_data.get("tech_stack", []),
                "pain_point_tags": lead.pain_point_tags or [],
                "buying_signal_tags": lead.buying_signal_tags or [],
                "website_performance_score": lead.website_performance_score,
                "seo_traffic_estimate": lead.seo_traffic_estimate,
                "enrichment_completeness": lead.enrichment_completeness,
                # V2 ICP fields
                "website_quality_score": getattr(lead, "website_quality_score", None),
                "digital_maturity_score": getattr(lead, "digital_maturity_score", None),
                "growth_signals": getattr(lead, "growth_signals", None),
                # V2.2 Redesign prediction
                "redesign_likelihood_score": redesign_score,
                "redesign_time_horizon": getattr(lead, "redesign_time_horizon", None),
                "redesign_signals_detected": getattr(lead, "redesign_signals_detected", []) or [],
                "redesign_pain_bonus": redesign_bonus,  # injected into pain_signals score
                "website_audit": audit_context,
            }

            result = await self.call_claude_json(
                ICP_SYSTEM,
                icp_scoring_prompt(lead_context, company_data),
                max_tokens=1000
            )

            icp_score = result.get("icp_score", 0)
            icp_tier = result.get("icp_tier", "tier_3")
            recommended_services = result.get("recommended_services", [])
            rationale = result.get("scoring_rationale", "")
            auto_approve = result.get("auto_approve_outreach", False)
            disqualifiers = result.get("disqualifiers_found", [])
            # V2 ICP fields
            website_quality_score = result.get("website_quality_score") or (
                audit_context.get("website_quality_score") if audit_context else None
            )
            digital_maturity_score = result.get("digital_maturity_score")
            growth_signals_detected = result.get("growth_signals_detected", [])
            opportunity_score = result.get("opportunity_score")

            # V2 ICP quality guardrails — run before accepting as qualified
            from core.guardrails import GuardrailsEngine
            guards = GuardrailsEngine(self.repo.db_path)
            quality_guard = guards.check_icp_quality_signals(
                website_quality_score=website_quality_score,
                digital_maturity_score=digital_maturity_score,
                pain_signals=lead.pain_point_tags or [],
                buying_signals=lead.buying_signal_tags or [],
                growth_signals=growth_signals_detected,
                icp_score=icp_score,
            )
            if not quality_guard.allowed:
                disqualifiers.append(quality_guard.code)
                rationale = f"{quality_guard.reason}. Original: {rationale}"
                icp_tier = "disqualified"

            # Handle disqualifiers
            if disqualifiers or icp_tier == "disqualified":
                await self.repo.update_lead(lead_id, {
                    "icp_score": icp_score,
                    "icp_tier": "disqualified",
                    "scoring_rationale": rationale,
                    "stage": PipelineStage.DISQUALIFIED,
                    "stage_entered_at": now_iso(),
                })
                await self.add_note(
                    lead_id,
                    f"Disqualified. Score: {icp_score}. Disqualifiers: {disqualifiers}. {rationale}",
                    note_type="scoring"
                )
                await self.log_event("lead.disqualified", lead_id, {"score": icp_score, "disqualifiers": disqualifiers})
                self.logger.info(f"Lead {lead_id} DISQUALIFIED (score:{icp_score})")
                return

            # Determine human review requirement
            tier_config = ICP_TIERS.get(icp_tier, {})
            needs_review = (not tier_config.get("auto_approve_outreach", False)) and settings.HUMAN_APPROVAL_REQUIRED

            updates = {
                "icp_score": icp_score,
                "icp_tier": icp_tier,
                "recommended_services": recommended_services,
                "scoring_rationale": rationale,
                "stage": PipelineStage.QUALIFIED,
                "stage_entered_at": now_iso(),
                "human_review_required": needs_review,
                "human_review_reason": f"ICP Tier {icp_tier} requires human approval before outreach" if needs_review else None,
                "priority": "high" if icp_tier == "tier_1" else "medium" if icp_tier == "tier_2" else "low",
                # V2 ICP scoring signals
                "website_quality_score": website_quality_score,
                "digital_maturity_score": digital_maturity_score,
                "growth_signals": growth_signals_detected,
                "opportunity_score": opportunity_score,
            }
            await self.repo.update_lead(lead_id, updates)

            await self.add_note(
                lead_id,
                f"ICP Score: {icp_score}/100 | Tier: {icp_tier} | Services: {recommended_services}. "
                f"Rationale: {rationale}. Angle: {result.get('outreach_angle', '')}",
                note_type="scoring"
            )

            await self.log_event("lead.scored", lead_id, {
                "score": icp_score,
                "tier": icp_tier,
                "services": recommended_services,
                "needs_review": needs_review
            })

            # Always trigger offer matching for scored leads (feeds outreach + proposals)
            await self.enqueue(
                agent_target="offer_matching_agent",
                task_type="match_offer",
                lead_id=lead_id,
                payload={"icp_tier": icp_tier, "icp_score": icp_score},
                priority=4
            )

            # Update segment stats
            await self.enqueue(
                agent_target="sales_learning_agent",
                task_type="update_segment_stats",
                lead_id=lead_id,
                payload={"event_type": "lead_scored", "icp_score": icp_score, "tier": icp_tier},
                priority=9
            )

            if needs_review:
                self.logger.info(f"Lead {lead_id} (tier:{icp_tier}) → human review queue")
            else:
                self.logger.info(f"Lead {lead_id} (tier:{icp_tier}, score:{icp_score}) → auto-approved for outreach")
                await self.enqueue(
                    agent_target="outreach_personalization_agent",
                    task_type="generate_outreach",
                    lead_id=lead_id,
                    payload={
                        "touch_number": 1,
                        "outreach_angle": result.get("outreach_angle", ""),
                        "recommended_services": recommended_services
                    },
                    priority=3
                )

        except Exception as e:
            self.logger.error(f"Scoring failed for {lead_id}: {e}", exc_info=True)
        finally:
            await self.repo.unlock_lead(lead_id)

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    if d.get("tech_stack"):
                        d["tech_stack"] = json.loads(d["tech_stack"])
                    return d
        return {}
