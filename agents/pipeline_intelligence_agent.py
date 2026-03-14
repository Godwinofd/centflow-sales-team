"""
Pipeline Intelligence Agent
-----------------------------
Mission: Continuously analyse the entire pipeline and produce strategic
         intelligence: health scores, bottleneck detection, NBA recommendations,
         at-risk opportunity alerts, and segment performance insights.

Trigger rules:
  - task_type = "run_intelligence_cycle" → full pipeline analysis (runs every 6h)
  - task_type = "check_high_intent_leads" → surface high-scoring leads needing attention

Output:
  - pipeline_health table snapshot
  - Log events (pipeline.bottleneck, pipeline.health_updated)
  - Enqueues corrective tasks for stale/blocked leads
  - Triggers offer matching for high-value unmatched leads

KPIs tracked:
  - Pipeline health score (0-100)
  - Leads by stage
  - Stale count per stage
  - High-intent leads actioned / unactioned
  - Segment reply rates
  - At-risk proposals
"""
import json
from database.models import Task, PipelineStage, now_iso
from core.agent_base import AgentBase
from prompts.prompts import PIPELINE_INTEL_SYSTEM, pipeline_intelligence_prompt
from config.settings import settings


class PipelineIntelligenceAgent(AgentBase):
    name = "pipeline_intelligence_agent"
    description = "Analyses pipeline health, detects bottlenecks, surfaces next best actions"

    async def handle_task(self, task: Task):
        if task.task_type == "run_intelligence_cycle":
            await self._run_intelligence_cycle()
        elif task.task_type == "check_high_intent_leads":
            await self._surface_high_intent_leads()
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _run_intelligence_cycle(self):
        self.logger.info("Running pipeline intelligence cycle...")

        # Gather all data
        pipeline_summary = await self.repo.get_pipeline_summary()
        stats_7d = await self.repo.get_outreach_stats(days=7)
        stats_30d = await self.repo.get_outreach_stats(days=30)
        segment_data = await self.repo.get_top_performing_segments(limit=10)

        # Build stale breakdown per stage
        thresholds = settings.STALE_LEAD_DAYS
        stale_breakdown = {}
        total_stale = 0
        for stage, days in thresholds.items():
            stale = await self.repo.get_stale_leads(stage, days)
            if stale:
                stale_breakdown[stage] = {
                    "count": len(stale),
                    "days_threshold": days,
                    "examples": [l.display_name for l in stale[:3]]
                }
                total_stale += len(stale)

        # High intent = qualified leads with score >= threshold
        high_intent_leads = await self.repo.get_high_intent_leads(
            min_score=settings.HIGH_VALUE_ICP_SCORE
        )
        high_intent_count = len(high_intent_leads)

        # At-risk = responded but not actioned, or proposal sent > 14 days
        at_risk = await self.repo.get_stale_leads("responded", 2)
        at_risk += await self.repo.get_stale_leads("proposal_sent", 14)
        at_risk_count = len(at_risk)

        pipeline_data = {
            "stage_counts": pipeline_summary,
            "total_stale": total_stale,
            "high_intent_unactioned": high_intent_count,
            "at_risk_count": at_risk_count,
            "daily_limit": settings.DAILY_OUTREACH_LIMIT,
        }

        # Call Claude for strategic analysis
        result = await self.call_claude_json(
            PIPELINE_INTEL_SYSTEM,
            pipeline_intelligence_prompt(
                pipeline_data, stale_breakdown,
                {"7d": stats_7d, "30d": stats_30d},
                segment_data[:8]
            ),
            max_tokens=2000
        )

        health_score = result.get("health_score", 50)
        bottleneck_stage = result.get("bottleneck_stage", "")
        recommended_actions = result.get("recommended_actions", [])
        insights = result.get("insights", [])

        # Persist health snapshot
        await self.repo.save_pipeline_health(
            health_score=health_score,
            bottleneck_stage=bottleneck_stage,
            stale_count=total_stale,
            high_intent_count=high_intent_count,
            at_risk_count=at_risk_count,
            recommended_actions=recommended_actions,
            insights=insights,
        )

        # Emit events for critical conditions
        if bottleneck_stage and result.get("bottleneck_severity") in ("high", "critical"):
            await self.log_event("pipeline.bottleneck", payload={
                "stage": bottleneck_stage,
                "severity": result.get("bottleneck_severity"),
                "stale_breakdown": stale_breakdown,
            })

        # Act on high-intent leads that haven't been matched yet
        unmatched_high_intent = [
            l for l in high_intent_leads if not l.offer_match_id
        ]
        for lead in unmatched_high_intent[:10]:  # Cap to avoid queue flooding
            await self.enqueue(
                agent_target="offer_matching_agent",
                task_type="match_offer",
                lead_id=lead.id,
                priority=3,
            )
        if unmatched_high_intent:
            self.logger.info(
                f"Triggered offer matching for {len(unmatched_high_intent[:10])} "
                f"high-intent unmatched leads"
            )

        # Trigger stale scan if there are issues
        if total_stale > 5:
            await self.enqueue(
                agent_target="stale_lead_agent",
                task_type="scan_stale_leads",
                priority=7,
            )

        # Trigger reactivation scan daily
        await self.enqueue(
            agent_target="stale_lead_agent",
            task_type="reactivate_cold_leads",
            priority=8,
        )

        await self.log_event("pipeline.health_updated", payload={
            "health_score": health_score,
            "bottleneck_stage": bottleneck_stage,
            "stale_count": total_stale,
            "high_intent_count": high_intent_count,
            "at_risk_count": at_risk_count,
        })

        # Log readable summary
        self.logger.info(
            f"[{'green' if health_score >= 70 else 'yellow' if health_score >= 50 else 'red'}]"
            f"Pipeline health: {health_score}/100[/{'green' if health_score >= 70 else 'yellow' if health_score >= 50 else 'red'}] | "
            f"bottleneck:{bottleneck_stage} | stale:{total_stale} | "
            f"high-intent:{high_intent_count} | at-risk:{at_risk_count}"
        )
        for action in recommended_actions[:3]:
            self.logger.info(f"  → {action}")

    async def _surface_high_intent_leads(self):
        """Surface high-value leads needing priority attention."""
        leads = await self.repo.get_high_intent_leads(
            min_score=settings.HIGH_VALUE_ICP_SCORE
        )
        self.logger.info(
            f"[yellow]{len(leads)} high-intent leads (score≥{settings.HIGH_VALUE_ICP_SCORE})[/yellow]"
        )
        for lead in leads:
            self.logger.info(
                f"  ⚡ {lead.display_name} | score:{lead.icp_score} | "
                f"stage:{lead.stage} | email:{'✓' if lead.email else '✗'}"
            )
            # Trigger offer matching for any without one
            if not lead.offer_match_id:
                await self.enqueue(
                    agent_target="offer_matching_agent",
                    task_type="match_offer",
                    lead_id=lead.id,
                    priority=2,
                )

        await self.log_event("pipeline.high_intent_surfaced", payload={
            "count": len(leads),
            "min_score": settings.HIGH_VALUE_ICP_SCORE,
        })
