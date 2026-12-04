"""Single entry point: routing, JWT validation via auth-service, per-user rate limiting."""
import os
import re
import time
from pathlib import Path

import httpx
from fastapi import Request, Response
from fastapi.responses import FileResponse

from common import correlation_id, create_app, fail, log

AUTH = os.getenv("AUTH_URL", "http://auth-service:8000")
CUSTOMER = os.getenv("CUSTOMER_URL", "http://customer-service:8000")
ACCOUNT = os.getenv("ACCOUNT_URL", "http://account-service:8000")
TXN = os.getenv("TRANSACTION_URL", "http://transaction-service:8000")
NOTIFY = os.getenv("NOTIFICATION_URL", "http://notification-service:8000")
DOCS = os.getenv("DOCUMENT_URL", "http://document-service:8000")
AI = os.getenv("AI_URL", "http://ai-assistant-service:8000")
RATE_LIMIT = int(os.getenv("GATEWAY_RATE_LIMIT_PER_MINUTE", "120"))

# Order matters: the statement path lives under /accounts but belongs to transaction-service.
ROUTES = [
    (re.compile(r"^/accounts/[^/]+/statement$"), TXN),
    (re.compile(r"^/auth(/.*)?$"), AUTH),
    (re.compile(r"^/customers(/.*)?$"), CUSTOMER),
    (re.compile(r"^/accounts(/.*)?$"), ACCOUNT),
    (re.compile(r"^/transactions(/.*)?$"), TXN),
    (re.compile(r"^/notifications(/.*)?$"), NOTIFY),
    (re.compile(r"^/documents(/.*)?$"), DOCS),
    (re.compile(r"^/ai(/.*)?$"), AI),
]  # /internal/* is never routed, so internal endpoints stay private
PUBLIC = {"/auth/register", "/auth/login"}

app = create_app("api-gateway")
client = httpx.AsyncClient()
_windows: dict[str, tuple[int, int]] = {}  # shortcut: in-memory, single gateway instance; use Redis to scale out


def rate_limited(key: str) -> bool:
    minute = int(time.time() // 60)
    start, count = _windows.get(key, (minute, 0))
    if start != minute:
        start, count = minute, 0
    _windows[key] = (start, count + 1)
    return count + 1 > RATE_LIMIT


@app.get("/", include_in_schema=False)
def index():
    """Simple web UI (one static page) that calls the same API as Postman."""
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/ai-console", include_in_schema=False)
def ai_console():
    """AI console: RAG inspector, tool calling, guardrail tests, playground, knowledge base, monitoring."""
    return FileResponse(Path(__file__).parent / "static" / "ai.html")


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    path = "/" + path
    upstream = next((url for pattern, url in ROUTES if pattern.match(path)), None)
    if not upstream:
        fail(404, "NOT_FOUND", f"No route for {path}")

    headers = {"X-Correlation-Id": correlation_id.get()}  # client-supplied X-User-Id/X-Role are dropped
    if request.headers.get("content-type"):
        headers["Content-Type"] = request.headers["content-type"]

    if path in PUBLIC:
        key = f"ip:{request.client.host if request.client else '-'}"
    else:
        auth = request.headers.get("Authorization")
        if not auth:
            fail(401, "UNAUTHENTICATED", "Missing bearer token")
        try:
            r = await client.get(f"{AUTH}/auth/validate", timeout=3,
                                 headers={"Authorization": auth, "X-Correlation-Id": correlation_id.get()})
        except httpx.HTTPError:
            fail(503, "AUTH_UNAVAILABLE", "auth-service is unavailable")
        if r.status_code != 200:
            fail(401, "UNAUTHENTICATED", "Invalid or expired token")
        ident = r.json()
        headers.update({"Authorization": auth, "X-User-Id": ident["user_id"], "X-Role": ident["role"]})
        key = f"user:{ident['user_id']}"

    if rate_limited(key):
        fail(429, "RATE_LIMITED", f"Too many requests; limit is {RATE_LIMIT} per minute")

    timeout = 180.0 if path.startswith(("/ai", "/documents")) else 10.0
    try:
        r = await client.request(request.method, upstream + path, params=request.query_params,
                                 content=await request.body(), headers=headers, timeout=timeout)
    except httpx.TimeoutException:
        fail(504, "UPSTREAM_TIMEOUT", f"Upstream did not respond within {timeout:.0f}s")
    except httpx.HTTPError:
        fail(503, "UPSTREAM_UNAVAILABLE", "Upstream service is unavailable")
    log.info("routed %s %s -> %s (%s)", request.method, path, upstream, r.status_code)
    return Response(content=r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type"))
