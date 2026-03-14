"""
Job Scheduler — cron-style recurring tasks for the sales system.

Jobs defined here run automatically on their schedule.
Each job enqueues tasks for the appropriate agent — it never runs agent logic directly.

Schedule syntax mirrors cron:
  IntervalJob — runs every N seconds/minutes/hours
  DailyJob    — runs once per day at a set time (UTC)
  WeeklyJob   — runs once per week

All times are UTC.
"""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, time
from typing import Callable, Coroutine, List, Optional

from core.logger import get_logger
from core.events import bus, Events, Event

logger = get_logger("scheduler")


@dataclass
class Job:
    name: str
    fn: Callable[[], Coroutine]
    description: str = ""
    last_run: Optional[datetime] = None
    next_run: Optional[datetime] = None
    run_count: int = 0
    error_count: int = 0
    enabled: bool = True

    async def execute(self):
        try:
            self.last_run = datetime.utcnow()
            self.run_count += 1
            await self.fn()
            logger.info(f"Job '{self.name}' completed (run #{self.run_count})")
        except Exception as e:
            self.error_count += 1
            logger.error(f"Job '{self.name}' failed: {e}", exc_info=True)
            await bus.emit_simple(
                Events.AGENT_ERROR, "scheduler",
                job=self.name, error=str(e)
            )


@dataclass
class IntervalJob(Job):
    interval_seconds: int = 60

    def is_due(self) -> bool:
        if not self.enabled:
            return False
        if self.last_run is None:
            return True
        return (datetime.utcnow() - self.last_run).total_seconds() >= self.interval_seconds

    def schedule_next(self):
        self.next_run = datetime.utcnow() + timedelta(seconds=self.interval_seconds)


@dataclass
class DailyJob(Job):
    run_at_utc: time = field(default_factory=lambda: time(6, 0))   # 6:00 AM UTC

    def is_due(self) -> bool:
        if not self.enabled:
            return False
        now = datetime.utcnow()
        target = now.replace(
            hour=self.run_at_utc.hour,
            minute=self.run_at_utc.minute,
            second=0, microsecond=0
        )
        if self.last_run and self.last_run.date() == now.date():
            return False  # already ran today
        return now >= target

    def schedule_next(self):
        now = datetime.utcnow()
        self.next_run = (now + timedelta(days=1)).replace(
            hour=self.run_at_utc.hour, minute=self.run_at_utc.minute,
            second=0, microsecond=0
        )


@dataclass
class WeeklyJob(Job):
    weekday: int = 0    # 0=Monday
    run_at_utc: time = field(default_factory=lambda: time(7, 0))

    def is_due(self) -> bool:
        if not self.enabled:
            return False
        now = datetime.utcnow()
        if now.weekday() != self.weekday:
            return False
        if self.last_run and self.last_run.date() == now.date():
            return False
        target_time = now.replace(
            hour=self.run_at_utc.hour, minute=self.run_at_utc.minute, second=0
        )
        return now >= target_time

    def schedule_next(self):
        now = datetime.utcnow()
        days_until = (self.weekday - now.weekday()) % 7 or 7
        self.next_run = (now + timedelta(days=days_until)).replace(
            hour=self.run_at_utc.hour, minute=self.run_at_utc.minute, second=0
        )


class Scheduler:
    """
    Runs all registered jobs on their schedule.
    Each tick checks which jobs are due and fires them concurrently.
    """

    def __init__(self, repo):
        self.repo = repo
        self.jobs: List[Job] = []
        self._running = False
        self._tick_interval = 30  # check every 30 seconds

    def register(self, job: Job):
        self.jobs.append(job)
        logger.info(f"Scheduled: '{job.name}' — {job.description}")

    def build_default_jobs(self):
        """Register all standard Centflow sales automation jobs."""

        # ── FREQUENT (every few minutes) ─────────────────────────
        self.register(IntervalJob(
            name="orchestrator_tick",
            description="Route leads to next agents, check for stuck records",
            fn=self._orchestrator_tick,
            interval_seconds=120   # every 2 min
        ))

        self.register(IntervalJob(
            name="followup_check",
            description="Find leads due for follow-up and queue them",
            fn=self._followup_check,
            interval_seconds=300   # every 5 min
        ))

        self.register(IntervalJob(
            name="reply_poller",
            description="Poll email provider for new replies",
            fn=self._poll_replies,
            interval_seconds=300   # every 5 min
        ))

        # ── HOURLY ────────────────────────────────────────────────
        self.register(IntervalJob(
            name="pipeline_health",
            description="Check for SLA breaches and stale leads",
            fn=self._pipeline_health_check,
            interval_seconds=3600  # every 1 hr
        ))

        self.register(IntervalJob(
            name="data_quality",
            description="Check for missing data, duplicates, data integrity",
            fn=self._data_quality_check,
            interval_seconds=21600  # every 6 hr
        ))

        # ── DAILY ─────────────────────────────────────────────────
        self.register(DailyJob(
            name="daily_digest",
            description="Generate and send daily pipeline summary",
            fn=self._daily_digest,
            run_at_utc=time(6, 0)   # 6:00 AM UTC
        ))

        self.register(DailyJob(
            name="morning_outreach_flush",
            description="Send any outreach queued overnight",
            fn=self._morning_outreach_flush,
            run_at_utc=time(8, 0)   # 8:00 AM UTC
        ))

        self.register(DailyJob(
            name="end_of_day_sync",
            description="Sync Calendly events, update meeting statuses",
            fn=self._eod_sync,
            run_at_utc=time(18, 0)  # 6:00 PM UTC
        ))

        # ── WEEKLY ────────────────────────────────────────────────
        self.register(WeeklyJob(
            name="weekly_analytics",
            description="Generate weekly performance analytics report",
            fn=self._weekly_analytics,
            weekday=0,              # Monday
            run_at_utc=time(7, 30)
        ))

        self.register(WeeklyJob(
            name="reengage_cold_leads",
            description="Find cold leads eligible for re-engagement",
            fn=self._reengage_cold_leads,
            weekday=2,              # Wednesday
            run_at_utc=time(9, 0)
        ))

    async def run(self):
        """Main scheduler loop — checks and fires due jobs."""
        self._running = True
        logger.info(f"Scheduler started with {len(self.jobs)} jobs")

        await bus.emit_simple(Events.SYSTEM_STARTUP, "scheduler",
                              jobs=[j.name for j in self.jobs])

        while self._running:
            due_jobs = [j for j in self.jobs if j.is_due()]

            if due_jobs:
                logger.info(f"Running {len(due_jobs)} scheduled jobs: "
                           f"{[j.name for j in due_jobs]}")
                await asyncio.gather(*[job.execute() for job in due_jobs])
                for job in due_jobs:
                    job.schedule_next()

            await asyncio.sleep(self._tick_interval)

    def stop(self):
        self._running = False

    # ── JOB IMPLEMENTATIONS ───────────────────────────────────────

    async def _orchestrator_tick(self):
        """Route all leads that need an agent to act on them."""
        from agents.orchestrator_agent import OrchestratorAgent
        from database.models import Task
        orch = OrchestratorAgent(self.repo)
        task = Task(
            task_type="orchestrate_pipeline",
            agent_target="orchestrator_agent"
        )
        await self.repo.enqueue_task(task)

    async def _followup_check(self):
        """Queue follow-up tasks for all leads that are due."""
        leads_due = await self.repo.get_leads_due_for_followup()
        if not leads_due:
            return
        logger.info(f"Follow-up check: {len(leads_due)} leads due")
        from database.models import Task
        for lead in leads_due:
            if lead.locked_by:
                continue
            task = Task(
                task_type="check_followup",
                agent_target="follow_up_agent",
                lead_id=lead.id,
                payload={"next_touch_number": (lead.sequence_touch_count or 0) + 1},
                priority=4
            )
            await self.repo.enqueue_task(task)

    async def _poll_replies(self):
        """Poll email providers for new replies."""
        from database.models import Task
        task = Task(
            task_type="poll_replies",
            agent_target="outreach_execution_agent",
            priority=2
        )
        await self.repo.enqueue_task(task)

    async def _pipeline_health_check(self):
        """V2: Run full pipeline intelligence cycle + legacy CRM health check."""
        from database.models import Task
        # V2 pipeline intelligence (stale detection + bottleneck analysis)
        await self.repo.enqueue_task(Task(
            task_type="run_v2_intelligence",
            agent_target="orchestrator_agent",
            priority=6
        ))
        # Legacy CRM manager check
        await self.repo.enqueue_task(Task(
            task_type="check_stale_leads",
            agent_target="crm_manager_agent"
        ))

    async def _data_quality_check(self):
        from database.models import Task
        task = Task(task_type="data_quality_check", agent_target="crm_manager_agent")
        await self.repo.enqueue_task(task)

    async def _daily_digest(self):
        from database.models import Task
        task = Task(task_type="daily_digest", agent_target="crm_manager_agent", priority=3)
        await self.repo.enqueue_task(task)
        await bus.emit_simple(Events.DAILY_DIGEST, "scheduler")

    async def _morning_outreach_flush(self):
        """Approve and send any outreach that was queued overnight (if auto-approve on)."""
        from config.settings import settings
        if settings.HUMAN_APPROVAL_REQUIRED:
            logger.info("HUMAN_APPROVAL_REQUIRED=true — skipping auto-flush")
            return
        # Re-queue any approved messages that haven't been sent
        import aiosqlite
        from database.models import Task
        async with aiosqlite.connect(self.repo.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT om.id, om.lead_id FROM outreach_messages om
                JOIN leads l ON om.lead_id = l.id
                WHERE om.status='approved' AND l.do_not_contact=0
                ORDER BY om.created_at
                LIMIT 50
            """) as cur:
                rows = await cur.fetchall()
        for row in rows:
            task = Task(
                task_type="send_outreach",
                agent_target="outreach_execution_agent",
                lead_id=row["lead_id"],
                payload={"message_id": row["id"]},
                priority=3
            )
            await self.repo.enqueue_task(task)
        if rows:
            logger.info(f"Morning flush: queued {len(rows)} approved messages")

    async def _eod_sync(self):
        """Sync Calendly, check for no-shows, update meeting statuses."""
        from database.models import Task
        task = Task(task_type="sync_meetings", agent_target="appointment_setter_agent")
        await self.repo.enqueue_task(task)

    async def _weekly_analytics(self):
        from database.models import Task
        await self.repo.enqueue_task(Task(
            task_type="generate_report", agent_target="analytics_agent"
        ))
        await self.repo.enqueue_task(Task(
            task_type="run_learning_cycle", agent_target="sales_learning_agent", priority=8
        ))
        logger.info("Weekly analytics + learning cycle queued")

    async def _reengage_cold_leads(self):
        """V2: Delegate cold lead reactivation to StaleLeadAgent."""
        from database.models import Task
        await self.repo.enqueue_task(Task(
            task_type="reactivate_cold_leads",
            agent_target="stale_lead_agent",
            priority=7
        ))
        logger.info("Cold lead reactivation queued → stale_lead_agent")
