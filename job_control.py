"""Cooperative cancellation for background jobs.

webapp.run_query binds each job's cancel event here; long-running readers call
``check_cancelled()`` between units of work (e.g. per downloaded head series) so a job
whose result is no longer wanted - the user drew a new line - frees its worker quickly.
Work already finished (and cached on disk) is kept.
"""

from __future__ import annotations

from contextvars import ContextVar
import threading


class JobCancelled(Exception):
    """Raised inside a reader when its job was cancelled by the client."""


CANCEL_EVENT: ContextVar[threading.Event | None] = ContextVar("cancel_event", default=None)


def current_event() -> threading.Event | None:
    """The calling job's cancel event; capture it before handing work to other threads,
    which do not inherit context variables."""
    return CANCEL_EVENT.get()


def check_cancelled(event: threading.Event | None = None) -> None:
    event = event if event is not None else CANCEL_EVENT.get()
    if event is not None and event.is_set():
        raise JobCancelled("The request was cancelled because it is no longer needed.")
