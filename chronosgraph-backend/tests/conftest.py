"""Shared test fixtures. No network, no databases: everything external is faked."""
import os
import sys
from pathlib import Path

# Settings() requires these at import time; values are dummies and never used
# to open a connection in unit tests.
_DEFAULTS = {
    "NEO4J_URI": "bolt://unit-test:7687",
    "NEO4J_USER": "neo4j",
    "NEO4J_PASSWORD": "unit-test",
    "POSTGRES_DSN": "postgresql+asyncpg://u:p@unit-test:5432/db",
    "REDIS_URL": "redis://unit-test:6379/0",
    "JWT_SECRET": "unit-test",
    "LLM_API_KEY": "unit-test-key",
    "LLM_MODEL": "test-model",
}
for _k, _v in _DEFAULTS.items():
    os.environ.setdefault(_k, _v)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
import openai
import pytest


class FakeRedis:
    """In-memory stand-in for redis.asyncio.Redis used by app.llm.client."""

    store: dict = {}
    set_calls: list = []

    @classmethod
    def from_url(cls, *_a, **_k):
        return cls()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, key):
        return FakeRedis.store.get(key)

    async def set(self, key, value, ex=None):
        FakeRedis.store[key] = value
        FakeRedis.set_calls.append((key, ex))


class _Usage:
    def __init__(self, p, c):
        self.prompt_tokens, self.completion_tokens, self.total_tokens = p, c, p + c


class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class FakeResponse:
    def __init__(self, content, usage=(11, 7)):
        self.choices = [_Choice(content)]
        self.usage = _Usage(*usage) if usage else None


def make_rate_limit_error():
    req = httpx.Request("POST", "http://fake")
    return openai.RateLimitError("rate limited", response=httpx.Response(429, request=req), body=None)


class FakeOpenAIFactory:
    """Callable replacing AsyncOpenAI. Scripted responses; records every call."""

    def __init__(self):
        self.script = []          # items: str | Exception | FakeResponse
        self.calls = []           # kwargs of chat.completions.create
        self.init_kwargs = []     # kwargs given to AsyncOpenAI(...)

    def __call__(self, **kwargs):
        self.init_kwargs.append(kwargs)
        factory = self

        class _Completions:
            async def create(self, **kw):
                factory.calls.append(kw)
                item = factory.script.pop(0) if factory.script else "{}"
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, FakeResponse):
                    return item
                return FakeResponse(item)

        class _Chat:
            completions = _Completions()

        class _Client:
            chat = _Chat()

        return _Client()


@pytest.fixture
def fake_openai():
    return FakeOpenAIFactory()


@pytest.fixture
def sleeps(monkeypatch):
    """Record (and skip) every asyncio.sleep so tests are fast and observable."""
    import asyncio

    recorded = []

    async def _fake_sleep(delay, *a, **k):
        recorded.append(delay)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    return recorded


@pytest.fixture
def llm_client(monkeypatch, fake_openai, sleeps):
    """app.llm.client wired to the fakes."""
    FakeRedis.store = {}
    FakeRedis.set_calls = []
    import app.llm.client as client

    monkeypatch.setattr(client, "Redis", FakeRedis)
    monkeypatch.setattr(client, "AsyncOpenAI", fake_openai)
    return client
