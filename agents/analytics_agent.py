"""
Analytics Agent
---------------
Mission: Analyze pipeline performance and surface actionable insights.

Trigger: Weekly cron OR manual request.
Output: Performance report with recommendations.
"""
from database.models import Task
from core.agent_base import AgentBase
from prompts.prompts import ANALYTICS_SYSTEM, analytics_report_prompt


class AnalyticsAgent(AgentBase):
    name = "analytics_agent"
    description = "Analyzes pipeline performance and generates recommendations"

    async def handle_task(self, task: Task):
        if task.task_type == "generate_report":
            await self._generate_report(task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _generate_report(self, payload: dict):
        self.logger.info("Generating analytics report")

        pipeline_summary = await self.repo.get_pipeline_summary()
        stats_7d = await self.repo.get_outreach_stats(days=7)
        stats_30d = await self.repo.get_outreach_stats(days=30)
        all_leads = await self.repo.get_all_leads()

        # Stage conversion rates
        stage_counts = pipeline_summary
        total = sum(stage_counts.values())

        # Source breakdown
        source_breakdown = {}
        for lead in all_leads:
            src = lead.source or "unknown"
            source_breakdown[src] = source_breakdown.get(src, 0) + 1

        # ICP tier breakdown
        tier_breakdown = {}
        for lead in all_leads:
            tier = lead.icp_tier or "unscored"
            tier_breakdown[tier] = tier_breakdown.get(tier, 0) + 1

        # V2 ICP signal distributions
        wqs_buckets = {"high(>65)": 0, "moderate(45-65)": 0, "poor(<45)": 0, "unknown": 0}
        dms_buckets = {"sophisticated(>65)": 0, "developing(45-65)": 0, "basic(<45)": 0, "unknown": 0}
        growth_signal_count = 0
        opportunity_scores = []
        for lead in all_leads:
            wqs = getattr(lead, "website_quality_score", None)
            if wqs is None:
                wqs_buckets["unknown"] += 1
            elif wqs > 65:
                wqs_buckets["high(>65)"] += 1
            elif wqs >= 45:
                wqs_buckets["moderate(45-65)"] += 1
            else:
                wqs_buckets["poor(<45)"] += 1

            dms = getattr(lead, "digital_maturity_score", None)
            if dms is None:
                dms_buckets["unknown"] += 1
            elif dms > 65:
                dms_buckets["sophisticated(>65)"] += 1
            elif dms >= 45:
                dms_buckets["developing(45-65)"] += 1
            else:
                dms_buckets["basic(<45)"] += 1

            gs = getattr(lead, "growth_signals", None)
            if gs:
                growth_signal_count += len(gs) if isinstance(gs, list) else 1

            opp = getattr(lead, "opportunity_score", None)
            if opp:
                opportunity_scores.append(opp)

        avg_opportunity = round(sum(opportunity_scores) / len(opportunity_scores), 1) if opportunity_scores else 0

        data = {
            "pipeline_summary": stage_counts,
            "total_leads": total,
            "outreach_7d": stats_7d,
            "outreach_30d": stats_30d,
            "source_breakdown": source_breakdown,
            "icp_tier_breakdown": tier_breakdown,
            "daily_limit": __import__("config.settings", fromlist=["settings"]).settings.DAILY_OUTREACH_LIMIT,
            # V2 ICP signal data
            "website_quality_distribution": wqs_buckets,
            "digital_maturity_distribution": dms_buckets,
            "total_growth_signals_detected": growth_signal_count,
            "avg_opportunity_score": avg_opportunity,
        }

        result = await self.call_claude_json(
            ANALYTICS_SYSTEM,
            analytics_report_prompt(data),
            max_tokens=1500
        )

        from rich.panel import Panel
        from rich.table import Table
        from core.logger import console

        # Print pipeline table
        table = Table(title="Pipeline Breakdown", border_style="blue")
        table.add_column("Stage", style="cyan")
        table.add_column("Count", justify="right", style="green")
        for stage, count in stage_counts.items():
            table.add_row(stage, str(count))

        console.print(table)

        console.print(Panel(
            f"[bold]Performance Rating:[/bold] {result.get('performance_rating', 'N/A')}\n\n"
            f"[bold]Top Insights:[/bold]\n" +
            "\n".join(f"• {i}" for i in result.get("top_insights", [])) +
            f"\n\n[bold]Action Items:[/bold]\n" +
            "\n".join(f"• {a}" for a in result.get("action_items", [])),
            title="📈 Analytics Report",
            border_style="green"
        ))

        await self.log_event("analytics.report_generated", payload={
            "performance_rating": result.get("performance_rating"),
            "total_leads": total,
            "pipeline": stage_counts
        })

        return result
