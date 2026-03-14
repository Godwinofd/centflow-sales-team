"""
Website Redesign Prediction Agent
----------------------------------
Mission: Score how likely a company is to need/pursue a website redesign
         in the next 3–6 months. Contact them before they start searching.

Trigger: After website_audit_agent completes (or after enrichment if no audit).
Output:  redesign_likelihood_score (0–100), detected signals, time horizon,
         outreach angle recommendation → saved to lead record.

Signal categories:
  Website signals     (max 30) — audit quality, design age, CTA, mobile, speed
  Business signals    (max 30) — hiring, expansion, rebranding, funding
  Technology signals  (max 20) — missing analytics, outdated CMS, no CRM
  Reputation signals  (max 20) — trust gaps, poor reviews, weak SEO
"""
import json
from database.models import Task, now_iso
from core.agent_base import AgentBase
from prompts.prompts import REDESIGN_PREDICTION_SYSTEM, redesign_prediction_prompt
from config.redesign_signals import (
    WEBSITE_SIGNALS, BUSINESS_SIGNALS, TECHNOLOGY_SIGNALS, REPUTATION_SIGNALS,
    CATEGORY_MAX, REDESIGN_THRESHOLDS, TIME_HORIZON, ICP_REDESIGN_BONUS,
    REDESIGN_OUTREACH_ANGLES, get_likelihood_band,
)
import aiosqlite


class RedesignPredictionAgent(AgentBase):
    name = "redesign_prediction_agent"
    description = "Predicts website redesign likelihood to time outreach perfectly"

    async def handle_task(self, task: Task):
        if task.task_type == "predict_redesign":
            await self._predict_redesign(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _predict_redesign(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        self.logger.info(f"Predicting redesign likelihood for: {lead.display_name}")

        # ── Gather all signal data ─────────────────────────────
        audit = await self.repo.get_latest_audit_for_lead(lead_id)
        audit_data = self._flatten_audit(audit) if audit else {}

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        tech_stack = company_data.get("tech_stack") or []
        if isinstance(tech_stack, str):
            try:
                tech_stack = json.loads(tech_stack)
            except Exception:
                tech_stack = []

        buying_tags = lead.buying_signal_tags or []
        pain_tags = lead.pain_point_tags or []
        growth_tags = getattr(lead, "growth_signals", None) or []
        all_signal_tags = list(set(buying_tags + pain_tags + growth_tags))

        # ── Deterministic signal detection ────────────────────
        detected = {}
        scores = {"website": 0, "business": 0, "technology": 0, "reputation": 0}

        # Website signals
        for key, sig in WEBSITE_SIGNALS.items():
            try:
                if sig["detect"](audit_data):
                    detected[key] = {"category": "website", "points": sig["points"], "description": sig["description"]}
                    scores["website"] += sig["points"]
            except Exception:
                pass

        # Business signals
        for key, sig in BUSINESS_SIGNALS.items():
            match_tags = sig["detect_tags"]
            if any(t in all_signal_tags for t in match_tags):
                detected[key] = {"category": "business", "points": sig["points"], "description": sig["description"]}
                scores["business"] += sig["points"]

        # Technology signals
        for key, sig in TECHNOLOGY_SIGNALS.items():
            try:
                if sig["detect"](audit_data, tech_stack):
                    detected[key] = {"category": "technology", "points": sig["points"], "description": sig["description"]}
                    scores["technology"] += sig["points"]
            except Exception:
                pass

        # Reputation signals
        for key, sig in REPUTATION_SIGNALS.items():
            try:
                if sig["detect"](audit_data, buying_tags):
                    detected[key] = {"category": "reputation", "points": sig["points"], "description": sig["description"]}
                    scores["reputation"] += sig["points"]
            except Exception:
                pass

        # ── Cap each category and compute raw total ────────────
        capped = {
            "website":    min(scores["website"],    CATEGORY_MAX["website"]),
            "business":   min(scores["business"],   CATEGORY_MAX["business"]),
            "technology": min(scores["technology"], CATEGORY_MAX["technology"]),
            "reputation": min(scores["reputation"], CATEGORY_MAX["reputation"]),
        }
        raw_score = sum(capped.values())
        likelihood_score = min(raw_score, 100)

        band = get_likelihood_band(likelihood_score)
        time_horizon = TIME_HORIZON[band]
        outreach_angle = REDESIGN_OUTREACH_ANGLES[band]

        # ── Claude — narrative explanation + enriched signals ──
        lead_context = {
            "name": lead.display_name,
            "company": company_data.get("name", ""),
            "industry": company_data.get("industry", ""),
            "location": company_data.get("location", ""),
            "buying_signals": buying_tags,
            "pain_signals": pain_tags,
            "growth_signals": growth_tags,
            "tech_stack": tech_stack,
        }

        try:
            result = await self.call_claude_json(
                REDESIGN_PREDICTION_SYSTEM,
                redesign_prediction_prompt(
                    lead_context=lead_context,
                    audit_data=audit_data,
                    detected_signals=detected,
                    category_scores=capped,
                    likelihood_score=likelihood_score,
                    band=band,
                ),
                max_tokens=600
            )
            explanation = result.get("explanation", "")
            key_signals = result.get("key_signals", [s["description"] for s in list(detected.values())[:4]])
            enriched_time_horizon = result.get("time_horizon", time_horizon)
            pitch_hook = result.get("pitch_hook", "")
        except Exception as e:
            self.logger.warning(f"Claude call failed for redesign prediction, using deterministic only: {e}")
            explanation = f"Redesign likelihood score: {likelihood_score}/100 based on {len(detected)} detected signals."
            key_signals = [s["description"] for s in list(detected.values())[:4]]
            enriched_time_horizon = time_horizon
            pitch_hook = ""

        # ── Persist to lead record ─────────────────────────────
        await self.repo.update_lead(lead_id, {
            "redesign_likelihood_score": likelihood_score,
            "redesign_signals_detected": list(detected.keys()),
            "redesign_prediction_at": now_iso(),
            "redesign_time_horizon": enriched_time_horizon,
        })

        # Add CRM note
        signal_lines = "\n".join(
            f"  [{s['category'].upper()}] {s['description']} (+{s['points']})"
            for s in list(detected.values())[:8]
        )
        await self.add_note(
            lead_id,
            f"Redesign Prediction: {likelihood_score}/100 ({band.upper()}) | "
            f"Time horizon: {enriched_time_horizon}\n"
            f"Signals detected ({len(detected)}):\n{signal_lines}\n"
            f"Explanation: {explanation[:300]}",
            note_type="scoring"
        )

        await self.log_event("redesign.predicted", lead_id, {
            "likelihood_score": likelihood_score,
            "band": band,
            "signals_detected": len(detected),
            "category_scores": capped,
            "time_horizon": enriched_time_horizon,
        })

        self.logger.info(
            f"Redesign prediction for {lead.display_name}: "
            f"{likelihood_score}/100 ({band}) | {len(detected)} signals | horizon: {enriched_time_horizon}"
        )

        # ── Downstream: trigger ICP scoring if not already scored ──
        if not lead.icp_score or lead.icp_score == 0:
            await self.enqueue(
                agent_target="icp_qualification_agent",
                task_type="score_lead",
                lead_id=lead_id,
                payload={"redesign_likelihood_score": likelihood_score},
                priority=4,
            )

    def _flatten_audit(self, audit) -> dict:
        """Convert WebsiteAudit model to a plain dict for signal detection."""
        if audit is None:
            return {}
        fields = [
            "quality_score", "opportunity_score", "first_impression",
            "value_prop_clarity", "cta_quality", "design_assessment",
            "has_ssl", "mobile_score", "page_speed_signal", "cms_detected",
            "has_lead_capture", "lead_capture_type", "trust_signals",
            "missing_trust_signals", "has_meta_description", "has_structured_data",
            "has_google_analytics", "seo_signal", "priority_issues",
            "ux_friction_points", "outreach_hooks", "service_angles",
        ]
        d = {}
        for f in fields:
            val = getattr(audit, f, None)
            d[f] = val
        return d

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
