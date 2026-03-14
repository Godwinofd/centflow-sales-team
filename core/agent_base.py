"""
Base class for all agents. Handles:
- Claude API calls
- Task claiming from queue
- Event logging
- Lead locking
- Error handling and retries
"""
import json
import asyncio
from abc import ABC, abstractmethod
from typing import Optional, Any, Dict

import anthropic

from config.settings import settings
from database.repository import Repository
from database.models import AgentEvent, Task, now_iso
from core.logger import get_logger


class AgentBase(ABC):
    """
    All agents inherit from this base class.
    Provides Claude API access, DB access, logging, and task loop.
    """

    name: str = "base_agent"
    description: str = "Base agent"

    def __init__(self, repo: Repository):
        self.repo = repo
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        self.logger = get_logger(self.name)
        self._running = False

    # ─────────────────────────────────────────────
    # CLAUDE API
    # ─────────────────────────────────────────────
    async def call_claude(
        self,
        system_prompt: str,
        user_message: str,
        max_tokens: int = 2000,
        temperature: float = 0.3
    ) -> str:
        """
        Call Claude API and return the text response.
        Runs in thread pool to avoid blocking the event loop.
        """
        def _call():
            response = self.client.messages.create(
                model=settings.CLAUDE_MODEL,
                max_tokens=max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}]
            )
            return response.content[0].text

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _call)

    async def call_claude_json(
        self,
        system_prompt: str,
        user_message: str,
        max_tokens: int = 2000
    ) -> Dict[str, Any]:
        """Call Claude and parse response as JSON."""
        # Append JSON instruction
        augmented_system = system_prompt + "\n\nYou MUST respond with valid JSON only. No explanations, no markdown, just the JSON object."
        raw = await self.call_claude(augmented_system, user_message, max_tokens)

        # Strip markdown code fences if present
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip().rstrip("```")

        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            self.logger.error(f"JSON parse error: {e}\nRaw: {raw[:500]}")
            raise ValueError(f"Claude returned invalid JSON: {e}")

    # ─────────────────────────────────────────────
    # EVENT LOGGING
    # ─────────────────────────────────────────────
    async def log_event(self, event_type: str, lead_id: str = None, payload: dict = None):
        event = AgentEvent(
            event_type=event_type,
            agent=self.name,
            lead_id=lead_id,
            payload=payload
        )
        await self.repo.log_event(event)
        self.logger.debug(f"Event: {event_type} | lead:{lead_id} | {payload}")

    # ─────────────────────────────────────────────
    # TASK PROCESSING
    # ─────────────────────────────────────────────
    async def process_next_task(self) -> bool:
        """
        Claim and process one task from the queue.
        Returns True if a task was processed.
        """
        task = await self.repo.claim_next_task(self.name)
        if not task:
            return False

        self.logger.info(f"Processing task: {task.task_type} | lead:{task.lead_id}")
        try:
            await self.handle_task(task)
            await self.repo.complete_task(task.id)
            return True
        except Exception as e:
            self.logger.error(f"Task {task.id} failed: {e}", exc_info=True)
            await self.repo.fail_task(task.id, str(e))
            await self.log_event("task.failed", task.lead_id, {"error": str(e), "task_type": task.task_type})
            return False

    @abstractmethod
    async def handle_task(self, task: Task):
        """Each agent implements this to handle their specific task types."""
        pass

    # ─────────────────────────────────────────────
    # AGENT RUN LOOP
    # ─────────────────────────────────────────────
    async def run(self, poll_interval: float = 5.0):
        """
        Continuously poll for tasks and process them.
        Runs until stopped.
        """
        self._running = True
        self.logger.info(f"[green]{self.name}[/green] started | polling every {poll_interval}s")
        while self._running:
            try:
                processed = await self.process_next_task()
                if not processed:
                    await asyncio.sleep(poll_interval)
            except Exception as e:
                self.logger.error(f"Agent loop error: {e}", exc_info=True)
                await asyncio.sleep(poll_interval)

    def stop(self):
        self._running = False
        self.logger.info(f"{self.name} stopped")

    # ─────────────────────────────────────────────
    # UTILITIES
    # ─────────────────────────────────────────────
    async def enqueue(self, agent_target: str, task_type: str, lead_id: str = None,
                      payload: dict = None, priority: int = 5, scheduled_for: str = None):
        """Helper to enqueue a task for another agent."""
        task = Task(
            task_type=task_type,
            agent_target=agent_target,
            lead_id=lead_id,
            payload=payload or {},
            priority=priority,
            scheduled_for=scheduled_for
        )
        await self.repo.enqueue_task(task)
        self.logger.debug(f"Enqueued {task_type} → {agent_target} | lead:{lead_id}")

    async def add_note(self, lead_id: str, content: str, note_type: str = "general"):
        from database.models import Note
        note = Note(lead_id=lead_id, author=self.name, content=content, note_type=note_type)
        await self.repo.add_note(note)

    async def advance_stage(self, lead_id: str, new_stage: str, reason: str = ""):
        await self.repo.update_lead(lead_id, {"stage": new_stage, "stage_entered_at": now_iso()})
        await self.log_event("stage.changed", lead_id, {"new_stage": new_stage, "reason": reason})
        self.logger.info(f"[cyan]Stage → {new_stage}[/cyan] | lead:{lead_id} | {reason}")
