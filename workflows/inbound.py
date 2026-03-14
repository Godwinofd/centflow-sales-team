"""
Inbound workflow — handles leads coming through the website form,
referrals, or any other inbound channel.

Inbound leads get priority treatment:
- Fast-tracked enrichment
- Skip cold outreach sequence
- Go straight to appointment setting
"""
from database.repository import Repository
from database.models import Task
from core.logger import get_logger

logger = get_logger("inbound_workflow")


async def handle_inbound_lead(repo: Repository, lead_data: dict):
    """
    Process an inbound lead:
    1. Create record via Orchestrator
    2. Enrich at high priority
    3. Score
    4. Route to appointment setter directly
    """
    from agents.orchestrator_agent import OrchestratorAgent
    from agents.lead_enrichment_agent import LeadEnrichmentAgent
    from agents.icp_qualification_agent import ICPQualificationAgent
    from agents.appointment_setter_agent import AppointmentSetterAgent

    logger.info(f"Inbound lead: {lead_data.get('name')} <{lead_data.get('email')}>")

    # Create via orchestrator
    orchestrator = OrchestratorAgent(repo)
    await orchestrator._process_inbound(lead_data)

    # Fast-track enrichment
    enricher = LeadEnrichmentAgent(repo)
    while await enricher.process_next_task():
        pass

    # Score
    scorer = ICPQualificationAgent(repo)
    while await scorer.process_next_task():
        pass

    # Find the lead and route to appointment setter
    lead = await repo.get_lead_by_email(lead_data.get("email", ""))
    if lead:
        task = Task(
            task_type="set_appointment",
            agent_target="appointment_setter_agent",
            lead_id=lead.id,
            payload={
                "reply_content": lead_data.get("message", "Interested via website form"),
                "is_inbound": True
            }
        )
        await repo.enqueue_task(task)

        setter = AppointmentSetterAgent(repo)
        await setter.process_next_task()

        logger.info(f"Inbound lead {lead.id} processed and appointment initiated")
        return lead

    return None
