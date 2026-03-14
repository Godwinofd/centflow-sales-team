"""
In-process event bus for agent-to-agent communication.

Agents emit events. Other agents (and the orchestrator) subscribe to them.
Events are also persisted to the DB for audit/replay.

Event types:
  lead.*          — lead lifecycle events
  outreach.*      — outreach send/open/click/bounce/reply
  meeting.*       — meeting booked/cancelled/attended/noshow
  agent.*         — agent started/completed/failed/heartbeat
  system.*        — system health, alerts, config changes
  pipeline.*      — stage transitions, SLA breaches
"""
import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Coroutine, Dict, List, Optional

from core.logger import get_logger

logger = get_logger("event_bus")


@dataclass
class Event:
    type: str                             # e.g. "lead.enriched"
    source: str                           # agent or component that emitted it
    payload: Dict[str, Any] = field(default_factory=dict)
    lead_id: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    event_id: str = field(default_factory=lambda: __import__("uuid").uuid4().hex)

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "type": self.type,
            "source": self.source,
            "payload": self.payload,
            "lead_id": self.lead_id,
            "timestamp": self.timestamp
        }


HandlerFn = Callable[[Event], Coroutine]


class EventBus:
    """
    Async pub/sub event bus.
    Subscribers receive a copy of every matching event.
    Pattern matching supports wildcards: "lead.*" matches "lead.created", "lead.enriched", etc.
    """

    def __init__(self):
        self._subscribers: Dict[str, List[HandlerFn]] = {}
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=10_000)
        self._running = False
        self._processed = 0
        self._failed = 0

    def subscribe(self, pattern: str, handler: HandlerFn):
        """Subscribe to events matching a pattern. Use '*' as wildcard."""
        if pattern not in self._subscribers:
            self._subscribers[pattern] = []
        self._subscribers[pattern].append(handler)
        logger.debug(f"Subscribed {handler.__qualname__} to '{pattern}'")

    def unsubscribe(self, pattern: str, handler: HandlerFn):
        if pattern in self._subscribers:
            self._subscribers[pattern] = [
                h for h in self._subscribers[pattern] if h != handler
            ]

    async def emit(self, event: Event):
        """Emit an event to all matching subscribers."""
        await self._queue.put(event)

    async def emit_simple(self, event_type: str, source: str,
                           lead_id: str = None, **kwargs):
        """Convenience method for simple event emission."""
        event = Event(
            type=event_type,
            source=source,
            lead_id=lead_id,
            payload=kwargs
        )
        await self.emit(event)

    def _matches(self, pattern: str, event_type: str) -> bool:
        """Check if an event type matches a subscription pattern."""
        if pattern == "*":
            return True
        if pattern == event_type:
            return True
        if pattern.endswith(".*"):
            prefix = pattern[:-2]
            return event_type.startswith(prefix + ".")
        return False

    async def _dispatch(self, event: Event):
        """Dispatch an event to all matching handlers."""
        handlers = []
        for pattern, fns in self._subscribers.items():
            if self._matches(pattern, event.type):
                handlers.extend(fns)

        if not handlers:
            return

        results = await asyncio.gather(
            *[fn(event) for fn in handlers],
            return_exceptions=True
        )
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.error(f"Event handler error [{event.type}]: {r}")
                self._failed += 1

    async def run(self):
        """Process events from the queue continuously."""
        self._running = True
        logger.info("Event bus started")
        while self._running:
            try:
                event = await asyncio.wait_for(self._queue.get(), timeout=1.0)
                await self._dispatch(event)
                self._processed += 1
                self._queue.task_done()
            except asyncio.TimeoutError:
                continue
            except Exception as e:
                logger.error(f"Event bus error: {e}")

    def stop(self):
        self._running = False

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    @property
    def stats(self) -> dict:
        return {
            "processed": self._processed,
            "failed": self._failed,
            "queue_depth": self.queue_depth,
            "subscribers": sum(len(h) for h in self._subscribers.values())
        }


# Global event bus instance — shared across the system
bus = EventBus()


# ─────────────────────────────────────────────
# STANDARD EVENT DEFINITIONS
# ─────────────────────────────────────────────
class Events:
    # Lead lifecycle
    LEAD_CREATED    = "lead.created"
    LEAD_ENRICHED   = "lead.enriched"
    LEAD_SCORED     = "lead.scored"
    LEAD_QUALIFIED  = "lead.qualified"
    LEAD_DISQUALIFIED = "lead.disqualified"
    LEAD_STAGE_CHANGED = "lead.stage_changed"
    LEAD_STALE      = "lead.stale"
    LEAD_DNC        = "lead.dnc"

    # Outreach
    OUTREACH_GENERATED  = "outreach.generated"
    OUTREACH_APPROVED   = "outreach.approved"
    OUTREACH_SENT       = "outreach.sent"
    OUTREACH_OPENED     = "outreach.opened"
    OUTREACH_CLICKED    = "outreach.clicked"
    OUTREACH_REPLIED    = "outreach.replied"
    OUTREACH_BOUNCED    = "outreach.bounced"
    OUTREACH_FAILED     = "outreach.failed"

    # Meetings
    MEETING_BOOKED      = "meeting.booked"
    MEETING_REMINDER    = "meeting.reminder"
    MEETING_ATTENDED    = "meeting.attended"
    MEETING_NOSHOW      = "meeting.noshow"
    MEETING_CANCELLED   = "meeting.cancelled"

    # Agent lifecycle
    AGENT_STARTED       = "agent.started"
    AGENT_IDLE          = "agent.idle"
    AGENT_ERROR         = "agent.error"
    AGENT_HEARTBEAT     = "agent.heartbeat"

    # System
    SYSTEM_STARTUP      = "system.startup"
    SYSTEM_SHUTDOWN     = "system.shutdown"
    DAILY_DIGEST        = "system.daily_digest"
    PIPELINE_SLA_BREACH = "pipeline.sla_breach"
    HUMAN_REVIEW_NEEDED = "human.review_needed"
    DAILY_LIMIT_REACHED = "system.daily_limit_reached"

    # V2 events
    LEAD_REACTIVATED        = "lead.reactivated"
    LEAD_HIGH_INTENT        = "lead.high_intent"
    LEAD_STALE_DETECTED     = "lead.stale_detected"
    OFFER_MATCHED           = "offer.matched"
    PIPELINE_BOTTLENECK     = "pipeline.bottleneck"
    PIPELINE_HEALTH_UPDATED = "pipeline.health_updated"
    MEETING_PREP_GENERATED  = "meeting.prep_generated"
    PROPOSAL_DRAFTED        = "proposal.drafted"
    SEGMENT_UPDATED         = "segment.updated"
    LEARNING_CYCLE_COMPLETE = "learning.cycle_complete"
    OBJECTION_HANDLED       = "reply.objection_handled"
    SEQUENCE_PROGRESSED     = "sequence.progressed"
    CHANNEL_SELECTED        = "outreach.channel_selected"
