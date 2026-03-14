"""
Website Audit Agent
--------------------
Mission: Analyse prospect websites and produce structured commercial audits
         that feed into ICP scoring, outreach personalisation, and follow-up.

Triggers:
  - lead_enrichment_agent enqueues 'audit_website' after enrichment (when domain found)
  - icp_qualification_agent enqueues 'audit_website' when website is present
  - Direct enqueue from orchestrator

Output stored in: website_audits table (linked via company_id + domain)
Downstream consumers: ICP scoring, outreach personalisation, follow-up agent.

Guardrails:
  - Skips audit if domain is missing or is a _nd_ placeholder
  - Skips re-audit if audit already exists within REFRESH_DAYS (configurable)
  - Marks audit as 'partial' if PageSpeed/scrape fails — still stores partial data
"""
import aiosqlite
import json
from datetime import datetime, timedelta

from database.models import Task, WebsiteAudit, now_iso
from core.agent_base import AgentBase
from prompts.prompts import WEBSITE_AUDIT_SYSTEM, website_audit_prompt
from integrations.enrichment import EnrichmentEngine

REFRESH_DAYS = 14  # Don't re-audit the same domain within this window


class WebsiteAuditAgent(AgentBase):
    name = "website_audit_agent"
    description = "Audits prospect websites for commercial insights used in outreach"

    def __init__(self, repo):
        super().__init__(repo)
        self.enricher = EnrichmentEngine()

    async def handle_task(self, task: Task):
        if task.task_type == "audit_website":
            await self._audit_website(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _audit_website(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead {lead_id} not found")
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        domain = company_data.get("domain", "")
        website_url = company_data.get("website_url", "") or payload.get("website_url", "")

        # Skip placeholder domains
        if not domain or domain.startswith("_nd_"):
            self.logger.info(f"No real domain for lead {lead_id} — skipping audit")
            return

        # Deduplicate: skip if recent audit already exists for this domain
        existing = await self.repo.get_audit_by_domain(domain)
        if existing and existing.status == "complete":
            cutoff = (datetime.utcnow() - timedelta(days=REFRESH_DAYS)).isoformat()
            if existing.created_at > cutoff:
                self.logger.info(
                    f"Recent audit exists for {domain} ({existing.created_at[:10]}) — skipping"
                )
                return

        audit_version = (existing.audit_version + 1) if existing else 1
        if not website_url and domain:
            website_url = f"https://{domain}"

        self.logger.info(f"Auditing: {domain} | lead:{lead_id}")

        # ── REAL WEBSITE DATA ──────────────────────────────────────────────
        try:
            enrichment = await self.enricher.enrich(
                domain=domain,
                website_url=website_url,
                company_name=company_data.get("name", ""),
                industry=company_data.get("industry", "")
            )
            enrich_status = "complete"
        except Exception as e:
            self.logger.warning(f"Enrichment failed for {domain}: {e}")
            enrichment = None
            enrich_status = "partial"

        # Build raw data dict for Claude
        if enrichment:
            raw_enrichment = {
                "website_live": enrichment.website_live,
                "website_title": enrichment.website_title,
                "cms": enrichment.cms,
                "pagespeed_mobile": enrichment.pagespeed_mobile,
                "pagespeed_desktop": enrichment.pagespeed_desktop,
                "lcp_seconds": enrichment.lcp_seconds,
                "has_ssl": enrichment.has_ssl,
                "mobile_friendly": enrichment.mobile_friendly,
                "has_ecommerce": enrichment.has_ecommerce,
                "has_google_analytics": enrichment.has_google_analytics,
                "has_blog": enrichment.has_blog,
                "tech_stack": enrichment.tech_stack,
                "emails_found": enrichment.emails_found,
                "phones_found": enrichment.phones_found,
                "social_links": enrichment.social_links,
                "performance_grade": enrichment.performance_grade,
                "pain_point_tags": enrichment.pain_point_tags,
                "buying_signal_tags": enrichment.buying_signal_tags,
            }
        else:
            raw_enrichment = {
                "website_live": False,
                "note": "Website data unavailable — scrape failed or site unreachable"
            }

        # ── CLAUDE AUDIT ──────────────────────────────────────────────────
        audit_context = {
            "company_name": company_data.get("name", ""),
            "domain": domain,
            "industry": company_data.get("industry", ""),
            "location": company_data.get("location", ""),
            "country": company_data.get("country", "UK"),
            "employee_count": company_data.get("employee_count", ""),
            "revenue_estimate": company_data.get("revenue_estimate", ""),
        }

        try:
            result = await self.call_claude_json(
                WEBSITE_AUDIT_SYSTEM,
                website_audit_prompt(audit_context, raw_enrichment),
                max_tokens=2000
            )
        except Exception as e:
            self.logger.error(f"Claude audit failed for {domain}: {e}")
            await self.log_event("audit.failed", lead_id, {"domain": domain, "error": str(e)})
            # Store a failed audit so we don't keep retrying immediately
            failed_audit = WebsiteAudit(
                company_id=lead.company_id,
                domain=domain,
                audit_version=audit_version,
                status="failed",
                failure_reason=str(e),
                created_at=now_iso(),
            )
            await self.repo.save_audit(failed_audit)
            return

        # ── ASSEMBLE AUDIT MODEL ──────────────────────────────────────────
        # Blend real data with Claude interpretation
        has_ssl = (enrichment.has_ssl if enrichment else False)
        mobile_score = (enrichment.pagespeed_mobile if enrichment else None)
        cms_detected = (enrichment.cms if enrichment else None)
        has_ga = (enrichment.has_google_analytics if enrichment else False)

        # Determine page_speed_signal from real score if available
        if enrichment and enrichment.pagespeed_mobile is not None:
            ps = enrichment.pagespeed_mobile
            if ps >= 80:
                page_speed_signal = "fast"
            elif ps >= 60:
                page_speed_signal = "average"
            elif ps >= 40:
                page_speed_signal = "slow"
            else:
                page_speed_signal = "very_slow"
        else:
            page_speed_signal = result.get("page_speed_signal", "average")

        audit = WebsiteAudit(
            company_id=lead.company_id,
            domain=domain,
            audit_version=audit_version,

            quality_score=result.get("quality_score"),
            opportunity_score=result.get("opportunity_score"),

            first_impression=result.get("first_impression"),
            value_prop_clarity=result.get("value_prop_clarity"),
            cta_quality=result.get("cta_quality"),
            design_assessment=result.get("design_assessment"),

            has_ssl=has_ssl,
            mobile_score=mobile_score,
            page_speed_signal=page_speed_signal,
            cms_detected=cms_detected,

            has_lead_capture=bool(result.get("has_lead_capture", False)),
            lead_capture_type=result.get("lead_capture_type"),
            trust_signals=result.get("trust_signals", []),
            missing_trust_signals=result.get("missing_trust_signals", []),

            has_meta_description=bool(result.get("has_meta_description", False)),
            has_structured_data=bool(result.get("has_structured_data", False)),
            has_google_analytics=has_ga,
            seo_signal=result.get("seo_signal"),

            priority_issues=result.get("priority_issues", []),
            ux_friction_points=result.get("ux_friction_points", []),
            outreach_hooks=result.get("outreach_hooks", []),
            service_angles=result.get("service_angles", []),
            follow_up_angles=result.get("follow_up_angles", []),

            summary=result.get("summary"),
            opportunity_narrative=result.get("opportunity_narrative"),
            recommended_cta=result.get("recommended_cta"),

            status=enrich_status,
            data_confidence=result.get("data_confidence", "medium"),
            scraped_url=website_url,
            created_at=now_iso(),
            refreshed_at=now_iso() if existing else None,
        )

        await self.repo.save_audit(audit)

        await self.log_event("audit.complete", lead_id, {
            "domain": domain,
            "quality_score": audit.quality_score,
            "opportunity_score": audit.opportunity_score,
            "service_angles": audit.service_angles,
            "hooks_count": len(audit.outreach_hooks or []),
            "issues_count": len(audit.priority_issues or []),
            "status": enrich_status,
        })

        self.logger.info(
            f"[green]Audit complete[/green] {domain} | "
            f"quality:{audit.quality_score} | opportunity:{audit.opportunity_score} | "
            f"angles:{audit.service_angles}"
        )

        # Leave a CRM note with the key findings
        hooks_str = " | ".join(audit.outreach_hooks or [])[:500]
        issues_str = ", ".join(
            i.get("issue", "") for i in (audit.priority_issues or [])[:3]
        )
        await self.add_note(
            lead_id,
            f"Website audit: quality={audit.quality_score}/100, opportunity={audit.opportunity_score}/100\n"
            f"Design: {audit.design_assessment} | Speed: {audit.page_speed_signal} | "
            f"SSL: {'✓' if audit.has_ssl else '✗'} | GA: {'✓' if audit.has_google_analytics else '✗'}\n"
            f"Top issues: {issues_str}\n"
            f"Outreach hook: {hooks_str}",
            note_type="enrichment"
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
                            d["tech_stack"] = []
                    return d
        return {}
