"""
CRM Manager Agent
-----------------
Mission: Maintain pipeline health, surface stale leads, and generate daily digest.

Trigger: Daily cron at 6:00 AM + event-driven dedup checks.
Output: Daily digest, stale lead alerts, data quality report.
"""
from datetime import datetime, timedelta
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import CRM_MANAGER_SYSTEM, crm_daily_digest_prompt


# Stage SLAs (max hours before a lead should move forward)
STAGE_SLAS = {
    PipelineStage.LEAD_FOUND: 24,
    PipelineStage.LEAD_ENRICHED: 24,
    PipelineStage.QUALIFIED: 48,
    PipelineStage.CONTACTED: 168,  # 7 days (follow-up sequence)
    PipelineStage.RESPONDED: 24,
    PipelineStage.MEETING_BOOKED: 72,
    PipelineStage.PROPOSAL_SENT: 336,  # 14 days
}


class CRMManagerAgent(AgentBase):
    name = "crm_manager_agent"
    description = "Monitors pipeline health and generates daily digest"

    async def handle_task(self, task: Task):
        if task.task_type == "daily_digest":
            await self._generate_daily_digest()
        elif task.task_type == "check_stale_leads":
            await self._check_stale_leads()
        elif task.task_type == "data_quality_check":
            await self._data_quality_check()
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _generate_daily_digest(self):
        self.logger.info("Generating daily pipeline digest")

        pipeline_summary = await self.repo.get_pipeline_summary()
        stats = await self.repo.get_outreach_stats(days=7)
        stale_leads = await self._find_stale_leads()

        stale_data = [
            {
                "name": lead.display_name,
                "company": lead.company_id,
                "stage": lead.stage,
                "stage_entered_at": lead.stage_entered_at,
                "days_in_stage": self._days_in_stage(lead.stage_entered_at)
            }
            for lead in stale_leads[:10]  # Top 10 stale
        ]

        result = await self.call_claude_json(
            CRM_MANAGER_SYSTEM,
            crm_daily_digest_prompt(pipeline_summary, stale_data, stats),
            max_tokens=1500
        )

        digest_text = result.get("digest_text", "Pipeline digest unavailable")
        health = result.get("pipeline_health", "amber")
        health_emoji = {"green": "✅", "amber": "⚠️", "red": "🔴"}.get(health, "⚠️")

        # Print to console (in production, send to Slack)
        from rich.panel import Panel
        from core.logger import console
        console.print(Panel(
            f"[bold]{health_emoji} CENTFLOW DAILY SALES DIGEST[/bold]\n\n{digest_text}",
            title="📊 Pipeline Report",
            border_style="cyan"
        ))

        await self.log_event("crm.daily_digest", payload={
            "pipeline_health": health,
            "headline": result.get("headline"),
            "pipeline_summary": pipeline_summary,
            "stats": stats
        })

        # Alert on stale leads
        if stale_leads:
            self.logger.warning(f"{len(stale_leads)} stale leads detected")
            for lead in stale_leads[:5]:
                await self.log_event("lead.stale", lead.id, {
                    "stage": lead.stage,
                    "days_in_stage": self._days_in_stage(lead.stage_entered_at)
                })

    async def _check_stale_leads(self):
        stale_leads = await self._find_stale_leads()
        self.logger.info(f"Found {len(stale_leads)} stale leads")
        for lead in stale_leads:
            days = self._days_in_stage(lead.stage_entered_at)
            self.logger.warning(f"Stale: {lead.display_name} | {lead.stage} | {days:.0f} days")

    async def _find_stale_leads(self):
        all_leads = await self.repo.get_all_leads()
        stale = []
        now = datetime.utcnow()
        for lead in all_leads:
            if lead.stage in [PipelineStage.CLOSED_WON, PipelineStage.CLOSED_LOST,
                               PipelineStage.DISQUALIFIED]:
                continue
            sla_hours = STAGE_SLAS.get(lead.stage)
            if not sla_hours:
                continue
            if lead.stage_entered_at:
                try:
                    entered = datetime.fromisoformat(lead.stage_entered_at.replace("Z", "+00:00").replace("+00:00", ""))
                    hours_in_stage = (now - entered).total_seconds() / 3600
                    if hours_in_stage > sla_hours:
                        stale.append(lead)
                except Exception:
                    pass
        return stale

    async def _data_quality_check(self):
        all_leads = await self.repo.get_all_leads()
        issues = []
        for lead in all_leads:
            if not lead.email and not lead.linkedin_url:
                issues.append(f"{lead.display_name}: no email or LinkedIn")
            if not lead.company_id:
                issues.append(f"{lead.display_name}: no company linked")
        if issues:
            self.logger.warning(f"Data quality issues: {len(issues)}")
            for issue in issues[:10]:
                self.logger.warning(f"  · {issue}")
        else:
            self.logger.info("Data quality check passed")

    def _days_in_stage(self, stage_entered_at: str) -> float:
        if not stage_entered_at:
            return 0
        try:
            entered = datetime.fromisoformat(stage_entered_at.replace("Z", "+00:00").replace("+00:00", ""))
            return (datetime.utcnow() - entered).total_seconds() / 86400
        except Exception:
            return 0
