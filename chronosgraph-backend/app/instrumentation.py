"""Optional, default-off instrumentation for experiments.

Nothing is recorded unless BOTH hold:
  * settings.chronos_metrics is True (env CHRONOS_METRICS=1), and
  * a Recorder has been activated with ``recording()`` by the caller.
In every other case all helpers are no-ops, so production behaviour is
unchanged.

Semantics (important for research integrity):
  * token counts are ``None`` when the provider returned no usage - never 0;
  * artificial throttling and tenacity retry waits are recorded separately from
    the API round-trip time (``api_seconds``);
  * cache hits are recorded as events with ``cache_hit=True`` and no tokens.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

from app.config import settings


class Recorder:
    def __init__(self) -> None:
        self.llm_events: list[dict[str, Any]] = []
        self.timers: dict[str, float] = {}
        self.counters: dict[str, int] = {}

    # ---- aggregation -------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return {
            "llm_events": list(self.llm_events),
            "timers_s": dict(self.timers),
            "counters": dict(self.counters),
        }


_recorder: ContextVar[Optional[Recorder]] = ContextVar("chronos_recorder", default=None)
_tag: ContextVar[Optional[str]] = ContextVar("chronos_llm_tag", default=None)


def is_enabled() -> bool:
    return bool(settings.chronos_metrics) and _recorder.get() is not None


@contextmanager
def recording() -> Iterator[Recorder]:
    """Activate a fresh recorder for the current async context."""
    rec = Recorder()
    token = _recorder.set(rec)
    try:
        yield rec
    finally:
        _recorder.reset(token)


@contextmanager
def tagged(name: str) -> Iterator[None]:
    """Label every LLM call made inside the block (e.g. 'audit')."""
    token = _tag.set(name)
    try:
        yield
    finally:
        _tag.reset(token)


@contextmanager
def timed(name: str) -> Iterator[None]:
    """Accumulate wall time under ``name`` (no-op when disabled)."""
    if not is_enabled():
        yield
        return
    rec = _recorder.get()
    start = time.perf_counter()
    try:
        yield
    finally:
        rec.timers[name] = rec.timers.get(name, 0.0) + (time.perf_counter() - start)


def count(name: str, n: int = 1) -> None:
    if not is_enabled():
        return
    rec = _recorder.get()
    rec.counters[name] = rec.counters.get(name, 0) + n


def current_tag() -> Optional[str]:
    return _tag.get()


def record_llm_event(**fields: Any) -> None:
    """Append one LLM attempt record (no-op when disabled)."""
    if not is_enabled():
        return
    fields.setdefault("tag", current_tag())
    _recorder.get().llm_events.append(fields)
