"""
Lead Sourcing Agent (REAL)
--------------------------
Sources leads from:
  - Apollo.io (if API key configured)
  - Google Search + website scraping
  - Companies House (UK free API)
  - Claude AI (fills gaps when no API keys available)

All results go through dedup guardrails before CRM write.
"""
from database.models import Lead, Company, Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from core.guardrails import GuardrailsEngine, normalize_domain, normalize_email
from integrations.scraper import LeadSourcer, ProspectData
from prompts.prompts import LEAD_SOURCING_SYSTEM, lead_sourcing_prompt


class LeadSourcingAgent(AgentBase):
    name = "lead_sourcing_agent"
    description = "Sources leads from Apollo, Google, Companies House, and AI generation"

    def __init__(self, repo):
        super().__init__(repo)
        self.sourcer = LeadSourcer()
        self.guards = GuardrailsEngine(repo.db_path)

    async def handle_task(self, task: Task):
        if task.task_type == "source_leads":
            await self._source_leads(task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _source_leads(self, campaign: dict):
        leads_target = campaign.get("leads_target", 10)
        self.logger.info(
            f"[bold]Sourcing {leads_target} leads[/bold] | "
            f"industry:{campaign.get('target_industry')} | "
            f"location:{campaign.get('target_location')}"
        )
        await self.log_event("lead_sourcing.started", payload={"campaign": campaign})

        # Source leads from real data only (Apollo / OSM / Companies House)
        prospects = await self.sourcer.source_leads(campaign)
        if len(prospects) < leads_target:
            self.logger.info(
                f"Real sources returned {len(prospects)} of {leads_target} target — "
                f"proceeding with real data only (no synthetic generation)"
            )

        added = skipped = failed = 0

        for prospect in prospects:
            try:
                result = await self._process_prospect(prospect, campaign)
                if result == "added":
                    added += 1
                elif result == "skipped":
                    skipped += 1
            except Exception as e:
                self.logger.error(f"Failed to process prospect {prospect.company_name}: {e}")
                failed += 1

        summary = f"Sourcing complete: {added} added | {skipped} skipped | {failed} failed"
        self.logger.info(f"[green]{summary}[/green]")
        await self.log_event("lead_sourcing.completed", payload={
            "added": added, "skipped": skipped, "failed": failed,
            "campaign": campaign.get("name")
        })

    async def _process_prospect(self, prospect: ProspectData, campaign: dict) -> str:
        """Validate, dedup, and write a single prospect to CRM."""
        import hashlib
        domain = normalize_domain(prospect.domain or "")
        email = normalize_email(prospect.contact_email or "")

        # If no domain, generate a deterministic placeholder so ON CONFLICT(domain)
        # doesn't merge all no-domain companies into one row in the DB.
        # Prefix with "_nd_" so these are never used for outreach directly.
        stored_domain = domain
        if not stored_domain:
            slug = hashlib.md5(
                f"{prospect.company_name}:{prospect.location}".lower().encode()
            ).hexdigest()[:12]
            stored_domain = f"_nd_{slug}"

        # GUARDRAIL: Full pre-check (use real domain, not placeholder)
        guard = await self.guards.check_lead(
            email=email,
            domain=domain,  # real domain or empty — not the _nd_ placeholder
            company_name=prospect.company_name,
            industry=prospect.industry
        )
        if not guard.allowed:
            self.logger.debug(f"Blocked: {prospect.company_name} — {guard}")
            return "skipped"

        # Fuzzy duplicate check
        if prospect.full_contact_name and domain:
            fuzzy = await self.guards.check_fuzzy_duplicate(prospect.full_contact_name, domain)
            if not fuzzy.allowed:
                self.logger.debug(f"Fuzzy dupe: {prospect.company_name} — {fuzzy}")
                return "skipped"

        # Create company
        company = Company(
            name=prospect.company_name,
            domain=stored_domain,
            industry=prospect.industry,
            employee_count=prospect.employee_count,
            revenue_estimate=prospect.revenue_estimate,
            location=prospect.location,
            country=prospect.country or "UK",
            website_url=prospect.website_url,
            linkedin_url=prospect.linkedin_url,
            description=prospect.description,
            source=prospect.source,
        )
        await self.repo.upsert_company(company)

        # Re-fetch to get the actual stored id in case of upsert conflict.
        existing = await self.repo.get_company_by_domain(stored_domain)
        if existing and existing.id != company.id:
            company = existing  # use the real DB id

        # Create lead
        lead = Lead(
            company_id=company.id,
            first_name=prospect.contact_first_name,
            last_name=prospect.contact_last_name,
            full_name=prospect.full_contact_name or prospect.company_name,
            title=prospect.contact_title,
            email=email or None,
            linkedin_url=prospect.contact_linkedin,
            stage=PipelineStage.LEAD_FOUND,
            stage_entered_at=now_iso(),
            source=prospect.source,
            priority="medium",
        )
        await self.repo.create_lead(lead)

        await self.add_note(
            lead.id,
            f"Sourced via {prospect.source}. "
            f"Company: {company.name} | Industry: {company.industry} | "
            f"Confidence: {prospect.confidence:.0%}",
            note_type="enrichment"
        )

        # Trigger enrichment
        await self.enqueue(
            agent_target="lead_enrichment_agent",
            task_type="enrich_lead",
            lead_id=lead.id,
            payload={"company_id": company.id, "website_url": company.website_url},
            priority=5
        )

        await self.log_event("lead.created", lead.id, {
            "company": company.name,
            "source": lead.source,
            "domain": domain
        })
        return "added"

    async def _generate_with_claude(self, campaign: dict, count: int) -> list:
        """Fall back to Claude generation when APIs aren't available."""
        try:
            campaign_with_count = {**campaign, "leads_target": count}
            result = await self.call_claude_json(
                LEAD_SOURCING_SYSTEM,
                lead_sourcing_prompt(campaign_with_count),
                max_tokens=4000
            )
            prospects = []
            for d in result.get("leads", []):
                p = ProspectData(
                    company_name=d.get("company_name", ""),
                    domain=normalize_domain(d.get("domain", "")),
                    website_url=d.get("website_url", ""),
                    industry=d.get("industry", ""),
                    employee_count=d.get("employee_count", ""),
                    revenue_estimate=d.get("revenue_estimate", ""),
                    location=d.get("location", ""),
                    country=d.get("country", "UK"),
                    description=d.get("description", ""),
                    linkedin_url=d.get("linkedin_url", ""),
                    contact_first_name=d.get("contact_first_name", ""),
                    contact_last_name=d.get("contact_last_name", ""),
                    contact_title=d.get("contact_title", ""),
                    contact_email=d.get("contact_email", ""),
                    contact_linkedin=d.get("contact_linkedin", ""),
                    source="claude_generated",
                    confidence=0.5,
                )
                prospects.append(p)
            return prospects
        except Exception as e:
            self.logger.error(f"Claude generation failed: {e}")
            return []
