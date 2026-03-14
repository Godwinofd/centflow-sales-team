"""
Orchestrator Agent (Sales Manager)
------------------------------------
Mission: Central coordinator. Monitors the full pipeline, routes leads
to the correct agent, enforces rules, and escalates to humans.

Trigger: Runs on a schedule + triggered by events.
Output: Task assignments dispatched to all other agents.
"""
from datetime import datetime, timedelta
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import ORCHESTRATOR_SYSTEM, orchestrator_routing_prompt
from config.settings import settings
from config.value_assets import should_run_vag


class OrchestratorAgent(AgentBase):
    name = "orchestrator_agent"
    description = "Coordinates all agents and enforces pipeline rules"

    async def handle_task(self, task: Task):
        if task.task_type == "orchestrate_pipeline":
            await self._orchestrate_pipeline()
        elif task.task_type == "run_v2_intelligence":
            await self._run_v2_intelligence()
        elif task.task_type == "process_inbound":
            await self._process_inbound(task.payload or {})
        elif task.task_type == "human_approved":
            await self._handle_human_approval(task.lead_id, task.payload or {})
        elif task.task_type == "human_rejected":
            await self._handle_human_rejection(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown orchestrator task: {task.task_type}")

    async def _orchestrate_pipeline(self):
        """
        Full pipeline scan — evaluate every active lead and dispatch next action.
        Runs on schedule (every N minutes via main loop).
        """
        self.logger.info("Running pipeline orchestration cycle")
        pipeline_summary = await self.repo.get_pipeline_summary()

        # Process leads due for follow-up
        followup_leads = await self.repo.get_leads_due_for_followup()
        self.logger.info(f"Follow-up due: {len(followup_leads)} leads")
        for lead in followup_leads:
            if lead.locked_by:
                continue
            await self.enqueue(
                agent_target="follow_up_agent",
                task_type="check_followup",
                lead_id=lead.id,
                payload={"next_touch_number": (lead.sequence_touch_count or 0) + 1},
                priority=4
            )

        # Process leads needing human review — surface them
        review_leads = await self.repo.get_leads_needing_review()
        if review_leads:
            self.logger.warning(f"[yellow]{len(review_leads)} leads need human review[/yellow]")
            for lead in review_leads:
                self.logger.info(
                    f"  → Review: {lead.display_name} | {lead.stage} | {lead.human_review_reason}"
                )

        # Process leads in LEAD_FOUND with no enrichment
        found_leads = await self.repo.get_leads_by_stage(PipelineStage.LEAD_FOUND)
        for lead in found_leads:
            if lead.locked_by:
                continue
            await self.enqueue(
                agent_target="lead_enrichment_agent",
                task_type="enrich_lead",
                lead_id=lead.id,
                payload={"company_id": lead.company_id},
                priority=5
            )

        # Process leads in LEAD_ENRICHED — run redesign prediction then ICP scoring
        enriched_leads = await self.repo.get_leads_by_stage(PipelineStage.LEAD_ENRICHED)
        for lead in enriched_leads:
            if lead.locked_by:
                continue
            # Run redesign prediction first (fast signal scan)
            if not getattr(lead, "redesign_prediction_at", None):
                await self.enqueue(
                    agent_target="redesign_prediction_agent",
                    task_type="predict_redesign",
                    lead_id=lead.id,
                    payload={},
                    priority=4
                )
            elif lead.icp_score == 0:
                # Prediction done — now score
                await self.enqueue(
                    agent_target="icp_qualification_agent",
                    task_type="score_lead",
                    lead_id=lead.id,
                    payload={"company_id": lead.company_id},
                    priority=4
                )

        # Process QUALIFIED leads → generate value assets if eligible, then push to outreach
        qualified_leads = await self.repo.get_leads_by_stage(PipelineStage.QUALIFIED)
        for lead in qualified_leads:
            if lead.locked_by:
                continue
            # Auto-clear review flag when human approval is disabled
            if lead.human_review_required and not settings.HUMAN_APPROVAL_REQUIRED:
                await self.repo.update_lead(lead.id, {
                    "human_review_required": False,
                    "human_approved": True,
                })
                lead.human_review_required = False
            if lead.human_review_required:
                continue

            # Generate value assets for qualifying leads before outreach
            if should_run_vag(lead):
                has_assets = await self.repo.has_value_assets(lead.id)
                if not has_assets:
                    await self.enqueue(
                        agent_target="value_asset_generator_agent",
                        task_type="generate_value_assets",
                        lead_id=lead.id,
                        priority=3,
                    )
                    continue  # Come back next tick once assets are ready

            history = await self.repo.get_outreach_history(lead.id)
            if not history:
                # No outreach yet — generate it
                await self.enqueue(
                    agent_target="outreach_personalization_agent",
                    task_type="generate_outreach",
                    lead_id=lead.id,
                    payload={"touch_number": 1, "recommended_services": lead.recommended_services},
                    priority=3
                )
            else:
                # Check for draft messages that were never sent
                unsent_draft = next((m for m in history if m.status == "draft"), None)
                if unsent_draft and not settings.HUMAN_APPROVAL_REQUIRED:
                    import aiosqlite
                    async with aiosqlite.connect(self.repo.db_path) as db:
                        await db.execute(
                            "UPDATE outreach_messages SET status='approved' WHERE id=?",
                            (unsent_draft.id,)
                        )
                        await db.commit()
                    await self.enqueue(
                        agent_target="outreach_execution_agent",
                        task_type="send_outreach",
                        lead_id=lead.id,
                        payload={"message_id": unsent_draft.id},
                        priority=2
                    )
                    self.logger.info(f"Auto-approved draft and queued send for {lead.display_name}")

        # V2: Push unmatched high-score leads to offer matching
        try:
            high_intent = await self.repo.get_high_intent_leads(
                min_score=settings.HIGH_VALUE_ICP_SCORE
            )
            unmatched = [l for l in high_intent if not getattr(l, "offer_match_id", None)]
            for lead in unmatched[:5]:
                await self.enqueue(
                    agent_target="offer_matching_agent",
                    task_type="match_offer",
                    lead_id=lead.id,
                    priority=3,
                )
        except Exception:
            pass

        # Log orchestration event
        await self.log_event("orchestrator.cycle", payload={
            "pipeline_summary": pipeline_summary,
            "followup_due": len(followup_leads),
            "needs_review": len(review_leads)
        })

    async def _process_inbound(self, payload: dict):
        """
        Handle inbound lead (website form, referral, etc).
        Inbound leads skip the queue and get priority enrichment.
        """
        email = payload.get("email", "")
        name = payload.get("name", "")
        company = payload.get("company", "")
        message = payload.get("message", "")

        self.logger.info(f"Processing inbound lead: {name} <{email}> from {company}")

        # Check if already exists
        existing = await self.repo.get_lead_by_email(email) if email else None
        if existing:
            self.logger.info(f"Inbound lead already in CRM: {existing.id}")
            # Update with inbound context note
            await self.add_note(
                existing.id,
                f"INBOUND: Re-contacted via website form. Message: {message}",
                note_type="general"
            )
            # If they reached out and were cold — re-activate
            if existing.stage in [PipelineStage.CLOSED_LOST]:
                await self.repo.update_lead(existing.id, {
                    "stage": PipelineStage.RESPONDED,
                    "stage_entered_at": now_iso(),
                    "do_not_contact": False,
                })
                await self.enqueue(
                    agent_target="appointment_setter_agent",
                    task_type="set_appointment",
                    lead_id=existing.id,
                    payload={"reply_content": f"Inbound form: {message}", "is_inbound": True},
                    priority=1
                )
            return

        # Create new inbound lead with high priority
        from database.models import Lead, Company
        company_obj = Company(
            name=company,
            source="inbound_form"
        )
        await self.repo.upsert_company(company_obj)

        parts = name.strip().split(" ", 1)
        lead = Lead(
            company_id=company_obj.id,
            first_name=parts[0] if parts else name,
            last_name=parts[1] if len(parts) > 1 else None,
            full_name=name,
            email=email,
            stage=PipelineStage.LEAD_FOUND,
            stage_entered_at=now_iso(),
            source="inbound_form",
            priority="high"
        )
        await self.repo.create_lead(lead)
        await self.add_note(lead.id, f"INBOUND LEAD via form. Message: {message}", note_type="general")

        # Fast-track: enrich immediately at high priority
        await self.enqueue(
            agent_target="lead_enrichment_agent",
            task_type="enrich_lead",
            lead_id=lead.id,
            payload={"company_id": company_obj.id, "is_inbound": True},
            priority=1
        )

        await self.log_event("inbound.received", lead.id, {
            "email": email,
            "company": company,
            "message": message[:200]
        })

    async def _handle_human_approval(self, lead_id: str, payload: dict):
        """Process human approval of a lead action."""
        action = payload.get("action", "outreach")
        self.logger.info(f"Human APPROVED {action} for lead {lead_id}")

        await self.repo.update_lead(lead_id, {
            "human_review_required": False,
            "human_approved": True
        })

        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        if action == "outreach":
            # Find the draft message and approve it
            history = await self.repo.get_outreach_history(lead_id)
            draft = next((m for m in reversed(history) if m.status == "draft"), None)
            if draft:
                import aiosqlite
                async with aiosqlite.connect(self.repo.db_path) as db:
                    await db.execute(
                        "UPDATE outreach_messages SET status='approved' WHERE id=?",
                        (draft.id,)
                    )
                    await db.commit()
                await self.enqueue(
                    agent_target="outreach_execution_agent",
                    task_type="send_outreach",
                    lead_id=lead_id,
                    payload={"message_id": draft.id},
                    priority=2
                )

        await self.log_event("human.approved", lead_id, {"action": action})

    async def _run_v2_intelligence(self):
        """Trigger all v2 intelligence agents in the right order."""
        self.logger.info("Running V2 intelligence cycle...")

        await self.enqueue(
            agent_target="pipeline_intelligence_agent",
            task_type="run_intelligence_cycle",
            priority=7,
        )
        await self.enqueue(
            agent_target="sales_learning_agent",
            task_type="run_learning_cycle",
            priority=8,
        )
        await self.enqueue(
            agent_target="stale_lead_agent",
            task_type="scan_stale_leads",
            priority=7,
        )
        await self.log_event("orchestrator.v2_intelligence_triggered", payload={})

    async def _handle_human_rejection(self, lead_id: str, payload: dict):
        """Process human rejection — archive or adjust."""
        reason = payload.get("reason", "Human rejected")
        action = payload.get("action", "archive")

        self.logger.info(f"Human REJECTED lead {lead_id}: {reason}")

        if action == "archive":
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.DISQUALIFIED,
                "stage_entered_at": now_iso(),
                "human_review_required": False,
                "human_approved": False
            })
        elif action == "adjust":
            # Keep lead but clear review flag
            await self.repo.update_lead(lead_id, {
                "human_review_required": False,
                "human_approved": False
            })

        await self.add_note(lead_id, f"Human review: REJECTED. Reason: {reason}", note_type="general")
        await self.log_event("human.rejected", lead_id, {"reason": reason})
