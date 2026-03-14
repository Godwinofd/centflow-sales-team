"""
Value Asset Generator Agent
-----------------------------
Mission: Generate structured, typed, reusable insight assets about a prospect's
         digital presence that make outreach insight-driven rather than generic.

Trigger: After ICP scoring, when:
  - icp_tier is tier_1 or tier_2
  - redesign_likelihood_score >= 60
  - opportunity_score >= 65

Input data:
  - Website audit findings (outreach_hooks, priority_issues, scores, signals)
  - ICP scoring context (tier, recommended services, pain signals)
  - Offer match (pitch angle, ROI narrative, primary service)
  - Redesign prediction (likelihood score, key signals, time horizon)
  - Industry benchmark (what top performers in their sector do)

Output:
  - Up to 5 typed ValueAsset objects stored in value_assets table
  - CRM note summarising generated assets
  - Assets flagged available for: outreach_personalization_agent,
    follow_up_agent, proposal_support_agent

Each asset follows schema:
  asset_type      — category of insight
  headline        — short title (the problem in 10 words)
  observation     — specific, evidence-based observation
  improvement     — concrete, actionable recommendation
  service_angle   — which Centflow service solves this
  impact_estimate — high/medium/low
"""
import json
import aiosqlite
from database.models import Task, ValueAsset, now_iso
from core.agent_base import AgentBase
from prompts.prompts import VALUE_ASSET_SYSTEM, value_asset_prompt
from config.value_assets import (
    ASSET_TYPES, ASSET_PRIORITY_ORDER, MAX_ASSETS_PER_LEAD,
    get_industry_benchmark, should_run_vag,
)


class ValueAssetGeneratorAgent(AgentBase):
    name = "value_asset_generator_agent"
    description = "Generates structured insight assets to power insight-driven outreach"

    async def handle_task(self, task: Task):
        if task.task_type == "generate_value_assets":
            await self._generate_assets(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _generate_assets(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        # Guard: check trigger conditions
        if not should_run_vag(lead):
            self.logger.info(
                f"VAG skipped for {lead.display_name} — doesn't meet trigger conditions "
                f"(tier={lead.icp_tier}, redesign={getattr(lead, 'redesign_likelihood_score', None)}, "
                f"opportunity={getattr(lead, 'opportunity_score', None)})"
            )
            return

        # Guard: dedup — don't regenerate if assets already exist
        if await self.repo.has_value_assets(lead_id):
            self.logger.info(f"VAG skipped — assets already exist for {lead.display_name}")
            return

        self.logger.info(f"Generating value assets for: {lead.display_name}")

        # ── Gather all inputs ──────────────────────────────────
        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        industry = company_data.get("industry", "")

        audit = await self.repo.get_latest_audit_for_lead(lead_id)
        audit_data = self._flatten_audit(audit) if audit else {}

        offer_match = await self.repo.get_offer_match(lead_id) or {}

        redesign_data = {
            "redesign_likelihood_score": getattr(lead, "redesign_likelihood_score", None),
            "redesign_time_horizon":     getattr(lead, "redesign_time_horizon", None),
            "redesign_signals_detected": getattr(lead, "redesign_signals_detected", []) or [],
        }

        industry_benchmark = get_industry_benchmark(industry)

        lead_context = {
            "name":                 lead.display_name,
            "company":              company_data.get("name", ""),
            "industry":             industry,
            "location":             company_data.get("location", ""),
            "icp_tier":             lead.icp_tier,
            "icp_score":            lead.icp_score,
            "pain_point_tags":      lead.pain_point_tags or [],
            "buying_signal_tags":   lead.buying_signal_tags or [],
            "growth_signals":       getattr(lead, "growth_signals", []) or [],
            "recommended_services": lead.recommended_services or [],
            "scoring_rationale":    lead.scoring_rationale or "",
            "opportunity_score":    getattr(lead, "opportunity_score", None),
            "website_quality_score": getattr(lead, "website_quality_score", None),
            "digital_maturity_score": getattr(lead, "digital_maturity_score", None),
        }

        # ── Call Claude ────────────────────────────────────────
        result = await self.call_claude_json(
            VALUE_ASSET_SYSTEM,
            value_asset_prompt(
                lead_context=lead_context,
                audit_data=audit_data,
                offer_match=offer_match,
                redesign_data=redesign_data,
                industry_benchmark=industry_benchmark,
                existing_asset_types=[],
            ),
            max_tokens=1500
        )

        # result should be a list of asset dicts
        if isinstance(result, dict):
            # Claude sometimes wraps in {"assets": [...]}
            raw_assets = result.get("assets", result.get("value_assets", [result]))
        elif isinstance(result, list):
            raw_assets = result
        else:
            raw_assets = []

        # ── Persist assets ─────────────────────────────────────
        saved = []
        seen_types = set()

        for raw in raw_assets[:MAX_ASSETS_PER_LEAD]:
            asset_type = raw.get("asset_type", "")
            if not asset_type or asset_type not in ASSET_TYPES:
                continue
            if asset_type in seen_types:
                continue  # dedup same type within one generation pass
            seen_types.add(asset_type)

            headline    = (raw.get("headline") or "").strip()
            observation = (raw.get("observation") or "").strip()
            improvement = (raw.get("improvement") or "").strip()
            if not headline or not observation or not improvement:
                continue  # skip incomplete assets

            asset = ValueAsset(
                lead_id=lead_id,
                asset_type=asset_type,
                headline=headline,
                observation=observation,
                improvement=improvement,
                service_angle=raw.get("service_angle"),
                impact_estimate=raw.get("impact_estimate", "medium"),
                evidence_source=raw.get("evidence_source", "website_audit"),
                industry_context=raw.get("industry_context"),
            )
            await self.repo.save_value_asset(asset)
            saved.append(asset)

        if not saved:
            self.logger.warning(f"VAG: no valid assets generated for {lead.display_name}")
            return

        # ── CRM note ───────────────────────────────────────────
        asset_lines = "\n".join(
            f"  [{a.impact_estimate.upper()}] [{a.asset_type}] {a.headline} → {a.service_angle}"
            for a in saved
        )
        await self.add_note(
            lead_id,
            f"Value Asset Generator: {len(saved)} assets created\n{asset_lines}",
            note_type="general"
        )

        await self.log_event("value_assets.generated", lead_id, {
            "count": len(saved),
            "types": [a.asset_type for a in saved],
            "high_impact": sum(1 for a in saved if a.impact_estimate == "high"),
        })

        self.logger.info(
            f"Generated {len(saved)} value assets for {lead.display_name}: "
            + ", ".join(f"{a.asset_type}({a.impact_estimate})" for a in saved)
        )

    def _flatten_audit(self, audit) -> dict:
        fields = [
            "quality_score", "opportunity_score", "first_impression",
            "value_prop_clarity", "cta_quality", "design_assessment",
            "has_ssl", "mobile_score", "page_speed_signal", "cms_detected",
            "has_lead_capture", "lead_capture_type", "trust_signals",
            "missing_trust_signals", "has_meta_description", "has_structured_data",
            "has_google_analytics", "seo_signal", "priority_issues",
            "ux_friction_points", "outreach_hooks", "service_angles",
            "follow_up_angles", "summary", "opportunity_narrative", "recommended_cta",
        ]
        return {f: getattr(audit, f, None) for f in fields}

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                if row:
                    d = dict(row)
                    if d.get("tech_stack") and isinstance(d["tech_stack"], str):
                        try:
                            d["tech_stack"] = json.loads(d["tech_stack"])
                        except Exception:
                            d["tech_stack"] = []
                    return d
        return {}
