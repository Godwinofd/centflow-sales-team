"""
Proposal Support Agent
-----------------------
Mission: Generate commercially sharp meeting prep briefs and post-meeting
         proposal outlines that turn discovery calls into closed deals.

Tasks handled:
  - prepare_meeting_brief: Pre-call brief for the sales team
  - generate_proposal_outline: Post-meeting proposal structure
  - send_proposal_followup: Follow-up after proposal is sent

Trigger rules:
  - prepare_meeting_brief: When meeting_booked stage is reached
  - generate_proposal_outline: When meeting outcome is "proposal_requested"
  - send_proposal_followup: 48h after proposal_sent with no response

Output stored in:
  - meetings.brief_content (enhanced)
  - notes table (meeting type)
  - proposals table
  - lead.meeting_prep_generated = True
"""
import aiosqlite
import json
from database.models import Task, Proposal, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import (
    PROPOSAL_SUPPORT_SYSTEM, meeting_prep_prompt, post_meeting_proposal_prompt
)
from config.settings import settings


class ProposalSupportAgent(AgentBase):
    name = "proposal_support_agent"
    description = "Generates meeting briefs and proposal outlines for sales calls"

    async def handle_task(self, task: Task):
        if task.task_type == "prepare_meeting_brief":
            await self._prepare_meeting_brief(task.lead_id, task.payload or {})
        elif task.task_type == "generate_proposal_outline":
            await self._generate_proposal_outline(task.lead_id, task.payload or {})
        elif task.task_type == "send_proposal_followup":
            await self._proposal_followup(task.lead_id, task.payload or {})
        elif task.task_type == "record_meeting_outcome":
            await self._record_meeting_outcome(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _prepare_meeting_brief(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        # Skip if brief already generated
        if getattr(lead, "meeting_prep_generated", False):
            self.logger.info(f"Meeting brief already generated for {lead_id}")
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        audit = await self.repo.get_latest_audit_for_lead(lead_id)
        offer_match = await self.repo.get_offer_match(lead_id)
        outreach_history = await self.repo.get_outreach_history(lead_id)

        audit_data = self._audit_summary(audit)
        history_context = [
            {"touch": m.touch_number, "subject": m.subject, "body": m.body[:200],
             "status": m.status, "replied": m.replied}
            for m in outreach_history
        ]

        lead_context = {
            "name": lead.display_name,
            "title": lead.title,
            "email": lead.email,
            "company": company_data.get("name", ""),
            "industry": company_data.get("industry", ""),
            "location": company_data.get("location", ""),
            "icp_score": lead.icp_score,
            "icp_tier": lead.icp_tier,
            "pain_point_tags": lead.pain_point_tags or [],
            "buying_signal_tags": lead.buying_signal_tags or [],
            "recommended_services": lead.recommended_services or [],
            "scoring_rationale": lead.scoring_rationale or "",
        }

        self.logger.info(f"Preparing meeting brief for {lead.display_name}")

        result = await self.call_claude_json(
            PROPOSAL_SUPPORT_SYSTEM,
            meeting_prep_prompt(lead_context, company_data, audit_data,
                                offer_match or {}, history_context),
            max_tokens=2500
        )

        brief_text = self._format_brief(result)

        # Update meeting record if one exists
        meetings = await self.repo.get_meetings_for_lead(lead_id)
        if meetings:
            latest_meeting = meetings[0]
            async with aiosqlite.connect(self.repo.db_path) as db:
                await db.execute(
                    "UPDATE meetings SET brief_generated=1, brief_content=? WHERE id=?",
                    (brief_text, latest_meeting.id)
                )
                await db.commit()

        await self.add_note(lead_id, brief_text, note_type="meeting")
        await self.repo.update_lead(lead_id, {"meeting_prep_generated": True})

        await self.log_event("meeting.prep_generated", lead_id, {
            "services_to_pitch": result.get("recommended_services", []),
            "price_range": result.get("price_range_estimate", ""),
            "call_goal": result.get("call_goal", ""),
        })

        self.logger.info(f"[green]Meeting brief ready[/green] for {lead.display_name}")

    def _format_brief(self, result: dict) -> str:
        lines = [
            f"=== MEETING BRIEF: {result.get('brief_headline', '')} ===\n",
            f"COMPANY: {result.get('company_snapshot', '')}",
            f"CONTACT: {result.get('contact_snapshot', '')}",
            f"\nWHAT'S BROKEN:",
        ]
        for item in result.get("what_we_know_is_broken", []):
            lines.append(f"  • {item}")
        lines.append(f"\nCENTFLOW FIT: {result.get('centflow_fit_summary', '')}")
        lines.append(f"SERVICES: {', '.join(result.get('recommended_services', []))}")
        lines.append(f"ESTIMATED VALUE: {result.get('price_range_estimate', 'TBD')}")
        lines.append(f"\nDISCOVERY QUESTIONS:")
        for q in result.get("discovery_questions", []):
            lines.append(f"  → {q}")
        lines.append(f"\nLISTEN FOR:")
        for t in result.get("things_to_listen_for", []):
            lines.append(f"  ⚡ {t}")
        lines.append(f"\nLIKELY OBJECTIONS:")
        for obj in result.get("likely_objections", []):
            if isinstance(obj, dict):
                lines.append(f"  Q: {obj.get('objection', '')} → {obj.get('response', '')}")
        lines.append(f"\nOUTREACH RECAP: {result.get('outreach_recap', '')}")
        lines.append(f"\nCALL GOAL: {result.get('call_goal', '')}")
        lines.append(f"\nOPENING TALK TRACK: {result.get('talk_track', '')}")
        return "\n".join(lines)

    async def _generate_proposal_outline(self, lead_id: str, payload: dict):
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        offer_match = await self.repo.get_offer_match(lead_id)
        meeting_notes = payload.get("meeting_notes", "No detailed notes captured.")

        lead_context = {
            "name": lead.display_name,
            "title": lead.title,
            "company": company_data.get("name", ""),
            "industry": company_data.get("industry", ""),
            "location": company_data.get("location", ""),
            "icp_score": lead.icp_score,
            "recommended_services": lead.recommended_services or [],
        }

        self.logger.info(f"Generating proposal outline for {lead.display_name}")

        result = await self.call_claude_json(
            PROPOSAL_SUPPORT_SYSTEM,
            post_meeting_proposal_prompt(lead_context, company_data, meeting_notes,
                                         offer_match or {}),
            max_tokens=2500
        )

        # Create proposal record
        inv = result.get("investment", {})
        try:
            total_val = float(str(inv.get("total_3_month", "0")).replace("£", "")
                              .replace(",", "").split("–")[0].strip() or 0)
        except (ValueError, TypeError):
            total_val = None

        proposal = Proposal(
            lead_id=lead_id,
            services=result.get("proposed_solution", {}).get("supporting_services",
                                                              lead.recommended_services or []),
            total_value=total_val,
            status="draft",
        )
        await self.repo.save_proposal(proposal)

        # Store as note
        proposal_text = json.dumps(result, indent=2)
        await self.add_note(
            lead_id,
            f"PROPOSAL OUTLINE\n{result.get('proposal_title', '')}\n\n"
            f"Executive Summary: {result.get('executive_summary', '')}\n\n"
            f"Investment: {result.get('investment', {})}\n\n"
            f"Next Steps: {result.get('next_steps', [])}",
            note_type="general"
        )

        await self.repo.update_lead(lead_id, {
            "stage": PipelineStage.PROPOSAL_SENT,
            "stage_entered_at": now_iso(),
        })

        await self.log_event("proposal.drafted", lead_id, {
            "proposal_id": proposal.id,
            "total_value": total_val,
            "services": result.get("proposed_solution", {}).get("supporting_services", []),
        })

        self.logger.info(
            f"[green]Proposal outlined[/green] for {lead.display_name} | "
            f"value: {total_val}"
        )

    async def _proposal_followup(self, lead_id: str, payload: dict):
        """Send a follow-up email 48h after proposal sent with no response."""
        lead = await self.repo.get_lead(lead_id)
        if not lead or lead.stage != PipelineStage.PROPOSAL_SENT:
            return

        offer_match = await self.repo.get_offer_match(lead_id)
        roi = offer_match.get("roi_narrative", "") if offer_match else ""
        urgency = offer_match.get("urgency_trigger", "") if offer_match else ""

        from database.models import OutreachMessage
        body = (
            f"Hi {lead.first_name or 'there'},\n\n"
            f"Just following up on the proposal I sent over. "
            f"{roi or 'The numbers should speak for themselves.'}\n\n"
            f"{urgency or 'Happy to jump on a quick call to walk through any questions.'}\n\n"
            f"What's the best time to connect this week?\n\nBest,\nCentflow"
        )
        msg = OutreachMessage(
            lead_id=lead_id,
            touch_number=(lead.sequence_touch_count or 0) + 1,
            channel="email",
            subject="Quick follow-up on the proposal",
            body=body,
            status="approved" if not settings.HUMAN_APPROVAL_REQUIRED else "draft",
            agent_generated=self.name,
        )
        await self.repo.save_outreach_message(msg)

        if not settings.HUMAN_APPROVAL_REQUIRED:
            await self.enqueue(
                agent_target="outreach_execution_agent",
                task_type="send_outreach",
                lead_id=lead_id,
                payload={"message_id": msg.id},
                priority=2,
            )

        await self.log_event("proposal.followup_sent", lead_id, {"message_id": msg.id})

    async def _record_meeting_outcome(self, lead_id: str, payload: dict):
        """Record the outcome of a completed meeting and trigger proposal if needed."""
        outcome = payload.get("outcome", "")
        meeting_id = payload.get("meeting_id", "")
        services_pitched = payload.get("services_pitched", [])
        meeting_notes = payload.get("notes", "")
        lost_reason = payload.get("lost_reason")
        won_value = payload.get("won_value")

        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        company_data = await self._get_company_data(lead.company_id) if lead.company_id else {}
        industry = company_data.get("industry", "")

        await self.repo.save_meeting_outcome(
            meeting_id=meeting_id,
            lead_id=lead_id,
            industry=industry,
            services_pitched=services_pitched,
            outcome=outcome,
            lost_reason=lost_reason,
            won_value=won_value,
            notes=meeting_notes,
        )

        # Update segment performance
        if services_pitched:
            country = company_data.get("country", "UK")
            await self.repo.upsert_segment_performance(
                industry=industry,
                service=services_pitched[0],
                country=country,
                meetings_booked=1,
            )
            if outcome in ("closed_won",):
                await self.repo.upsert_segment_performance(
                    industry=industry,
                    service=services_pitched[0],
                    country=country,
                    closed_won=1,
                )

        # Route based on outcome
        if outcome == "proposal_requested":
            await self.enqueue(
                agent_target="proposal_support_agent",
                task_type="generate_proposal_outline",
                lead_id=lead_id,
                payload={"meeting_notes": meeting_notes, "meeting_id": meeting_id},
                priority=2,
            )
        elif outcome == "closed_won":
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.CLOSED_WON,
                "stage_entered_at": now_iso(),
            })
            await self.log_event("deal.closed_won", lead_id, {
                "value": won_value, "services": services_pitched
            })
        elif outcome == "closed_lost":
            await self.repo.update_lead(lead_id, {
                "stage": PipelineStage.CLOSED_LOST,
                "stage_entered_at": now_iso(),
            })
        elif outcome == "follow_up":
            follow_up_date = payload.get("follow_up_date")
            await self.repo.update_lead(lead_id, {
                "next_contact_date": follow_up_date,
                "next_action_type": "meeting_followup",
            })

        await self.add_note(
            lead_id,
            f"Meeting outcome: {outcome}. "
            f"Services pitched: {', '.join(services_pitched)}. "
            f"{'Lost reason: ' + lost_reason if lost_reason else ''}"
            f"{' Won value: £' + str(won_value) if won_value else ''}",
            note_type="meeting"
        )

        self.logger.info(
            f"Meeting outcome recorded: {lead.display_name} → {outcome}"
        )

    def _audit_summary(self, audit) -> dict:
        if not audit:
            return {}
        return {
            "quality_score": audit.quality_score,
            "opportunity_score": audit.opportunity_score,
            "service_angles": audit.service_angles,
            "priority_issues": (audit.priority_issues or [])[:3],
            "outreach_hooks": (audit.outreach_hooks or [])[:2],
            "page_speed_signal": audit.page_speed_signal,
            "seo_signal": audit.seo_signal,
            "design_assessment": audit.design_assessment,
            "opportunity_narrative": audit.opportunity_narrative,
        }

    async def _get_company_data(self, company_id: str) -> dict:
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM companies WHERE id=?", (company_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else {}
