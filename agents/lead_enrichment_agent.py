"""
Lead Enrichment Agent (REAL)
----------------------------
Enriches leads using:
  - Google PageSpeed API (real performance scores)
  - Website scraping (CMS, tech stack, contact info, pain signals)
  - Clearbit (if configured)
  - Hunter.io email finder (if configured)
  - Claude AI (infers context and generates enrichment summary)

Trigger: Lead at stage 'lead_found'
Output:  Enriched lead at 'lead_enriched' with pain/buying signal tags
"""
import aiosqlite
import json
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from core.guardrails import GuardrailsEngine, normalize_domain
from integrations.enrichment import EnrichmentEngine
from integrations.scraper import HunterClient
from prompts.prompts import ENRICHMENT_SYSTEM, enrichment_prompt


class LeadEnrichmentAgent(AgentBase):
    name = "lead_enrichment_agent"
    description = "Enriches leads with real website, performance, and contact data"

    def __init__(self, repo):
        super().__init__(repo)
        self.enricher = EnrichmentEngine()
        self.hunter = HunterClient()
        self.guards = GuardrailsEngine(repo.db_path)

    async def handle_task(self, task: Task):
        if task.task_type == "enrich_lead":
            await self._enrich_lead(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _enrich_lead(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            self.logger.error(f"Lead {lead_id} not found")
            return

        locked = await self.repo.lock_lead(lead_id, self.name, duration_minutes=30)
        if not locked:
            self.logger.warning(f"Could not lock {lead_id}")
            return

        try:
            self.logger.info(f"Enriching: {lead.display_name} | {lead.email}")
            company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}

            raw_domain = normalize_domain(company_data.get("domain", ""))
            # _nd_ prefix = no-domain placeholder; don't use as a real URL
            domain = raw_domain if not raw_domain.startswith("_nd_") else ""
            website_url = payload.get("website_url") or company_data.get("website_url") or ""
            if website_url and "_nd_" in website_url:
                website_url = ""
            if not website_url and domain:
                website_url = f"https://{domain}"

            # ── REAL ENRICHMENT ──────────────────────────────────────
            enrichment = await self.enricher.enrich(
                domain=domain,
                website_url=website_url,
                company_name=company_data.get("name", ""),
                industry=company_data.get("industry", "")
            )

            # ── EMAIL FINDING (Hunter.io) ─────────────────────────────
            email_found = lead.email
            contact_first = lead.first_name
            contact_last = lead.last_name
            contact_title = lead.title

            if not email_found and self.hunter.available and domain:
                if contact_first and contact_last:
                    # Named person — use email-finder
                    self.logger.info(f"Hunter.io email-finder: {contact_first} {contact_last} @ {domain}")
                    hunter_result = await self.hunter.find_email(
                        first_name=contact_first,
                        last_name=contact_last,
                        domain=domain
                    )
                    if hunter_result and hunter_result.get("confidence", 0) > 60:
                        email_found = hunter_result["email"]
                        self.logger.info(f"Hunter found: {email_found} (conf:{hunter_result['confidence']}%)")
                else:
                    # No named contact yet — try domain search for any senior person
                    self.logger.info(f"Hunter.io domain-search: {domain}")
                    emails = await self.hunter.domain_search(domain, department="management")
                    if not emails:
                        emails = await self.hunter.domain_search(domain)
                    if emails:
                        best = max(emails, key=lambda e: e.get("confidence", 0))
                        if best.get("confidence", 0) > 40:
                            email_found = best.get("value", "")
                            contact_first = contact_first or best.get("first_name", "")
                            contact_last = contact_last or best.get("last_name", "")
                            contact_title = contact_title or best.get("position", "")
                            self.logger.info(
                                f"Hunter domain found: {email_found} "
                                f"({contact_first} {contact_last}, {contact_title})"
                            )

            # Fall back to any emails found on the website
            if not email_found and enrichment.emails_found:
                email_found = enrichment.emails_found[0]
                self.logger.info(f"Using website email: {email_found}")

            # Update contact name if Hunter found one
            if contact_first and not lead.first_name:
                await self.repo.update_lead(lead_id, {
                    "first_name": contact_first,
                    "last_name": contact_last,
                    "full_name": f"{contact_first} {contact_last}".strip() or lead.full_name,
                    "title": contact_title or lead.title,
                })

            # ── CLAUDE ENRICHMENT SUMMARY ─────────────────────────────
            # Claude augments with inferred context and a human-readable summary
            lead_context = {
                "name": lead.display_name,
                "title": lead.title,
                "email": email_found,
                "company": company_data.get("name", ""),
                "domain": domain,
                "industry": company_data.get("industry", enrichment.industry),
                "location": company_data.get("location", enrichment.location),
                "revenue": company_data.get("revenue_estimate", "unknown"),
                "employees": company_data.get("employee_count", enrichment.employee_count or "unknown"),
            }
            raw_data = {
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
            }

            claude_result = await self.call_claude_json(
                ENRICHMENT_SYSTEM,
                enrichment_prompt(lead_context, raw_data),
                max_tokens=1200
            )

            # Merge Claude tags with real tags
            all_pain_tags = list(set(
                enrichment.pain_point_tags +
                claude_result.get("pain_point_tags", [])
            ))
            all_buying_tags = list(set(
                enrichment.buying_signal_tags +
                claude_result.get("buying_signal_tags", [])
            ))

            # Final completeness (use real score, Claude can boost it slightly)
            completeness = max(
                enrichment.completeness_score,
                claude_result.get("enrichment_completeness", 0)
            )

            # ── WRITE TO CRM ─────────────────────────────────────────
            updates = {
                "pain_point_tags": all_pain_tags,
                "buying_signal_tags": all_buying_tags,
                "enrichment_completeness": completeness,
                "website_performance_score": enrichment.pagespeed_mobile,
                "seo_traffic_estimate": enrichment.seo_traffic_estimate or claude_result.get("seo_traffic_estimate"),
                "enrichment_date": now_iso(),
                "stage": PipelineStage.LEAD_ENRICHED,
                "stage_entered_at": now_iso(),
            }
            if email_found and not lead.email:
                updates["email"] = email_found
                updates["email_verified"] = False  # Will verify before send

            try:
                await self.repo.update_lead(lead_id, updates)
            except Exception as e:
                if "UNIQUE constraint failed: leads.email" in str(e):
                    # Another lead already has this email — skip email, keep other updates
                    self.logger.warning(f"Email {email_found!r} already taken — saving enrichment without email")
                    updates.pop("email", None)
                    updates.pop("email_verified", None)
                    await self.repo.update_lead(lead_id, updates)
                else:
                    raise

            # Rich note
            perf_str = f"PageSpeed: {enrichment.pagespeed_mobile or 'N/A'}/100 mobile"
            cms_str = f"CMS: {enrichment.cms or 'unknown'}"
            ecom_str = "has e-commerce ✓" if enrichment.has_ecommerce else "no e-commerce ✗"
            note = (
                f"Enrichment complete ({completeness}% data).\n"
                f"Website: {'live ✓' if enrichment.website_live else 'unreachable ✗'} | "
                f"{perf_str} | {cms_str} | {ecom_str}\n"
                f"Pain signals: {', '.join(all_pain_tags) or 'none'}\n"
                f"Buying signals: {', '.join(all_buying_tags) or 'none'}\n"
                f"Claude notes: {claude_result.get('notes', '')}"
            )
            await self.add_note(lead_id, note, note_type="enrichment")

            await self.log_event("lead.enriched", lead_id, {
                "completeness": completeness,
                "pagespeed": enrichment.pagespeed_mobile,
                "cms": enrichment.cms,
                "pain_tags": all_pain_tags,
                "buying_tags": all_buying_tags,
                "email_found": bool(email_found),
            })

            self.logger.info(
                f"[green]Enriched[/green] {lead.display_name} | "
                f"score:{enrichment.pagespeed_mobile} | "
                f"cms:{enrichment.cms} | "
                f"pain:{all_pain_tags}"
            )

            # Trigger website audit (if a real domain was found)
            if domain and not domain.startswith("_nd_"):
                await self.enqueue(
                    agent_target="website_audit_agent",
                    task_type="audit_website",
                    lead_id=lead_id,
                    payload={"website_url": website_url},
                    priority=5
                )

            # Trigger ICP scoring
            await self.enqueue(
                agent_target="icp_qualification_agent",
                task_type="score_lead",
                lead_id=lead_id,
                payload={"company_id": lead.company_id},
                priority=4
            )

        except Exception as e:
            self.logger.error(f"Enrichment failed for {lead_id}: {e}", exc_info=True)
            await self.add_note(lead_id, f"Enrichment error: {e}", note_type="general")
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
