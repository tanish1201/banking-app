"""Service plumbing: correlation IDs, structured JSON errors, /health, identity headers,
REST calls with timeouts, Postgres pool, event publishing.
Each service keeps its own copy of this file so codebases stay independent."""
import contextvars
import json
import logging
import os
import uuid
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

SERVICE = os.getenv("SERVICE_NAME", "service")
EXCHANGE = "bank.events"
correlation_id = contextvars.ContextVar("correlation_id", default="-")


class _CidFilter(logging.Filter):
    def filter(self, record):
        record.cid = correlation_id.get()
        return True


def _setup_logging():
    handler = logging.StreamHandler()
    handler.addFilter(_CidFilter())
    handler.setFormatter(logging.Formatter(
        f"%(asctime)s %(levelname)s service={SERVICE} cid=%(cid)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("pika").setLevel(logging.WARNING)


_setup_logging()
log = logging.getLogger(SERVICE)


def fail(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def error_response(status: int, code: str, message: str) -> JSONResponse:
    cid = correlation_id.get()
    return JSONResponse(status_code=status, headers={"X-Correlation-Id": cid},
                        content={"error": {"code": code, "message": message, "correlation_id": cid}})


def create_app(title: str, health_check=None) -> FastAPI:
    app = FastAPI(title=title)

    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        cid = request.headers.get("X-Correlation-Id") or str(uuid.uuid4())
        token = correlation_id.set(cid)
        try:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error on %s %s", request.method, request.url.path)
                response = error_response(500, "INTERNAL_ERROR", "Unexpected server error")
            response.headers["X-Correlation-Id"] = cid
            if request.url.path != "/health":
                log.info("%s %s -> %s", request.method, request.url.path, response.status_code)
            return response
        finally:
            correlation_id.reset(token)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        d = exc.detail
        if isinstance(d, dict):
            return error_response(exc.status_code, d.get("code", "ERROR"), d.get("message", ""))
        return error_response(exc.status_code, "NOT_FOUND" if exc.status_code == 404 else "ERROR", str(d))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        msg = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return error_response(422, "VALIDATION_ERROR", msg)

    @app.get("/health")
    def health():
        try:
            if health_check:
                health_check()
            return {"service": SERVICE, "status": "UP"}
        except Exception as e:  # report, don't crash
            return JSONResponse(status_code=503, content={"service": SERVICE, "status": "DOWN", "error": str(e)})

    return app


# ---- identity (set by api-gateway after JWT validation; services are not exposed to the host) ----
class User(BaseModel):
    id: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"


def current_user(request: Request) -> User:
    uid, role = request.headers.get("X-User-Id"), request.headers.get("X-Role")
    if not uid or not role:
        fail(401, "UNAUTHENTICATED", "Missing identity; call through the api-gateway with a bearer token")
    return User(id=uid, role=role)


def admin_user(request: Request) -> User:
    user = current_user(request)
    if not user.is_admin:
        fail(403, "FORBIDDEN", "ADMIN role required")
    return user


def forward_headers(request: Request | None) -> dict:
    headers = {"X-Correlation-Id": correlation_id.get()}
    if request is not None:
        for h in ("X-User-Id", "X-Role", "Authorization"):
            if request.headers.get(h):
                headers[h] = request.headers[h]
    return headers


def call(method: str, url: str, request: Request | None = None, timeout: float = 5.0, **kw) -> httpx.Response:
    """Synchronous REST call to another service with a timeout and a clear error on failure."""
    target = urlparse(url).hostname
    try:
        return httpx.request(method, url, headers=forward_headers(request), timeout=timeout, **kw)
    except httpx.TimeoutException:
        fail(504, "UPSTREAM_TIMEOUT", f"{target} did not respond within {timeout}s")
    except httpx.HTTPError as e:
        fail(503, "UPSTREAM_UNAVAILABLE", f"{target} is unavailable: {type(e).__name__}")


# ---- Postgres (only services with a database call this) ----
def make_pool(schema_sql: str):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(os.environ["DATABASE_URL"], kwargs={"row_factory": dict_row},
                          min_size=1, max_size=10, open=True)
    pool.wait(timeout=60)
    with pool.connection() as conn:
        conn.execute(schema_sql)
    return pool


def db_check(pool):
    def check():
        with pool.connection() as conn:
            conn.execute("SELECT 1")
    return check


# ---- RabbitMQ publishing (only services that publish call this) ----
def publish_events(events: list[tuple[str, dict]]):
    """Publish with publisher confirms; mandatory=True makes unroutable messages fail so callers retry."""
    import pika
    conn = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
    try:
        ch = conn.channel()
        ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
        ch.confirm_delivery()
        for routing_key, payload in events:
            ch.basic_publish(
                EXCHANGE, routing_key, json.dumps(payload, default=str).encode(),
                properties=pika.BasicProperties(
                    content_type="application/json", delivery_mode=2,
                    headers={"X-Correlation-Id": payload.get("correlation_id", "-")}),
                mandatory=True)
    finally:
        conn.close()
