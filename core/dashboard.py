"""
Live Terminal Dashboard — full-screen real-time view of the Centflow AI Sales System.

Layout:
  ┌─────────────────────────────────────────────────────┐
  │  CENTFLOW AI  |  Status  |  Uptime  |  Time        │  ← header
  ├────────────────────────┬────────────────────────────┤
  │  AGENTS                │  PIPELINE  |  OUTREACH    │
  │  worker | status | ... │                            │
  │  ...                   ├────────────────────────────┤
  │                        │  ALERTS                    │
  ├────────────────────────┴────────────────────────────┤
  │  LIVE LOG  (scrolling, last 22 lines)               │
  └─────────────────────────────────────────────────────┘

Feeds from:
  - core.logger.log_buffer  (live log lines)
  - monitor.get_health_summary()  (system health, pipeline, alerts, outreach)
  - worker_pool.get_stats()  (agent worker states)
"""
import asyncio
from datetime import datetime
from typing import Optional

from rich import box
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from core.logger import console, log_buffer, disable_console_logging, enable_console_logging
from core.logger import get_logger

logger = get_logger("dashboard")

# ── Level colours ──────────────────────────────────────────────────────────────
_LEVEL_STYLE = {
    "DEBUG":    "dim white",
    "INFO":     "white",
    "WARNING":  "bold yellow",
    "ERROR":    "bold red",
    "CRITICAL": "bold white on red",
}

_WORKER_STYLE = {
    "running": "bold green",
    "idle":    "dim white",
    "error":   "bold red",
    "stopped": "dim red",
}

_STATUS_STYLE = {
    "healthy":  "green",
    "degraded": "yellow",
    "critical": "red",
    "unknown":  "dim white",
}


# ── Panel builders ─────────────────────────────────────────────────────────────

def _header(health: dict) -> Panel:
    status = health.get("status", "unknown")
    color  = _STATUS_STYLE.get(status, "white")
    uptime = health.get("uptime_minutes", 0)
    now    = datetime.utcnow().strftime("%H:%M:%S UTC")
    workers_active = health.get("workers_active", 0)
    workers_total  = health.get("workers_total", 0)

    t = Text(justify="center")
    t.append("  CENTFLOW AI SALES SYSTEM  ", style=f"bold white on {color}")
    t.append(f"    {status.upper()} ", style=f"bold {color}")
    t.append(f"   up {uptime}m  ", style="dim")
    t.append(f"   workers {workers_active}/{workers_total}  ", style="cyan")
    t.append(f"   {now}", style="dim")
    return Panel(t, box=box.HEAVY, border_style=color, padding=(0, 1))


def _agents(workers: list) -> Panel:
    t = Table(box=box.SIMPLE, show_header=True, header_style="bold cyan",
              expand=True, padding=(0, 1))
    t.add_column("Agent",        min_width=28, no_wrap=True)
    t.add_column("State",        min_width=9)
    t.add_column("Done",         justify="right", min_width=5)
    t.add_column("Fail",         justify="right", min_width=5)
    t.add_column("Doing",        min_width=22, no_wrap=True)
    t.add_column("Last error",   min_width=28, no_wrap=True)

    if not workers:
        t.add_row("[dim]No workers yet[/dim]", "", "", "", "", "")
    else:
        for w in sorted(workers, key=lambda x: x.get("worker_id", "")):
            status   = w.get("status", "idle")
            style    = _WORKER_STYLE.get(status, "white")
            cur_task = w.get("current_task") or "—"
            last_err = (w.get("last_error") or "")[:35]
            err_style = "red" if last_err else "dim"
            t.add_row(
                Text(w.get("worker_id", "?")[:28], style=style),
                Text(status, style=style),
                str(w.get("tasks_completed", 0)),
                str(w.get("tasks_failed", 0)),
                Text(str(cur_task)[:22], style="green" if status == "running" else "dim"),
                Text(last_err, style=err_style),
            )
    return Panel(t, title="[bold cyan]AGENTS[/bold cyan]",
                 border_style="cyan", box=box.ROUNDED)


def _pipeline(pipeline: dict) -> Panel:
    t = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    t.add_column("Stage",  min_width=18)
    t.add_column("Count",  justify="right", min_width=5)
    t.add_column("Bar",    min_width=14)

    stage_order = [
        "lead_found", "lead_enriched", "qualified", "contacted",
        "responded", "meeting_booked", "proposal_sent",
        "closed_won", "closed_lost", "disqualified",
    ]
    stage_colors = {
        "lead_found": "blue",      "lead_enriched": "cyan",
        "qualified": "magenta",    "contacted": "yellow",
        "responded": "bright_yellow", "meeting_booked": "bright_green",
        "proposal_sent": "green",  "closed_won": "bold green",
        "closed_lost": "red",      "disqualified": "dim red",
    }
    total = max(sum(pipeline.values()), 1) if pipeline else 1
    has_data = False
    for stage in stage_order:
        count = pipeline.get(stage, 0)
        if count == 0:
            continue
        has_data = True
        color   = stage_colors.get(stage, "white")
        bar_len = max(1, int((count / total) * 12))
        t.add_row(
            Text(stage.replace("_", " ").title(), style="bold"),
            Text(str(count), style=color),
            Text("█" * bar_len, style=color),
        )
    if not has_data:
        t.add_row(Text("Empty pipeline", style="dim"), "", "")

    return Panel(t, title="[bold magenta]PIPELINE[/bold magenta]",
                 border_style="magenta", box=box.ROUNDED)


def _outreach(data: dict) -> Panel:
    sent    = data.get("sent", 0)
    opened  = data.get("opened", 0)
    replied = data.get("replied", 0)
    or_     = data.get("open_rate", "0%")
    rr      = data.get("reply_rate", "0%")
    lim_pct = data.get("daily_limit_pct", "0%")
    try:
        lim_val = float(str(lim_pct).strip("%")) / 100
    except Exception:
        lim_val = 0
    lim_color = "green" if lim_val < 0.8 else ("yellow" if lim_val < 1.0 else "red")

    t = Text()
    t.append("Sent ", style="bold"); t.append(f"{sent}  ")
    t.append("Opened ", style="bold"); t.append(f"{opened} "); t.append(f"({or_})  ", style="dim")
    t.append("Replied ", style="bold"); t.append(f"{replied} "); t.append(f"({rr})\n", style="dim")
    t.append("Daily limit ", style="bold"); t.append(f"{lim_pct}", style=lim_color)
    return Panel(t, title="[bold yellow]OUTREACH TODAY[/bold yellow]",
                 border_style="yellow", box=box.ROUNDED, padding=(0, 1))


def _alerts(alerts_data: dict) -> Panel:
    critical = alerts_data.get("critical", 0)
    warnings = alerts_data.get("warnings", 0)
    recent   = alerts_data.get("recent", [])

    t = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    t.add_column("Lv",  min_width=8)
    t.add_column("Msg")

    if not recent:
        t.add_row(Text("None", style="dim green"), Text("All systems nominal", style="dim"))
    else:
        for a in recent[-4:]:
            lvl   = a.get("level", "info")
            color = {"critical": "bold red", "warning": "yellow", "info": "cyan"}.get(lvl, "white")
            msg   = f"[{a.get('code', '')}] {a.get('message', '')} "[:65]
            resolved = a.get("resolved", False)
            t.add_row(
                Text(lvl.upper()[:4], style="dim" if resolved else color),
                Text(msg, style="dim" if resolved else color),
            )

    border = "red" if critical else ("yellow" if warnings else "green")
    title_suffix = f"  [red]{critical} crit[/red]  [yellow]{warnings} warn[/yellow]" if (critical or warnings) else "  [dim green]clear[/dim green]"
    return Panel(t, title=f"[bold]ALERTS[/bold]{title_suffix}",
                 border_style=border, box=box.ROUNDED)


def _log_panel(n: int = 22) -> Panel:
    entries = log_buffer.recent(n)
    t = Table(box=box.SIMPLE, show_header=False, expand=True,
              padding=(0, 1), show_edge=False)
    t.add_column("Time",   min_width=10, no_wrap=True, style="dim")
    t.add_column("Level",  min_width=8,  no_wrap=True)
    t.add_column("Agent",  min_width=22, no_wrap=True, style="dim cyan")
    t.add_column("Message")

    for e in entries:
        lvl   = e.get("level", "INFO")
        style = _LEVEL_STYLE.get(lvl, "white")
        t.add_row(
            e.get("time", ""),
            Text(f"[{lvl[:4]}]", style=style),
            e.get("name", ""),
            Text(e.get("message", "")[:100], style=style),
        )
    # Pad with empty rows so the panel stays a fixed height
    for _ in range(max(0, n - len(entries))):
        t.add_row("", "", "", "")

    return Panel(t, title="[bold white]LIVE LOG[/bold white]",
                 border_style="white", box=box.ROUNDED)


# ── Layout assembly ────────────────────────────────────────────────────────────

def _render(health: dict, workers: list) -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header",  size=3),
        Layout(name="body"),
        Layout(name="log",     size=14),
    )
    layout["body"].split_row(
        Layout(name="agents",  ratio=3),
        Layout(name="right",   ratio=2),
    )
    layout["right"].split_column(
        Layout(name="pipeline", ratio=3),
        Layout(name="outreach", size=5),
        Layout(name="alerts",   ratio=2),
    )

    pipeline = health.get("pipeline", {})
    outreach = health.get("outreach_today", {})
    alerts   = health.get("alerts", {})

    layout["header"].update(_header(health))
    layout["agents"].update(_agents(workers))
    layout["pipeline"].update(_pipeline(pipeline))
    layout["outreach"].update(_outreach(outreach))
    layout["alerts"].update(_alerts(alerts))
    layout["log"].update(_log_panel(10))
    return layout


# ── Dashboard class ────────────────────────────────────────────────────────────

class Dashboard:
    """
    Full-screen live dashboard. Started as a background asyncio task.
    Silences the RichHandler so all output goes through the log buffer panel.
    """

    def __init__(self, monitor, worker_pool, event_bus, refresh_interval: float = 2.0):
        self.monitor          = monitor
        self.worker_pool      = worker_pool
        self.event_bus        = event_bus
        self.refresh_interval = refresh_interval
        self._running         = False
        self._task: Optional[asyncio.Task] = None

    async def run(self):
        self._running = True
        disable_console_logging()           # silence stream logs — dashboard shows them
        try:
            with Live(
                _render({}, []),
                console=console,            # shared console — no conflict
                screen=True,               # full-screen takeover
                refresh_per_second=1,
            ) as live:
                while self._running:
                    try:
                        health  = self.monitor.get_health_summary()
                        workers = self.worker_pool.get_stats()
                        live.update(_render(health, workers))
                    except Exception as e:
                        # Log to buffer (visible in the log panel) not console
                        log_buffer.add(
                            datetime.now().strftime("%H:%M:%S"),
                            "ERROR", "dashboard", f"Render error: {e}"
                        )
                    await asyncio.sleep(self.refresh_interval)
        finally:
            enable_console_logging()        # restore normal logging on exit

    def stop(self):
        self._running = False

    async def start_background(self):
        self._task = asyncio.create_task(self.run(), name="dashboard")
        return self._task

    async def stop_background(self):
        self.stop()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
