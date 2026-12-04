"""Azure OpenAI access: retry with back-off on 429/timeouts, content-filter handling, token logging."""
import logging
import random
import time

from openai import (APIConnectionError, AzureOpenAI, BadRequestError, InternalServerError, RateLimitError)

import config

log = logging.getLogger("llm")
RETRYABLE = (RateLimitError, APIConnectionError, InternalServerError)  # APITimeoutError is an APIConnectionError
_clients: dict[str, AzureOpenAI] = {}


class ContentFiltered(Exception):
    """Azure OpenAI content filter blocked the prompt or the completion."""


class LLMUnavailable(Exception):
    """Retries exhausted (rate limit, timeout or server error)."""


def client(kind: str = "chat") -> AzureOpenAI:
    """'chat' and 'embedding' can point at different Azure OpenAI resources."""
    if kind not in _clients:
        endpoint, key = ((config.EMBEDDING_ENDPOINT, config.EMBEDDING_KEY) if kind == "embedding"
                         else (config.AOAI_ENDPOINT, config.AOAI_KEY))
        _clients[kind] = AzureOpenAI(azure_endpoint=endpoint, api_key=key, api_version=config.AOAI_API_VERSION,
                                     timeout=config.LLM_TIMEOUT_SECONDS,
                                     max_retries=0)  # we retry ourselves so it is visible and testable
    return _clients[kind]


def is_content_filter(e: BadRequestError) -> bool:
    return getattr(e, "code", None) == "content_filter" or "content_filter" in str(getattr(e, "body", "") or e)


def retry_after(e) -> float | None:
    try:
        return min(float(e.response.headers.get("retry-after")), 30.0)
    except (AttributeError, TypeError, ValueError):
        return None


def with_retry(fn, max_attempts: int | None = None, base_delay: float = 1.0, sleep=time.sleep):
    max_attempts = max_attempts or config.LLM_MAX_RETRIES + 1
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except BadRequestError as e:
            if is_content_filter(e):
                log.warning("content filter triggered on prompt")
                raise ContentFiltered(str(e)) from e
            raise
        except RETRYABLE as e:
            if attempt == max_attempts:
                log.error("LLM call failed after %d attempts: %s", attempt, type(e).__name__)
                raise LLMUnavailable(f"{type(e).__name__} after {attempt} attempts") from e
            delay = retry_after(e) or base_delay * 2 ** (attempt - 1) + random.uniform(0, 0.25)
            log.warning("LLM call failed (%s); retry %d/%d in %.1fs", type(e).__name__, attempt,
                        max_attempts - 1, delay)
            sleep(delay)


def add_usage(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in set(a) | set(b)}


def chat(messages: list, *, temperature: float, top_p: float, max_tokens: int, json_mode=False, tools=None):
    """Returns (message, usage, latency_ms). Usage comes from the API response's usage field."""
    kwargs = dict(model=config.CHAT_DEPLOYMENT, messages=messages, temperature=temperature, top_p=top_p,
                  max_tokens=max_tokens)
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if tools:
        kwargs["tools"] = tools
    t0 = time.perf_counter()
    resp = with_retry(lambda: client().chat.completions.create(**kwargs))
    latency_ms = int((time.perf_counter() - t0) * 1000)
    u = resp.usage
    usage = {"prompt_tokens": u.prompt_tokens, "completion_tokens": u.completion_tokens,
             "total_tokens": u.total_tokens}
    choice = resp.choices[0]
    log.info("chat deployment=%s prompt_tokens=%d completion_tokens=%d total_tokens=%d latency_ms=%d "
             "temperature=%s top_p=%s max_tokens=%d finish_reason=%s", config.CHAT_DEPLOYMENT,
             u.prompt_tokens, u.completion_tokens, u.total_tokens, latency_ms, temperature, top_p, max_tokens,
             choice.finish_reason)
    if choice.finish_reason == "content_filter":
        raise ContentFiltered("completion was filtered")
    return choice.message, usage, latency_ms


def embed(texts: list[str]) -> tuple[list[list[float]], int]:
    vectors, tokens = [], 0
    for i in range(0, len(texts), 16):
        batch = texts[i:i + 16]
        resp = with_retry(lambda: client("embedding").embeddings.create(model=config.EMBEDDING_DEPLOYMENT,
                                                                        input=batch))
        vectors += [d.embedding for d in resp.data]
        tokens += resp.usage.prompt_tokens
    log.info("embed deployment=%s inputs=%d prompt_tokens=%d", config.EMBEDDING_DEPLOYMENT, len(texts), tokens)
    return vectors, tokens
