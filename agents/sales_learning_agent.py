"""
Sales Learning Agent
---------------------
Mission: Continuously learn from outcomes data to improve Centflow's sales
         system. Tracks which service angles, industries, subject patterns,
         and ICP profiles convert best — then surfaces actionable strategy changes.

Trigger rules:
  - task_type = "run_learning_cycle" → full analysis (runs every 24h)
  - task_type = "record_outcome"     → single outcome recording (called by other agents)
  - task_type = "update_segment"     → increment segment stats after an event

Output:
  - Updated segment_performance records
  - Learning insights stored as events
  - Weekly learning report
  - Recommended strategy changes (surfaced to human review queue if significant)

KPIs tracked:
  - Reply rates by industry/service combination
  - Subject line open rates by pattern length/tone
  - ICP score vs conversion correlation
  - Time-in-stage distributions
  - Which pain tags predict positive replies
  - Lost reason frequency analysis
"""
import json
from database.models import Task, now_iso
from core.agent_base import AgentBase
from prompts.prompts import SALES_LEARNING_SYSTEM, sales_learning_prompt


class SalesLearningAgent(AgentBase):
    name = "sales_learning_agent"
    description = "Analyses outcomes to identify patterns and improve sales strategy"

    async def handle_task(self, task: Task):
        if task.task_type == "run_learning_cycle":
            await self._run_learning_cycle()
        elif task.task_type == "record_outcome":
            await self._record_outcome(task.lead_id, task.payload or {})
        elif task.task_type == "update_segment_stats":
            await self._update_segment_on_event(task.lead_id, task.payload or {})
        else:
            self.logger.warning(f"Unknown task: {task.task_type}")

    async def _run_learning_cycle(self):
        self.logger.info("Running sales learning cycle...")

        # Gather performance data
        stats_7d = await self.repo.get_outreach_stats(days=7)
        stats_30d = await self.repo.get_outreach_stats(days=30)
        segment_data = await self.repo.get_top_performing_segments(limit=20)
        message_perf = await self.repo.get_message_performance_summary()
        meeting_outcomes = await self.repo.get_meeting_outcome_stats()
        pipeline_summary = await self.repo.get_pipeline_summary()

        outcomes_data = {
            "7d": stats_7d,
            "30d": stats_30d,
            "pipeline": pipeline_summary,
            "total_segments_tracked": len(segment_data),
        }

        if not message_perf and not segment_data:
            self.logger.info("Insufficient data for learning cycle — skipping")
            return

        try:
            result = await self.call_claude_json(
                SALES_LEARNING_SYSTEM,
                sales_learning_prompt(outcomes_data, segment_data,
                                       message_perf, meeting_outcomes),
                max_tokens=2500
            )
        except Exception as e:
            self.logger.error(f"Learning cycle failed: {e}")
            return

        # Log what was learned
        top_angles = result.get("top_performing_angles", [])
        strategy_changes = result.get("strategy_changes", [])
        quick_wins = result.get("quick_wins", [])
        segment_recs = result.get("segment_recommendations", [])

        self.logger.info(f"Learning cycle complete:")
        self.logger.info(f"  Top angles: {len(top_angles)}")
        self.logger.info(f"  Strategy changes: {len(strategy_changes)}")
        self.logger.info(f"  Quick wins: {len(quick_wins)}")

        for win in quick_wins[:3]:
            self.logger.info(f"  ⚡ Quick win: {win}")

        # Apply segment recommendations — update best_angle_patterns
        for rec in segment_recs:
            industry = rec.get("industry", "")
            service = rec.get("service", "")
            if industry and service:
                try:
                    import aiosqlite
                    from database.models import new_id
                    key = f"{industry.lower()}:{service.lower()}:uk"
                    async with aiosqlite.connect(self.repo.db_path) as db:
                        await db.execute("""
                            INSERT OR IGNORE INTO segment_performance
                                (id, segment_key, industry, service, country, last_updated)
                            VALUES (?,?,?,?,?,?)
                        """, (new_id(), key, industry, service, "UK", now_iso()))
                        await db.execute("""
                            UPDATE segment_performance
                            SET best_angle_patterns = ?, last_updated = ?
                            WHERE segment_key = ?
                        """, (json.dumps([rec.get("recommendation", "")]), now_iso(), key))
                        await db.commit()
                except Exception as e:
                    self.logger.debug(f"Segment update error: {e}")

        # Store learning event for audit
        await self.log_event("learning.cycle_complete", payload={
            "top_angles_found": len(top_angles),
            "strategy_changes": len(strategy_changes),
            "quick_wins": quick_wins[:3],
            "winning_sequence": result.get("winning_sequence_pattern", ""),
        })

        # If significant changes found, flag for human attention
        if len(strategy_changes) >= 3:
            self.logger.warning(
                f"[yellow]Learning cycle found {len(strategy_changes)} strategy changes — "
                f"consider reviewing outreach angles[/yellow]"
            )

    async def _record_outcome(self, lead_id: str, payload: dict):
        """
        Record a specific outcome and update segment performance.
        Called after: email sent, email opened, reply received, meeting booked,
                      deal won, deal lost.
        """
        event_type = payload.get("event_type", "")
        lead = await self.repo.get_lead(lead_id)
        if not lead:
            return

        import aiosqlite
        company_data: dict = {}
        if lead.company_id:
            async with aiosqlite.connect(self.repo.db_path) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT * FROM companies WHERE id=?", (lead.company_id,)
                ) as cur:
                    row = await cur.fetchone()
                    company_data = dict(row) if row else {}

        industry = company_data.get("industry", "")
        country = company_data.get("country", "UK")
        service = (lead.recommended_services or ["unknown"])[0] if lead.recommended_services else "unknown"

        increments = {}
        if event_type == "email_sent":
            increments["emails_sent"] = 1
        elif event_type == "email_opened":
            increments["emails_opened"] = 1
        elif event_type == "replied":
            increments["replies_received"] = 1
        elif event_type == "meeting_booked":
            increments["meetings_booked"] = 1
        elif event_type == "proposal_sent":
            increments["proposals_sent"] = 1
        elif event_type == "closed_won":
            increments["closed_won"] = 1

        if increments and industry and service:
            await self.repo.upsert_segment_performance(
                industry=industry,
                service=service,
                country=country,
                **increments
            )

        # Update message outcome record if applicable
        message_id = payload.get("message_id")
        if message_id and event_type in ("email_opened", "replied"):
            update_kwargs = {}
            if event_type == "email_opened":
                update_kwargs["opened"] = 1
                sent_at = payload.get("sent_at")
                if sent_at:
                    try:
                        from datetime import datetime
                        days = (datetime.utcnow() - datetime.fromisoformat(sent_at)).days
                        update_kwargs["days_to_open"] = days
                    except Exception:
                        pass
            elif event_type == "replied":
                update_kwargs["replied"] = 1
                update_kwargs["reply_intent"] = payload.get("intent", "")
                sent_at = payload.get("sent_at")
                if sent_at:
                    try:
                        from datetime import datetime
                        days = (datetime.utcnow() - datetime.fromisoformat(sent_at)).days
                        update_kwargs["days_to_reply"] = days
                    except Exception:
                        pass
            if update_kwargs:
                await self.repo.update_message_outcome(message_id, **update_kwargs)

    async def _update_segment_on_event(self, lead_id: str, payload: dict):
        """Lightweight segment counter update — called inline from other agents."""
        await self._record_outcome(lead_id, payload)
