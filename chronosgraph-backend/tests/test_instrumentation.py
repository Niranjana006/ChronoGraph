"""Instrumentation semantics: tokens None-not-0, cache bypass, throttle/retry separation, no-op when off."""
import pytest

from app import instrumentation
from app.config import settings
from tests.conftest import FakeRedis, FakeResponse, make_rate_limit_error


@pytest.fixture
def metrics_on(monkeypatch):
    monkeypatch.setattr(settings, "chronos_metrics", True)


async def test_flag_off_records_nothing(llm_client, fake_openai):
    fake_openai.script = ["ok"]
    with instrumentation.recording() as rec:
        await llm_client.generate_completion("s", "u")
    assert rec.llm_events == []


async def test_tokens_recorded_and_throttle_separate(llm_client, fake_openai, metrics_on):
    fake_openai.script = [FakeResponse("ok", usage=(11, 7))]
    with instrumentation.recording() as rec:
        await llm_client.generate_completion("s", "u")
    (ev,) = rec.llm_events
    assert ev["prompt_tokens"] == 11 and ev["completion_tokens"] == 7
    assert ev["throttle_seconds"] == settings.llm_throttle_seconds
    assert ev["api_seconds"] is not None and ev["api_seconds"] < settings.llm_throttle_seconds  # sleep is faked, not in api time
    assert ev["cache_hit"] is False and ev["outcome"] == "ok"


async def test_missing_usage_is_none_not_zero(llm_client, fake_openai, metrics_on):
    fake_openai.script = [FakeResponse("ok", usage=None)]
    with instrumentation.recording() as rec:
        await llm_client.generate_completion("s", "u")
    ev = rec.llm_events[0]
    assert ev["prompt_tokens"] is None and ev["completion_tokens"] is None


async def test_cache_disabled_never_touches_redis(llm_client, fake_openai, metrics_on, monkeypatch):
    monkeypatch.setattr(settings, "llm_cache_enabled", False)
    fake_openai.script = ["a", "a"]
    with instrumentation.recording() as rec:
        await llm_client.generate_completion("s", "u")
        await llm_client.generate_completion("s", "u")  # identical prompt: must call LLM again
    assert len(fake_openai.calls) == 2
    assert FakeRedis.set_calls == [] and FakeRedis.store == {}
    assert all(e["cache_hit"] is False and e["cache_enabled"] is False for e in rec.llm_events)


async def test_cache_hit_recorded(llm_client, fake_openai, metrics_on):
    fake_openai.script = ["a"]
    await llm_client.generate_completion("s", "u")
    with instrumentation.recording() as rec:
        out = await llm_client.generate_completion("s", "u")
    assert out == "a" and len(fake_openai.calls) == 1
    (ev,) = rec.llm_events
    assert ev["cache_hit"] is True and ev["prompt_tokens"] is None


async def test_retry_wait_recorded_separately(llm_client, fake_openai, metrics_on, sleeps):
    fake_openai.script = [make_rate_limit_error(), FakeResponse("ok")]
    with instrumentation.recording() as rec:
        out = await llm_client.generate_completion("s", "u")
    assert out == "ok"
    kinds = [(e["kind"], e.get("outcome")) for e in rec.llm_events]
    assert ("call", "rate_limited") in kinds and ("retry_wait", None) in kinds and ("call", "ok") in kinds
    assert sum(1 for e in rec.llm_events if e["kind"] == "retry_wait") == 1


async def test_tags_and_counters_and_timers(metrics_on):
    with instrumentation.recording() as rec:
        with instrumentation.tagged("audit"):
            instrumentation.record_llm_event(kind="call")
        instrumentation.count("x", 2)
        instrumentation.count("x")
        with instrumentation.timed("t"):
            pass
    assert rec.llm_events[0]["tag"] == "audit"
    assert rec.counters["x"] == 3 and rec.timers["t"] >= 0


async def test_helpers_noop_without_recorder(metrics_on):
    instrumentation.count("x")
    instrumentation.record_llm_event(kind="call")
    with instrumentation.timed("t"):
        pass  # nothing raised, nothing to assert
