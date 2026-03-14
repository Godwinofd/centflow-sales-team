"""
Structured logging for all agents and system components.
Logs to console (rich), file, and an in-memory buffer for the live dashboard.
"""
import logging
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

# ── Shared console ─────────────────────────────────────────────────────────────
# Single Console instance shared by the logger AND the dashboard.
# This prevents them fighting over the terminal.
console = Console()

# ── Log buffer (feeds the live dashboard) ──────────────────────────────────────
class LogBuffer:
    """Thread-safe circular buffer of recent log records for the live dashboard."""
    def __init__(self, maxlen: int = 300):
        self._buf: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, timestamp: str, level: str, name: str, message: str):
        with self._lock:
            self._buf.append({
                "time": timestamp,
                "level": level,
                "name": name[:22],
                "message": message,
            })

    def recent(self, n: int = 40) -> list:
        with self._lock:
            return list(self._buf)[-n:]


log_buffer = LogBuffer()

# ── Internal registry of console handlers (so dashboard can silence them) ──────
_console_handlers: list = []
_console_logging_enabled = True


def disable_console_logging():
    """Silence RichHandler output so the live dashboard can own the terminal."""
    global _console_logging_enabled
    _console_logging_enabled = False
    for h in _console_handlers:
        h.setLevel(logging.CRITICAL + 1)  # effectively OFF


def enable_console_logging():
    """Re-enable RichHandler output (called when dashboard stops)."""
    global _console_logging_enabled
    _console_logging_enabled = True
    for h in _console_handlers:
        h.setLevel(logging.INFO)


# ── Custom handler that feeds the log buffer ───────────────────────────────────
class _BufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord):
        try:
            log_buffer.add(
                timestamp=datetime.now().strftime("%H:%M:%S"),
                level=record.levelname,
                name=record.name,
                message=record.getMessage(),
            )
        except Exception:
            pass


# ── Public factory ─────────────────────────────────────────────────────────────
def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.DEBUG)

    # Console handler (rich) — uses the shared console
    rich_handler = RichHandler(
        console=console,
        show_time=True,
        show_path=False,
        markup=True,
        rich_tracebacks=True,
    )
    rich_handler.setLevel(logging.INFO)
    logger.addHandler(rich_handler)
    _console_handlers.append(rich_handler)

    # Buffer handler — always on, feeds the live dashboard
    buf_handler = _BufferHandler()
    buf_handler.setLevel(logging.DEBUG)
    logger.addHandler(buf_handler)

    # File handler — full debug log to disk
    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)
    log_file = log_dir / f"centflow_{datetime.now().strftime('%Y%m%d')}.log"
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(name)-30s | %(levelname)-8s | %(message)s"
    ))
    logger.addHandler(file_handler)

    return logger


def log_agent_action(agent: str, action: str, lead_id: str = None, detail: str = ""):
    logger = get_logger(agent)
    lead_info = f"[lead:{lead_id}] " if lead_id else ""
    logger.info(f"{lead_info}{action} {detail}")
