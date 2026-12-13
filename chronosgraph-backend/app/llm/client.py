import hashlib
import json
import asyncio
import logging
import time
from openai import AsyncOpenAI, RateLimitError
from tenacity import retry, wait_exponential, stop_after_attempt, retry_if_exception_type
from redis.asyncio import Redis

from app.config import settings
from app import instrumentation

logger = logging.getLogger(__name__)

# Configure base URL based on provider
def get_base_url(provider: str) -> str | None:
    if provider.lower() == "groq":
        return "https://api.groq.com/openai/v1"
    elif provider.lower() == "ollama":
        return "http://host.docker.internal:11434/v1"
    # Fallback to default OpenAI URL
    return None

# 24 hour TTL (86400 seconds)
CACHE_TTL = 86400

def hash_prompt(system: str, user: str) -> str:
    """Create a deterministic hash of the prompt for caching."""
    content = f"{system}:::{user}".encode("utf-8")
    return hashlib.sha256(content).hexdigest()

def _before_sleep(retry_state) -> None:
    logger.warning(f"Rate limited. Retrying attempt {retry_state.attempt_number}...")
    # Optional instrumentation: record the backoff separately from API latency.
    sleep_for = getattr(getattr(retry_state, "next_action", None), "sleep", None)
    instrumentation.record_llm_event(kind="retry_wait", retry_wait_seconds=sleep_for)


@retry(
    wait=wait_exponential(multiplier=2, min=2, max=60),
    stop=stop_after_attempt(10),
    retry=retry_if_exception_type(RateLimitError),
    before_sleep=_before_sleep
)
async def generate_completion(system_prompt: str, user_prompt: str, response_format: dict | None = None) -> str:
    """
    Generates a completion from the LLM, wrapped in cache, throttle, and tenacity retries.
    """
    prompt_hash = hash_prompt(system_prompt, user_prompt)
    cache_key = f"llm_cache:{prompt_hash}"

    if not settings.llm_cache_enabled:
        # Cache explicitly disabled (controlled evaluation): never read or write Redis.
        return await _complete(system_prompt, user_prompt, response_format, cache_enabled=False)

    async with Redis.from_url(settings.redis_url, decode_responses=True) as redis_client:
        # 1. Check Cache
        cached_result = await redis_client.get(cache_key)
        if cached_result:
            logger.info("Cache hit for LLM extraction.")
            instrumentation.record_llm_event(
                kind="call", cache_hit=True, cache_enabled=True, api_seconds=None,
                throttle_seconds=0.0, prompt_tokens=None, completion_tokens=None,
                model=settings.llm_model, outcome="cache_hit",
            )
            return cached_result

        # 2-3. Throttle + call LLM
        result = await _complete(system_prompt, user_prompt, response_format, cache_enabled=True)

        # 4. Cache Result with TTL
        await redis_client.set(cache_key, result, ex=CACHE_TTL)

        return result


async def _complete(system_prompt: str, user_prompt: str, response_format: dict | None, cache_enabled: bool) -> str:
    # 2. Throttle
    # Prevent burst spikes by sleeping a small amount before the actual outgoing request
    throttle = settings.llm_throttle_seconds
    if throttle > 0:
        await asyncio.sleep(throttle)

    # 3. Call LLM
    logger.info(f"Calling LLM ({settings.llm_provider} - {settings.llm_model})")

    client_kwargs = {
        "api_key": settings.llm_api_key or "placeholder",
        "base_url": get_base_url(settings.llm_provider),
    }
    if settings.llm_max_retries is not None:
        client_kwargs["max_retries"] = settings.llm_max_retries
    llm_client = AsyncOpenAI(**client_kwargs)

    kwargs = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": 0.0
    }

    if response_format:
        kwargs["response_format"] = response_format

    started = time.perf_counter()
    try:
        response = await llm_client.chat.completions.create(**kwargs)
    except Exception as exc:
        instrumentation.record_llm_event(
            kind="call", cache_hit=False, cache_enabled=cache_enabled,
            api_seconds=time.perf_counter() - started, throttle_seconds=float(throttle),
            prompt_tokens=None, completion_tokens=None, model=settings.llm_model,
            outcome="rate_limited" if isinstance(exc, RateLimitError) else "error",
            error=type(exc).__name__,
        )
        raise
    api_seconds = time.perf_counter() - started
    usage = getattr(response, "usage", None)
    instrumentation.record_llm_event(
        kind="call", cache_hit=False, cache_enabled=cache_enabled,
        api_seconds=api_seconds, throttle_seconds=float(throttle),
        # None (not 0) when the provider reports no usage.
        prompt_tokens=getattr(usage, "prompt_tokens", None) if usage else None,
        completion_tokens=getattr(usage, "completion_tokens", None) if usage else None,
        model=settings.llm_model, outcome="ok",
    )
    return response.choices[0].message.content

