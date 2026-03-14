"""
Outbound workflow — orchestrates the full outbound lead pipeline
from prospecting → enrichment → scoring → outreach → follow-up.

Can be triggered manually or on a schedule.
"""
import asyncio
from database.repository import Repository
from database.models import Task
from core.logger import get_logger

logger = get_logger("outbound_workflow")


async def run_outbound_workflow(
    repo: Repository,
    campaign: dict,
    auto_send: bool = False
):
    """
    Full outbound pipeline:
    1. Source leads
    2. Enrich all leads
    3. Score all leads
    4. Generate outreach for Tier 1
    5. Execute (if auto_send=True) or queue for human review
    """
    from agents.lead_sourcing_agent import LeadSourcingAgent
    from agents.lead_enrichment_agent import LeadEnrichmentAgent
    from agents.icp_qualification_agent import ICPQualificationAgent
    from agents.outreach_personalization_agent import OutreachPersonalizationAgent
    from agents.outreach_execution_agent import OutreachExecutionAgent

    logger.info(f"Starting outbound workflow: {campaign.get('name')}")

    # Step 1: Source
    sourcer = LeadSourcingAgent(repo)
    task = Task(
        task_type="source_leads",
        agent_target="lead_sourcing_agent",
        payload=campaign
    )
    await repo.enqueue_task(task)
    await sourcer.process_next_task()

    # Step 2: Enrich
    enricher = LeadEnrichmentAgent(repo)
    while await enricher.process_next_task():
        pass

    # Step 3: Score
    scorer = ICPQualificationAgent(repo)
    while await scorer.process_next_task():
        pass

    # Step 4: Personalize
    personalizer = OutreachPersonalizationAgent(repo)
    while await personalizer.process_next_task():
        pass

    # Step 5: Execute (if auto_send)
    if auto_send:
        executor = OutreachExecutionAgent(repo)
        while await executor.process_next_task():
            pass
        logger.info("Outbound workflow complete — messages sent")
    else:
        logger.info("Outbound workflow complete — messages queued for human review")

    return await repo.get_pipeline_summary()


async def run_followup_cycle(repo: Repository):
    """Run one full follow-up cycle for all due leads."""
    from agents.follow_up_agent import FollowUpAgent
    from agents.outreach_execution_agent import OutreachExecutionAgent

    agent = FollowUpAgent(repo)
    leads_due = await repo.get_leads_due_for_followup()
    logger.info(f"Follow-up cycle: {len(leads_due)} leads due")

    for lead in leads_due:
        task = Task(
            task_type="check_followup",
            agent_target="follow_up_agent",
            lead_id=lead.id,
            payload={"next_touch_number": (lead.sequence_touch_count or 0) + 1}
        )
        await repo.enqueue_task(task)

    while await agent.process_next_task():
        pass

    executor = OutreachExecutionAgent(repo)
    while await executor.process_next_task():
        pass
