"""Error handling for Azure OpenAI: 429 retry with back-off, timeout, content filter."""
import httpx
import pytest
from openai import APITimeoutError, BadRequestError, RateLimitError

from llm import ContentFiltered, LLMUnavailable, with_retry

REQ = httpx.Request("POST", "https://example.openai.azure.com/openai/deployments/chat/chat/completions")


def rate_limit(retry_after=None):
    headers = {"retry-after": str(retry_after)} if retry_after else {}
    return RateLimitError("rate limited", response=httpx.Response(429, request=REQ, headers=headers), body=None)


def test_429_is_retried_with_backoff_then_succeeds():
    calls, sleeps = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise rate_limit()
        return "ok"

    assert with_retry(fn, max_attempts=4, base_delay=1.0, sleep=sleeps.append) == "ok"
    assert len(calls) == 3
    assert sleeps[0] < sleeps[1]  # exponential back-off


def test_retry_after_header_is_respected():
    sleeps = []
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            raise rate_limit(retry_after=7)
        return "ok"

    with_retry(fn, max_attempts=2, sleep=sleeps.append)
    assert sleeps == [7.0]


def test_timeout_exhausts_retries():
    def fn():
        raise APITimeoutError(request=REQ)

    with pytest.raises(LLMUnavailable):
        with_retry(fn, max_attempts=3, sleep=lambda s: None)


def test_content_filter_is_not_retried():
    calls = []

    def fn():
        calls.append(1)
        raise BadRequestError("filtered", response=httpx.Response(400, request=REQ),
                              body={"code": "content_filter", "message": "The response was filtered"})

    with pytest.raises(ContentFiltered):
        with_retry(fn, max_attempts=3, sleep=lambda s: None)
    assert len(calls) == 1
