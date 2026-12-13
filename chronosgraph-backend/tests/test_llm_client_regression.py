"""Regression tests pinning the CURRENT behaviour of app.llm.client.generate_completion.

Written before any production change: they must pass on the unmodified module
and keep passing when all new optional flags are left at their defaults.
"""
import hashlib

import pytest

from tests.conftest import FakeRedis, FakeResponse, make_rate_limit_error


async def test_cache_miss_calls_llm_with_pinned_parameters(llm_client, fake_openai, sleeps):
    fake_openai.script = ['{"ok": 1}']
    out = await llm_client.generate_completion("SYS", "USR", response_format={"type": "json_object"})

    assert out == '{"ok": 1}'
    assert len(fake_openai.calls) == 1
    kw = fake_openai.calls[0]
    assert kw["temperature"] == 0.0
    assert kw["model"] == llm_client.settings.llm_model
    assert kw["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "USR"},
    ]
    assert kw["response_format"] == {"type": "json_object"}
    # default artificial throttle is 2.0 s before the outgoing request
    assert sleeps == [2.0]


async def test_response_format_omitted_when_not_requested(llm_client, fake_openai):
    fake_openai.script = ["text"]
    await llm_client.generate_completion("S", "U")
    assert "response_format" not in fake_openai.calls[0]


async def test_result_is_cached_with_24h_ttl_and_hit_skips_llm_and_sleep(llm_client, fake_openai, sleeps):
    fake_openai.script = ["first"]
    a = await llm_client.generate_completion("S", "U")
    assert a == "first"
    key = "llm_cache:" + hashlib.sha256(b"S:::U").hexdigest()
    assert llm_client.hash_prompt("S", "U") == hashlib.sha256(b"S:::U").hexdigest()
    assert (key, 86400) in FakeRedis.set_calls

    sleeps.clear()
    b = await llm_client.generate_completion("S", "U")
    assert b == "first"
    assert len(fake_openai.calls) == 1      # no second LLM call
    assert sleeps == []                      # cache hit: no throttle


async def test_provider_base_urls(llm_client):
    assert llm_client.get_base_url("groq") == "https://api.groq.com/openai/v1"
    assert llm_client.get_base_url("ollama").startswith("http://host.docker.internal")
    assert llm_client.get_base_url("openai") is None


async def test_rate_limit_is_retried_then_succeeds(llm_client, fake_openai, sleeps):
    fake_openai.script = [make_rate_limit_error(), make_rate_limit_error(), "done"]
    out = await llm_client.generate_completion("S", "U2")
    assert out == "done"
    assert len(fake_openai.calls) == 3
    # throttle sleep happens on each attempt + tenacity backoff sleeps in between
    assert sleeps.count(2.0) >= 3


async def test_non_rate_limit_error_is_not_retried(llm_client, fake_openai):
    fake_openai.script = [ValueError("boom")]
    with pytest.raises(ValueError):
        await llm_client.generate_completion("S", "U3")
    assert len(fake_openai.calls) == 1
