"""
System Monitor — tracks health metrics across all agents and the pipeline.

Collects:
  - Agent health (heartbeat, error rate, throughput)
  - Task queue depths per agent
  - Pipeline velocity (leads moving through stages)
  - Outreach performance (sends, opens, replies)
  - SLA compliance (leads stuck in stages too long)
  - System resource signals (queue overflow, repeated failures)

Fires alerts via the event bus when thresholds are breached.
"""
import asyncio
import aiosqlite
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Deque, Dict, List, Optional

from core.logger import get_logger
from core.events import bus, Events, Event

logger = get_logger("monitor")


@dataclass
class AgentMetric:
    agent_name: str
    heartbeats: Deque[datetime] = field(default_factory=lambda: deque(maxlen=20))
    error_window: Deque[datetime] = field(default_factory=lambda: deque(maxlen=50))
    task_rate_window: Deque[datetime] = field(default_factory=lambda: deque(maxlen=100))
    registered_at: datetime = field(default_factory=datetime.utcnow)

    @property
    def is_alive(self) -> bool:
        """Agent is alive if it sent a heartbeat in the last 10 minutes.
        During the first 10 minutes after registration, assume alive (startup grace period)."""
        startup_grace = (datetime.utcnow() - self.registered_at).total_seconds() < 600
        if not self.heartbeats:
            return startup_grace
        return (datetime.utcnow() - self.heartbeats[-1]).total_seconds() < 600

    @property
    def error_rate_5min(self) -> float:
        """Errors per minute over last 5 minutes."""
        cutoff = datetime.utcnow() - timedelta(minutes=5)
        recent = sum(1 for t in self.error_window if t > cutoff)
        return recent / 5.0

    @property
    def task_rate_1min(self) -> float:
        """Tasks completed per minute (last 60s)."""
        cutoff = datetime.utcnow() - timedelta(seconds=60)
        recent = sum(1 for t in self.task_rate_window if t > cutoff)
        return float(recent)

    def record_heartbeat(self):
        self.heartbeats.append(datetime.utcnow())

    def record_error(self):
        self.error_window.append(datetime.utcnow())

    def record_task(self):
        self.task_rate_window.append(datetime.utcnow())


@dataclass
class PipelineMetric:
    snapshot_time: datetime
    stage_counts: Dict[str, int]
    leads_moved_last_hour: int = 0
    sla_breaches: List[dict] = field(default_factory=list)


@dataclass
class OutreachMetric:
    sent_today: int = 0
    opened_today: int = 0
    replied_today: int = 0
    bounced_today: int = 0
    daily_limit: int = 50

    @property
    def open_rate(self) -> float:
        return self.opened_today / self.sent_today if self.sent_today else 0

    @property
    def reply_rate(self) -> float:
        return self.replied_today / self.sent_today if self.sent_today else 0

    @property
    def daily_limit_pct(self) -> float:
        return self.sent_today / self.daily_limit if self.daily_limit else 0


@dataclass
class Alert:
    level: str          # info / warning / critical
    code: str
    message: str
    timestamp: datetime = field(default_factory=datetime.utcnow)
    resolved: bool = False

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "code": self.code,
            "message": self.message,
            "timestamp": self.timestamp.isoformat(),
            "resolved": self.resolved
        }


# SLA definitions (max hours per stage before alert)
STAGE_SLA_HOURS = {
    "lead_found":      2,
    "lead_enriched":   2,
    "qualified":       4,
    "contacted":       168,   # 7 days (follow-up sequence)
    "responded":       4,
    "meeting_booked":  48,
    "proposal_sent":   72,
}

# Alert thresholds
ALERT_THRESHOLDS = {
    "agent_error_rate_warning":   0.2,    # 20% error rate
    "agent_error_rate_critical":  0.5,    # 50% error rate
    "queue_depth_warning":        100,
    "queue_depth_critical":       500,
    "daily_limit_warning":        0.8,    # 80% of daily limit
    "stale_leads_warning":        10,     # 10+ stale leads
    "agent_dead_warning":         600,    # 10 min no heartbeat
}


class Monitor:
    """
    Collects and tracks system metrics. Fires alerts when thresholds breach.
    Subscribes to the event bus to receive agent signals.
    """

    def __init__(self, repo, worker_pool=None):
        self.repo = repo
        self.worker_pool = worker_pool
        self.agent_metrics: Dict[str, AgentMetric] = {}
        self.alerts: List[Alert] = []
        self.pipeline_history: Deque[PipelineMetric] = deque(maxlen=100)
        self.outreach_today = OutreachMetric()
        self._running = False
        self._check_interval = 60   # seconds
        self._startup_time = datetime.utcnow()

        # Subscribe to relevant events
        bus.subscribe("agent.*", self._on_agent_event)
        bus.subscribe("outreach.*", self._on_outreach_event)
        bus.subscribe("pipeline.*", self._on_pipeline_event)

    async def _on_agent_event(self, event: Event):
        name = event.source
        if name not in self.agent_metrics:
            self.agent_metrics[name] = AgentMetric(agent_name=name)

        metric = self.agent_metrics[name]
        if event.type == Events.AGENT_HEARTBEAT:
            metric.record_heartbeat()
            metric.record_task()
        elif event.type == Events.AGENT_ERROR:
            metric.record_error()

    async def _on_outreach_event(self, event: Event):
        if event.type == Events.OUTREACH_SENT:
            self.outreach_today.sent_today += 1
        elif event.type == Events.OUTREACH_OPENED:
            self.outreach_today.opened_today += 1
        elif event.type == Events.OUTREACH_REPLIED:
            self.outreach_today.replied_today += 1
        elif event.type == Events.OUTREACH_BOUNCED:
            self.outreach_today.bounced_today += 1

    async def _on_pipeline_event(self, event: Event):
        pass  # captured in periodic snapshots

    async def run(self):
        """Main monitoring loop — collect metrics and check thresholds."""
        self._running = True
        logger.info("Monitor started")

        # Reset daily counters at midnight
        asyncio.create_task(self._midnight_reset())

        while self._running:
            try:
                await self._collect_metrics()
                await self._check_thresholds()
            except Exception as e:
                logger.error(f"Monitor error: {e}", exc_info=True)
            await asyncio.sleep(self._check_interval)

    def stop(self):
        self._running = False

    async def _collect_metrics(self):
        """Snapshot current pipeline and outreach state."""
        pipeline = await self.repo.get_pipeline_summary()
        sla_breaches = await self._check_sla_breaches()
        self.pipeline_history.append(PipelineMetric(
            snapshot_time=datetime.utcnow(),
            stage_counts=pipeline,
            sla_breaches=sla_breaches
        ))

        # Refresh today's outreach counters from DB
        from database.repository import Repository
        stats = await self.repo.get_outreach_stats(days=0)  # today
        today_sent = await self.repo.count_sent_today()
        self.outreach_today.sent_today = today_sent

    async def _check_thresholds(self):
        """Evaluate all alert conditions."""
        alerts = []

        # 1. Agent health — check for dead agents
        for name, metric in self.agent_metrics.items():
            if not metric.is_alive:
                alerts.append(Alert(
                    level="warning",
                    code="agent_dead",
                    message=f"Agent '{name}' has not sent a heartbeat in 10+ minutes"
                ))
            if metric.error_rate_5min > ALERT_THRESHOLDS["agent_error_rate_critical"]:
                alerts.append(Alert(
                    level="critical",
                    code="agent_error_rate_critical",
                    message=f"Agent '{name}' error rate is critically high: "
                           f"{metric.error_rate_5min:.1f} errors/min"
                ))
            elif metric.error_rate_5min > ALERT_THRESHOLDS["agent_error_rate_warning"]:
                alerts.append(Alert(
                    level="warning",
                    code="agent_error_rate_warning",
                    message=f"Agent '{name}' elevated error rate: "
                           f"{metric.error_rate_5min:.1f} errors/min"
                ))

        # 2. Daily outreach limit
        if self.outreach_today.daily_limit_pct >= 1.0:
            alerts.append(Alert(
                level="info",
                code="daily_limit_reached",
                message=f"Daily outreach limit reached "
                       f"({self.outreach_today.sent_today}/{self.outreach_today.daily_limit})"
            ))
        elif self.outreach_today.daily_limit_pct >= ALERT_THRESHOLDS["daily_limit_warning"]:
            alerts.append(Alert(
                level="info",
                code="daily_limit_approaching",
                message=f"Approaching daily limit: "
                       f"{self.outreach_today.sent_today}/{self.outreach_today.daily_limit}"
            ))

        # 3. Task queue depth
        if self.worker_pool:
            for agent_name in ["lead_enrichment_agent", "outreach_execution_agent"]:
                depth = await self._get_queue_depth(agent_name)
                if depth >= ALERT_THRESHOLDS["queue_depth_critical"]:
                    alerts.append(Alert(
                        level="critical",
                        code="queue_overloaded",
                        message=f"Task queue for '{agent_name}' is critically deep: {depth}"
                    ))
                elif depth >= ALERT_THRESHOLDS["queue_depth_warning"]:
                    alerts.append(Alert(
                        level="warning",
                        code="queue_deep",
                        message=f"Task queue for '{agent_name}' is building up: {depth}"
                    ))

        # 4. SLA breaches
        if self.pipeline_history:
            latest = self.pipeline_history[-1]
            if len(latest.sla_breaches) >= ALERT_THRESHOLDS["stale_leads_warning"]:
                alerts.append(Alert(
                    level="warning",
                    code="many_stale_leads",
                    message=f"{len(latest.sla_breaches)} leads are past their SLA"
                ))

        # Emit new alerts
        for alert in alerts:
            is_new = not any(
                a.code == alert.code and not a.resolved
                for a in self.alerts
            )
            if is_new:
                self.alerts.append(alert)
                await bus.emit_simple(
                    Events.AGENT_ERROR if alert.level == "critical" else Events.AGENT_HEARTBEAT,
                    "monitor",
                    alert=alert.to_dict()
                )
                if alert.level == "critical":
                    logger.error(f"ALERT [{alert.level.upper()}] {alert.code}: {alert.message}")
                elif alert.level == "warning":
                    logger.warning(f"ALERT [{alert.level.upper()}] {alert.code}: {alert.message}")

    async def _check_sla_breaches(self) -> List[dict]:
        """Find leads that have exceeded their stage SLA."""
        breaches = []
        now = datetime.utcnow()
        try:
            async with aiosqlite.connect(self.repo.db_path) as db:
                db.row_factory = aiosqlite.Row
                for stage, max_hours in STAGE_SLA_HOURS.items():
                    cutoff = (now - timedelta(hours=max_hours)).isoformat()
                    async with db.execute("""
                        SELECT id, full_name, stage, stage_entered_at
                        FROM leads
                        WHERE stage=? AND stage_entered_at < ?
                        AND do_not_contact=0
                    """, (stage, cutoff)) as cur:
                        rows = await cur.fetchall()
                        for row in rows:
                            entered = datetime.fromisoformat(
                                row["stage_entered_at"].replace("Z", "")
                            )
                            hours_in = (now - entered).total_seconds() / 3600
                            breaches.append({
                                "lead_id": row["id"],
                                "name": row["full_name"],
                                "stage": stage,
                                "hours_in_stage": round(hours_in, 1),
                                "sla_hours": max_hours,
                                "overtime_hours": round(hours_in - max_hours, 1)
                            })
        except Exception as e:
            logger.error(f"SLA check error: {e}")
        return breaches

    async def _get_queue_depth(self, agent_name: str) -> int:
        try:
            async with aiosqlite.connect(self.repo.db_path) as db:
                async with db.execute(
                    "SELECT COUNT(*) FROM task_queue WHERE agent_target=? AND status='pending'",
                    (agent_name,)
                ) as cur:
                    row = await cur.fetchone()
                    return row[0] if row else 0
        except Exception:
            return 0

    async def _midnight_reset(self):
        """Reset daily counters at midnight UTC."""
        while self._running:
            now = datetime.utcnow()
            midnight = (now + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            wait_seconds = (midnight - now).total_seconds()
            await asyncio.sleep(wait_seconds)
            self.outreach_today = OutreachMetric()
            # Resolve daily-limit alerts
            for alert in self.alerts:
                if "daily_limit" in alert.code:
                    alert.resolved = True
            logger.info("Daily metrics reset at midnight")

    def get_health_summary(self) -> dict:
        """Return a snapshot of current system health."""
        pipeline = {}
        if self.pipeline_history:
            pipeline = self.pipeline_history[-1].stage_counts

        active_alerts = [a for a in self.alerts if not a.resolved]
        critical = [a for a in active_alerts if a.level == "critical"]
        warnings = [a for a in active_alerts if a.level == "warning"]

        status = "healthy"
        if critical:
            status = "critical"
        elif warnings:
            status = "degraded"

        workers_active = 0
        workers_total  = 0
        if self.worker_pool:
            workers_active = self.worker_pool.active_workers
            workers_total  = len(self.worker_pool.workers)

        return {
            "status": status,
            "uptime_minutes": int(
                (datetime.utcnow() - self._startup_time).total_seconds() / 60
            ),
            "workers_active": workers_active,
            "workers_total":  workers_total,
            "pipeline": pipeline,
            "outreach_today": {
                "sent": self.outreach_today.sent_today,
                "opened": self.outreach_today.opened_today,
                "replied": self.outreach_today.replied_today,
                "open_rate": f"{self.outreach_today.open_rate:.1%}",
                "reply_rate": f"{self.outreach_today.reply_rate:.1%}",
                "daily_limit_pct": f"{self.outreach_today.daily_limit_pct:.0%}"
            },
            "agents": {
                name: {
                    "alive": m.is_alive,
                    "error_rate": f"{m.error_rate_5min:.2f}/min",
                    "task_rate": f"{m.task_rate_1min:.1f}/min",
                }
                for name, m in self.agent_metrics.items()
            },
            "alerts": {
                "critical": len(critical),
                "warnings": len(warnings),
                "recent": [a.to_dict() for a in active_alerts[-5:]]
            }
        }
