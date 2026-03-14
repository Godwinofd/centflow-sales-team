"""
Background Worker Pool — concurrent agent execution engine.

Each agent type gets its own worker coroutine that continuously polls
the task queue for work. Workers run concurrently via asyncio.gather.

Worker lifecycle:
  IDLE      — waiting for tasks
  RUNNING   — executing a task
  ERROR     — last task failed (still running, will retry)
  STOPPED   — shut down

Concurrency model:
  - One worker per agent by default
  - Critical agents (outreach_execution, follow_up) can have multiple workers
  - Workers share the same agent instance (stateless task execution)
"""
import asyncio
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional, Type

from core.logger import get_logger
from core.events import bus, Events, Event
from core.agent_base import AgentBase

logger = get_logger("workers")


class WorkerStatus(str, Enum):
    IDLE    = "idle"
    RUNNING = "running"
    ERROR   = "error"
    STOPPED = "stopped"


@dataclass
class WorkerStats:
    worker_id: str
    agent_name: str
    status: WorkerStatus = WorkerStatus.IDLE
    tasks_completed: int = 0
    tasks_failed: int = 0
    current_task_id: Optional[str] = None
    current_task_type: Optional[str] = None
    last_active: Optional[datetime] = None
    started_at: datetime = field(default_factory=datetime.utcnow)
    last_error: Optional[str] = None

    @property
    def uptime_seconds(self) -> float:
        return (datetime.utcnow() - self.started_at).total_seconds()

    @property
    def error_rate(self) -> float:
        total = self.tasks_completed + self.tasks_failed
        return self.tasks_failed / total if total > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "worker_id": self.worker_id,
            "agent": self.agent_name,
            "status": self.status.value,
            "tasks_completed": self.tasks_completed,
            "tasks_failed": self.tasks_failed,
            "error_rate": f"{self.error_rate:.1%}",
            "current_task": self.current_task_type,
            "last_active": self.last_active.isoformat() if self.last_active else None,
            "uptime_s": int(self.uptime_seconds),
            "last_error": self.last_error
        }


class Worker:
    """
    A single worker that polls the task queue for a specific agent.
    Runs in an asyncio task. Multiple workers can run the same agent concurrently.
    """

    def __init__(self, worker_id: str, agent: AgentBase, poll_interval: float = 3.0):
        self.worker_id = worker_id
        self.agent = agent
        self.poll_interval = poll_interval
        self.stats = WorkerStats(
            worker_id=worker_id,
            agent_name=agent.name
        )
        self._running = False
        self._logger = get_logger(f"worker.{worker_id}")

    async def run(self):
        self._running = True
        self.stats.status = WorkerStatus.IDLE

        await bus.emit_simple(
            Events.AGENT_STARTED, self.agent.name,
            worker_id=self.worker_id
        )
        self._logger.info(f"Worker started: {self.worker_id} ({self.agent.name})")

        while self._running:
            try:
                # Claim a task
                task = await self.agent.repo.claim_next_task(self.agent.name)

                if not task:
                    self.stats.status = WorkerStatus.IDLE
                    await asyncio.sleep(self.poll_interval)
                    continue

                # Execute
                self.stats.status = WorkerStatus.RUNNING
                self.stats.current_task_id = task.id
                self.stats.current_task_type = task.task_type
                self.stats.last_active = datetime.utcnow()

                self._logger.info(
                    f"[{self.worker_id}] Running: {task.task_type}"
                    + (f" | lead:{task.lead_id}" if task.lead_id else "")
                )

                await self.agent.handle_task(task)
                await self.agent.repo.complete_task(task.id)

                self.stats.tasks_completed += 1
                self.stats.current_task_id = None
                self.stats.current_task_type = None
                self.stats.status = WorkerStatus.IDLE

                # Emit heartbeat after each successful task
                await bus.emit_simple(
                    Events.AGENT_HEARTBEAT, self.agent.name,
                    worker_id=self.worker_id,
                    tasks_completed=self.stats.tasks_completed
                )

            except asyncio.CancelledError:
                break
            except Exception as e:
                self.stats.tasks_failed += 1
                self.stats.status = WorkerStatus.ERROR
                self.stats.last_error = str(e)
                self._logger.error(
                    f"[{self.worker_id}] Task error: {e}",
                    exc_info=True
                )
                await bus.emit_simple(
                    Events.AGENT_ERROR, self.agent.name,
                    worker_id=self.worker_id,
                    error=str(e),
                    task_type=self.stats.current_task_type
                )
                if task:
                    await self.agent.repo.fail_task(task.id, str(e))
                await asyncio.sleep(self.poll_interval * 2)

        self.stats.status = WorkerStatus.STOPPED
        self._logger.info(f"Worker stopped: {self.worker_id}")

    def stop(self):
        self._running = False


class WorkerPool:
    """
    Manages all workers across all agents.
    Each agent type gets one or more workers based on its concurrency config.
    """

    # How many concurrent workers per agent
    CONCURRENCY = {
        # Core pipeline
        "orchestrator_agent":               1,
        "lead_sourcing_agent":              1,
        "lead_enrichment_agent":            2,
        "website_audit_agent":              2,
        "icp_qualification_agent":          2,
        "outreach_personalization_agent":   2,
        "outreach_execution_agent":         1,   # single to enforce send limits
        "follow_up_agent":                  2,
        "appointment_setter_agent":         1,
        # V2 intelligence layer
        "redesign_prediction_agent":        2,   # fast signal scan, parallelise
        "value_asset_generator_agent":      2,   # runs after ICP + offer match + redesign
        "offer_matching_agent":             2,
        "proposal_support_agent":           1,
        "stale_lead_agent":                 1,
        "pipeline_intelligence_agent":      1,
        "sales_learning_agent":             1,
        # Monitoring/reporting
        "crm_manager_agent":                1,
        "analytics_agent":                  1,
    }

    def __init__(self, repo):
        self.repo = repo
        self.workers: List[Worker] = []
        self._tasks: List[asyncio.Task] = []
        self._agents: Dict[str, AgentBase] = {}

    def _build_agents(self) -> Dict[str, AgentBase]:
        from agents.orchestrator_agent import OrchestratorAgent
        from agents.lead_sourcing_agent import LeadSourcingAgent
        from agents.lead_enrichment_agent import LeadEnrichmentAgent
        from agents.website_audit_agent import WebsiteAuditAgent
        from agents.icp_qualification_agent import ICPQualificationAgent
        from agents.outreach_personalization_agent import OutreachPersonalizationAgent
        from agents.outreach_execution_agent import OutreachExecutionAgent
        from agents.follow_up_agent import FollowUpAgent
        from agents.appointment_setter_agent import AppointmentSetterAgent
        from agents.crm_manager_agent import CRMManagerAgent
        from agents.analytics_agent import AnalyticsAgent
        # V2 intelligence layer
        from agents.redesign_prediction_agent import RedesignPredictionAgent
        from agents.value_asset_generator_agent import ValueAssetGeneratorAgent
        from agents.offer_matching_agent import OfferMatchingAgent
        from agents.proposal_support_agent import ProposalSupportAgent
        from agents.stale_lead_agent import StaleLeadAgent
        from agents.pipeline_intelligence_agent import PipelineIntelligenceAgent
        from agents.sales_learning_agent import SalesLearningAgent

        return {
            # Core pipeline
            "orchestrator_agent":               OrchestratorAgent(self.repo),
            "lead_sourcing_agent":              LeadSourcingAgent(self.repo),
            "lead_enrichment_agent":            LeadEnrichmentAgent(self.repo),
            "website_audit_agent":              WebsiteAuditAgent(self.repo),
            "icp_qualification_agent":          ICPQualificationAgent(self.repo),
            "outreach_personalization_agent":   OutreachPersonalizationAgent(self.repo),
            "outreach_execution_agent":         OutreachExecutionAgent(self.repo),
            "follow_up_agent":                  FollowUpAgent(self.repo),
            "appointment_setter_agent":         AppointmentSetterAgent(self.repo),
            # V2 intelligence layer
            "redesign_prediction_agent":        RedesignPredictionAgent(self.repo),
            "value_asset_generator_agent":      ValueAssetGeneratorAgent(self.repo),
            "offer_matching_agent":             OfferMatchingAgent(self.repo),
            "proposal_support_agent":           ProposalSupportAgent(self.repo),
            "stale_lead_agent":                 StaleLeadAgent(self.repo),
            "pipeline_intelligence_agent":      PipelineIntelligenceAgent(self.repo),
            "sales_learning_agent":             SalesLearningAgent(self.repo),
            # Monitoring/reporting
            "crm_manager_agent":                CRMManagerAgent(self.repo),
            "analytics_agent":                  AnalyticsAgent(self.repo),
        }

    def build(self, poll_interval: float = 3.0):
        """Instantiate all agents and create their workers."""
        self._agents = self._build_agents()

        for agent_name, agent in self._agents.items():
            concurrency = self.CONCURRENCY.get(agent_name, 1)
            for i in range(concurrency):
                worker_id = f"{agent_name}_{i+1}" if concurrency > 1 else agent_name
                worker = Worker(worker_id, agent, poll_interval)
                self.workers.append(worker)

        total_workers = len(self.workers)
        logger.info(
            f"Worker pool built: {total_workers} workers across "
            f"{len(self._agents)} agent types"
        )
        return self

    async def start(self):
        """Start all workers as background asyncio tasks."""
        for worker in self.workers:
            task = asyncio.create_task(worker.run(), name=worker.worker_id)
            self._tasks.append(task)
        logger.info(f"Started {len(self._tasks)} worker tasks")

    async def stop(self):
        """Gracefully stop all workers."""
        logger.info("Stopping worker pool...")
        for worker in self.workers:
            worker.stop()
        # Give workers time to finish current tasks
        await asyncio.sleep(2)
        for task in self._tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        logger.info("Worker pool stopped")

    def get_stats(self) -> List[dict]:
        return [w.stats.to_dict() for w in self.workers]

    def get_agent(self, name: str) -> Optional[AgentBase]:
        return self._agents.get(name)

    @property
    def total_completed(self) -> int:
        return sum(w.stats.tasks_completed for w in self.workers)

    @property
    def total_failed(self) -> int:
        return sum(w.stats.tasks_failed for w in self.workers)

    @property
    def active_workers(self) -> int:
        return sum(1 for w in self.workers if w.stats.status == WorkerStatus.RUNNING)
