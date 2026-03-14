"""
Autonomous campaign runner — runs until 50 emails sent or error.
"""
import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from database.repository import Repository
from agents.lead_sourcing_agent import LeadSourcingAgent
from agents.lead_enrichment_agent import LeadEnrichmentAgent
from agents.website_audit_agent import WebsiteAuditAgent
from agents.icp_qualification_agent import ICPQualificationAgent
from agents.offer_matching_agent import OfferMatchingAgent
from agents.redesign_prediction_agent import RedesignPredictionAgent
from agents.value_asset_generator_agent import ValueAssetGeneratorAgent
from config.value_assets import should_run_vag
from agents.outreach_personalization_agent import OutreachPersonalizationAgent
from agents.outreach_execution_agent import OutreachExecutionAgent
from agents.orchestrator_agent import OrchestratorAgent
from database.models import Task, new_id, now_iso
import aiosqlite

TARGET_SENT = 50

CAMPAIGNS = [
    {"target_industry": "solicitors",   "target_location": "Liverpool",    "leads_target": 10},
    {"target_industry": "dental",       "target_location": "Glasgow",      "leads_target": 10},
    {"target_industry": "estate agents","target_location": "London",       "leads_target": 10},
    {"target_industry": "solicitors",   "target_location": "Edinburgh",    "leads_target": 10},
    {"target_industry": "dental",       "target_location": "Belfast",      "leads_target": 10},
    {"target_industry": "solicitors",   "target_location": "Cardiff",      "leads_target": 10},
    {"target_industry": "dental",       "target_location": "Bristol",      "leads_target": 10},
    {"target_industry": "estate agents","target_location": "Manchester",   "leads_target": 10},
    {"target_industry": "solicitors",   "target_location": "Dublin, Ireland","leads_target": 10},
    {"target_industry": "dental",       "target_location": "Birmingham",   "leads_target": 10},
]

async def get_sent_count(db_path):
    async with aiosqlite.connect(db_path) as db:
        async with db.execute("SELECT COUNT(*) FROM outreach_messages WHERE status='sent'") as cur:
            row = await cur.fetchone()
            return row[0]

async def run_campaign(repo, campaign):
    """Run full pipeline for one campaign: source → enrich → score → outreach."""
    from integrations.scraper import LeadSourcer, ProspectData
    from core.guardrails import GuardrailsEngine, normalize_domain, normalize_email
    from database.models import Lead, Company, PipelineStage
    import hashlib

    print(f"\n{'='*60}")
    print(f"CAMPAIGN: {campaign['target_industry'].upper()} in {campaign['target_location']}")
    print(f"{'='*60}")

    sourcer = LeadSourcer()
    guards = GuardrailsEngine(repo.db_path)

    # Source
    prospects = await sourcer.source_leads(campaign)
    print(f"Sourced {len(prospects)} prospects")

    added = 0
    lead_ids = []

    for prospect in prospects:
        domain = normalize_domain(prospect.domain or "")
        email = normalize_email(prospect.contact_email or "")

        guard = await guards.check_lead(email=email, domain=domain,
                                         company_name=prospect.company_name,
                                         industry=prospect.industry)
        if not guard.allowed:
            continue

        stored_domain = domain
        if not stored_domain:
            slug = hashlib.md5(f"{prospect.company_name}:{prospect.location}".lower().encode()).hexdigest()[:12]
            stored_domain = f"_nd_{slug}"

        company = Company(
            name=prospect.company_name, domain=stored_domain,
            industry=prospect.industry, employee_count=prospect.employee_count,
            location=prospect.location, country=prospect.country or "UK",
            website_url=prospect.website_url, source=prospect.source,
        )
        await repo.upsert_company(company)
        existing = await repo.get_company_by_domain(stored_domain)
        if existing and existing.id != company.id:
            company = existing

        lead = Lead(
            company_id=company.id,
            first_name=prospect.contact_first_name,
            last_name=prospect.contact_last_name,
            full_name=prospect.full_contact_name or prospect.company_name,
            title=prospect.contact_title,
            email=email or None,
            stage=PipelineStage.LEAD_FOUND,
            stage_entered_at=now_iso(),
            source=prospect.source,
            priority="medium",
        )
        await repo.create_lead(lead)
        lead_ids.append(lead.id)
        added += 1

    print(f"Added {added} leads to CRM")

    # Enrich
    enricher_agent = LeadEnrichmentAgent(repo)
    for lead_id in lead_ids:
        try:
            t = Task(id=new_id(), agent_target="lead_enrichment_agent",
                     task_type="enrich_lead", lead_id=lead_id,
                     payload={}, status="pending", priority=5,
                     created_at=now_iso(), updated_at=now_iso())
            await enricher_agent.handle_task(t)
        except Exception as e:
            print(f"  Enrich error: {e}")

    # Website Audit (runs after enrichment, before scoring — feeds hooks into outreach)
    audit_agent = WebsiteAuditAgent(repo)
    for lead_id in lead_ids:
        try:
            lead = await repo.get_lead(lead_id)
            if not lead or not lead.company_id:
                continue
            t = Task(id=new_id(), agent_target="website_audit_agent",
                     task_type="audit_website", lead_id=lead_id,
                     payload={}, status="pending", priority=5,
                     created_at=now_iso(), updated_at=now_iso())
            await audit_agent.handle_task(t)
        except Exception as e:
            print(f"  Audit error: {e}")

    # Redesign prediction (runs after audit, before ICP — enriches pain_signals score)
    redesign_agent = RedesignPredictionAgent(repo)
    for lead_id in lead_ids:
        try:
            t = Task(id=new_id(), agent_target="redesign_prediction_agent",
                     task_type="predict_redesign", lead_id=lead_id,
                     payload={}, status="pending", priority=4,
                     created_at=now_iso())
            await redesign_agent.handle_task(t)
        except Exception as e:
            print(f"  Redesign prediction error: {e}")

    # Score
    icp_agent = ICPQualificationAgent(repo)
    for lead_id in lead_ids:
        try:
            t = Task(id=new_id(), agent_target="icp_qualification_agent",
                     task_type="score_lead", lead_id=lead_id,
                     payload={}, status="pending", priority=4,
                     created_at=now_iso(), updated_at=now_iso())
            await icp_agent.handle_task(t)
        except Exception as e:
            print(f"  Score error: {e}")

    # Offer matching (maps lead → service pitch + ROI framing)
    offer_agent = OfferMatchingAgent(repo)
    for lead_id in lead_ids:
        try:
            lead = await repo.get_lead(lead_id)
            if not lead or lead.stage not in ("qualified",):
                continue
            t = Task(id=new_id(), agent_target="offer_matching_agent",
                     task_type="match_offer", lead_id=lead_id,
                     payload={}, status="pending", priority=4,
                     created_at=now_iso(), updated_at=now_iso())
            await offer_agent.handle_task(t)
        except Exception as e:
            print(f"  Offer match error: {e}")

    # Value Asset Generation (eligible leads only — tier_1/tier_2, redesign≥60, opp≥65)
    vag_agent = ValueAssetGeneratorAgent(repo)
    for lead_id in lead_ids:
        try:
            lead = await repo.get_lead(lead_id)
            if not lead or not should_run_vag(lead):
                continue
            t = Task(id=new_id(), agent_target="value_asset_generator_agent",
                     task_type="generate_value_assets", lead_id=lead_id,
                     payload={}, status="pending", priority=3,
                     created_at=now_iso())
            await vag_agent.handle_task(t)
        except Exception as e:
            print(f"  VAG error for {lead_id}: {e}")

    # Personalize + send
    outreach_agent = OutreachPersonalizationAgent(repo)
    exec_agent = OutreachExecutionAgent(repo)

    for lead_id in lead_ids:
        try:
            lead = await repo.get_lead(lead_id)
            if not lead or lead.stage not in (PipelineStage.QUALIFIED,):
                continue
            if not lead.email:
                continue

            # Generate outreach
            t = Task(id=new_id(), agent_target="outreach_personalization_agent",
                     task_type="generate_outreach", lead_id=lead_id,
                     payload={"touch_number": 1,
                              "recommended_services": lead.recommended_services or []},
                     status="pending", priority=3,
                     created_at=now_iso(), updated_at=now_iso())
            await outreach_agent.handle_task(t)

            # Find the draft message and send it
            history = await repo.get_outreach_history(lead_id)
            draft = next((m for m in history if m.status in ("draft", "approved")), None)
            if draft:
                async with aiosqlite.connect(repo.db_path) as db:
                    await db.execute("UPDATE outreach_messages SET status='approved' WHERE id=?",
                                     (draft.id,))
                    await db.commit()

                t2 = Task(id=new_id(), agent_target="outreach_execution_agent",
                          task_type="send_outreach", lead_id=lead_id,
                          payload={"message_id": draft.id},
                          status="pending", priority=2,
                          created_at=now_iso(), updated_at=now_iso())
                await exec_agent.handle_task(t2)

        except Exception as e:
            print(f"  Outreach error for {lead_id}: {e}")

async def main():
    repo = Repository()
    await repo.init_db()

    sent = await get_sent_count(repo.db_path)
    print(f"Starting — emails already sent: {sent} / target: {TARGET_SENT}")

    for i, campaign in enumerate(CAMPAIGNS):
        sent = await get_sent_count(repo.db_path)
        if sent >= TARGET_SENT:
            print(f"\n✓ Target reached! {sent} emails sent.")
            break

        print(f"\n[Campaign {i+1}/{len(CAMPAIGNS)}] Sent so far: {sent}")
        try:
            await run_campaign(repo, campaign)
        except Exception as e:
            print(f"Campaign failed: {e}")
            continue

        sent = await get_sent_count(repo.db_path)
        print(f"  → Sent after campaign: {sent}")

    sent = await get_sent_count(repo.db_path)
    print(f"\n{'='*60}")
    print(f"FINAL: {sent} emails sent out of {TARGET_SENT} target")
    print(f"{'='*60}")

if __name__ == "__main__":
    asyncio.run(main())
