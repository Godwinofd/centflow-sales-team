"""
System Runner — wires every component together into one autonomous process.

Start order:
  1. Database initialised
  2. Event bus started
  3. Worker pool built + started
  4. Scheduler built + started
  5. Monitor started
  6. Webhook server started (if configured)
  7. Dashboard started (if enabled)

Stop order (graceful):
  7. Dashboard stopped
  6. Webhook server stopped
  5. Monitor stopped
  4. Scheduler stopped
  3. Worker pool drained + stopped
  2. Event bus stopped
"""
import asyncio
import signal
from typing import Optional

from rich.console import Console

from core.logger import get_logger
from core.events import bus
from core.scheduler import Scheduler
from core.worker import WorkerPool
from core.monitor import Monitor
from core.circuit_breaker import CircuitBreakerRegistry

logger = get_logger("system")
console = Console()


class CentflowSystem:
    """
    Top-level system controller.
    Call `await system.run()` to start everything.
    """

    def __init__(
        self,
        repo,
        enable_dashboard: bool = True,
        enable_webhook: bool = True,
        webhook_host: str = "0.0.0.0",
        webhook_port: int = 8080,
        poll_interval: float = 3.0,
    ):
        self.repo = repo
        self.enable_dashboard = enable_dashboard
        self.enable_webhook = enable_webhook
        self.webhook_host = webhook_host
        self.webhook_port = webhook_port
        self.poll_interval = poll_interval

        # Component instances (built on startup)
        self.worker_pool: Optional[WorkerPool] = None
        self.scheduler: Optional[Scheduler] = None
        self.monitor: Optional[Monitor] = None
        self.dashboard = None
        self.webhook_server = None

        self._running = False
        self._shutdown_event = asyncio.Event()

    async def _init_database(self):
        logger.info("Initialising database...")
        await self.repo.init_db()
        logger.info("Database ready")

    async def _start_event_bus(self):
        asyncio.create_task(bus.run(), name="event_bus")
        logger.info("Event bus started")

    async def _start_workers(self):
        self.worker_pool = WorkerPool(self.repo)
        self.worker_pool.build(poll_interval=self.poll_interval)
        await self.worker_pool.start()

    async def _start_scheduler(self):
        self.scheduler = Scheduler(self.repo)
        self.scheduler.build_default_jobs()
        asyncio.create_task(self.scheduler.run(), name="scheduler")

    async def _start_monitor(self):
        self.monitor = Monitor(self.repo, self.worker_pool)
        asyncio.create_task(self.monitor.run(), name="monitor")

    async def _start_webhook(self):
        try:
            from core.webhook_server import WebhookServer
            from config.settings import settings
            self.webhook_server = WebhookServer(
                self.repo,
                host=self.webhook_host,
                port=self.webhook_port,
                instantly_secret=settings.WEBHOOK_SECRET,
            )
            async def _webhook_task():
                try:
                    await self.webhook_server.run()
                except Exception as e:
                    logger.warning(f"Webhook server stopped: {e}")
            asyncio.create_task(_webhook_task(), name="webhook_server")
            logger.info(f"Webhook server starting on {self.webhook_host}:{self.webhook_port}")
        except Exception as e:
            logger.warning(f"Webhook server failed to start: {e} — continuing without webhooks")

    async def _start_dashboard(self):
        try:
            from core.dashboard import Dashboard
            self.dashboard = Dashboard(
                monitor=self.monitor,
                worker_pool=self.worker_pool,
                event_bus=bus,
            )
            await self.dashboard.start_background()
        except Exception as e:
            logger.warning(f"Dashboard failed to start: {e} — continuing without dashboard")

    async def run(self):
        """Start all system components and run until shutdown."""
        self._running = True
        console.print("[bold green]Starting Centflow AI Sales System...[/]")

        try:
            await self._init_database()
            await self._start_event_bus()
            await self._start_workers()
            await self._start_scheduler()
            await self._start_monitor()

            if self.enable_webhook:
                await self._start_webhook()

            if self.enable_dashboard:
                await self._start_dashboard()

            console.print(
                f"[bold green]System running.[/] "
                f"{len(self.worker_pool.workers)} workers | "
                f"{len(self.scheduler.jobs)} jobs scheduled"
            )
            logger.info("Centflow system fully started")

            # Register signal handlers for graceful shutdown
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, self._request_shutdown)
                except (NotImplementedError, OSError):
                    # Windows doesn't support add_signal_handler for all signals
                    pass

            await self._shutdown_event.wait()

        except Exception as e:
            logger.error(f"System startup error: {e}", exc_info=True)
            raise
        finally:
            await self._stop()

    def _request_shutdown(self):
        logger.info("Shutdown signal received")
        self._shutdown_event.set()

    async def _stop(self):
        if not self._running:
            return
        self._running = False
        console.print("\n[bold yellow]Shutting down Centflow system...[/]")

        if self.dashboard:
            await self.dashboard.stop_background()

        if self.scheduler:
            self.scheduler.stop()

        if self.monitor:
            self.monitor.stop()

        if self.worker_pool:
            await self.worker_pool.stop()

        bus.stop()
        logger.info("Centflow system stopped")
        console.print("[bold red]System stopped.[/]")

    def get_status(self) -> dict:
        """Return a JSON-serialisable status snapshot."""
        status: dict = {
            "running": self._running,
            "circuit_breakers": CircuitBreakerRegistry.get_all_stats(),
        }

        if self.worker_pool:
            status["workers"] = self.worker_pool.get_stats()
            status["worker_totals"] = {
                "completed": self.worker_pool.total_completed,
                "failed": self.worker_pool.total_failed,
                "active": self.worker_pool.active_workers,
            }

        if self.monitor:
            status["health"] = self.monitor.get_health_summary()

        if self.scheduler:
            status["jobs"] = [
                {
                    "name": j.name,
                    "description": j.description,
                    "enabled": j.enabled,
                    "run_count": j.run_count,
                    "error_count": j.error_count,
                    "last_run": j.last_run.isoformat() if j.last_run else None,
                    "next_run": j.next_run.isoformat() if j.next_run else None,
                }
                for j in self.scheduler.jobs
            ]

        status["event_bus"] = bus.stats

        return status
