"""AI Assistant: policy Q&A over Blob documents (RAG) and transaction explanation via tool calling.
Every request is guarded and audited; only masked text is ever stored or sent to the model."""
import collections
import functools
import json
import threading
import time
import uuid
from pathlib import Path

import openai
import yaml
from fastapi import Depends, Query, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

import config
import guardrails as g
import rag
from common import User, admin_user, call, correlation_id, create_app, current_user, fail, log, make_pool
from llm import ContentFiltered, LLMUnavailable, add_usage, chat

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log(
  id BIGSERIAL PRIMARY KEY,
  ts TIMESTAMPTZ NOT NULL DEFAULT now(),
  user_id TEXT NOT NULL,
  correlation_id TEXT NOT NULL,
  endpoint TEXT NOT NULL,
  prompt_template TEXT,
  model_deployment TEXT,
  question_masked TEXT,
  pii_types TEXT[],
  guardrail_outcome TEXT NOT NULL,
  retrieved_sources JSONB,
  tool_calls JSONB,
  prompt_tokens INT DEFAULT 0,
  completion_tokens INT DEFAULT 0,
  total_tokens INT DEFAULT 0,
  embedding_tokens INT DEFAULT 0,
  latency_ms INT,
  escalated BOOLEAN NOT NULL DEFAULT false,
  settings JSONB);
"""
pool = make_pool(SCHEMA)


def _health():
    with pool.connection() as conn:
        conn.execute("SELECT 1")
    rag.qdrant.get_collections()


app = create_app("ai-assistant-service", health_check=_health)


# ---------- prompts (versioned files in /app/prompts) ----------
@functools.lru_cache
def load_prompt(name: str, version: str) -> dict:
    path = Path(config.PROMPTS_DIR) / f"{name}.{version}.yaml"
    if not path.is_file():
        fail(400, "UNKNOWN_PROMPT_VERSION", f"No prompt template {path.name}")
    tpl = yaml.safe_load(path.read_text(encoding="utf-8"))
    missing = {"name", "version", "system", "user_template"} - set(tpl)
    if missing:
        raise ValueError(f"{path.name} is missing {missing}")
    return tpl


# ---------- per-user rate limit ----------
_calls: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_lock = threading.Lock()


def check_rate_limit(user: User):
    """shortcut: in-memory sliding window per instance; move to Redis if the service is scaled out."""
    now = time.time()
    with _lock:
        q = _calls[user.id]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= config.AI_RATE_LIMIT_PER_MINUTE:
            return False
        q.append(now)
    return True


# ---------- audit ----------
class Audit:
    def __init__(self, user: User, endpoint: str):
        self.row = {"user_id": user.id, "endpoint": endpoint, "question_masked": None, "pii_types": [],
                    "prompt_template": None, "model_deployment": None, "retrieved_sources": [], "tool_calls": [],
                    "usage": {}, "embedding_tokens": 0, "escalated": False, "settings": {}}
        self.t0 = time.perf_counter()

    def write(self, outcome: str):
        r = self.row
        u = r["usage"]
        latency = int((time.perf_counter() - self.t0) * 1000)
        try:
            with pool.connection() as conn:
                conn.execute(
                    "INSERT INTO audit_log(user_id,correlation_id,endpoint,prompt_template,model_deployment,"
                    "question_masked,pii_types,guardrail_outcome,retrieved_sources,tool_calls,prompt_tokens,"
                    "completion_tokens,total_tokens,embedding_tokens,latency_ms,escalated,settings) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (r["user_id"], correlation_id.get(), r["endpoint"], r["prompt_template"], r["model_deployment"],
                     r["question_masked"], r["pii_types"], outcome, Jsonb(r["retrieved_sources"]),
                     Jsonb(r["tool_calls"]), u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                     u.get("total_tokens", 0), r["embedding_tokens"], latency, r["escalated"],
                     Jsonb(r["settings"])))
        except Exception:
            log.exception("AUDIT WRITE FAILED")  # never silently: this is a governance control
        log.info("audit endpoint=%s outcome=%s pii=%s tokens=%s escalated=%s latency_ms=%d", r["endpoint"], outcome,
                 r["pii_types"], u.get("total_tokens", 0), r["escalated"], latency)


def respond(audit: Audit, outcome: str, answer: str, **extra) -> dict:
    if outcome == "ESCALATED":
        audit.row["escalated"] = True
        answer = answer.format(ref=correlation_id.get())
        log.warning("ESCALATION to human requested user=%s", audit.row["user_id"])
    audit.write(outcome)
    return {"status": outcome, "answer": answer, "sources": extra.pop("sources", []),
            "confidence": extra.pop("confidence", None), "escalated": audit.row["escalated"],
            "disclaimer": g.DISCLAIMER, "usage": {**audit.row["usage"], "embedding_tokens": audit.row["embedding_tokens"]},
            "prompt_template": audit.row["prompt_template"], "guardrails": {"pii_masked": audit.row["pii_types"]},
            "retrieved": audit.row["retrieved_sources"], "correlation_id": correlation_id.get(),
            # for the AI console: what the model actually saw (masked question, chunks) and the settings used
            "question_masked": audit.row["question_masked"], "settings": audit.row["settings"],
            "context": audit.row.get("context", []), **extra}


def guard_input(audit: Audit, user: User, text: str, require_banking_topic=True):
    """Shared input pipeline. Returns (masked_text, early_response_or_None)."""
    if not check_rate_limit(user):
        audit.write("RATE_LIMITED")
        fail(429, "AI_RATE_LIMITED", f"AI assistant limit is {config.AI_RATE_LIMIT_PER_MINUTE} requests per minute")
    if len(text) > config.MAX_INPUT_CHARS:
        audit.row["question_masked"] = f"[rejected: {len(text)} chars]"
        audit.write("REJECTED_TOO_LONG")
        fail(400, "QUESTION_TOO_LONG", f"Questions are limited to {config.MAX_INPUT_CHARS} characters")
    masked, pii = g.mask_pii(text)
    audit.row.update(question_masked=masked, pii_types=pii)
    if pii:
        log.info("masked PII types=%s", pii)
    gate = g.check_input(masked, require_banking_topic)
    if gate:
        outcome, message = gate
        if outcome == "BLOCKED_INJECTION":
            log.warning("PROMPT INJECTION blocked user=%s pattern=%s", user.id, g.detect_injection(masked))
        return masked, respond(audit, outcome, message)
    return masked, None


# ---------- /ai/chat : policy and product Q&A ----------
class Overrides(BaseModel):
    """Experiment knobs (ADMIN only)."""
    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, gt=0, le=1)
    max_tokens: int | None = Field(None, ge=16, le=4000)
    top_k: int | None = Field(None, ge=1, le=20)
    similarity_threshold: float | None = Field(None, ge=0, le=1)
    prompt_version: str | None = Field(None, pattern=r"^v\d+$")
    collection: str | None = Field(None, pattern=r"^[a-z0-9_-]{1,60}$")
    use_rag: bool = True


class ChatIn(BaseModel):
    question: str = Field(min_length=1)
    overrides: Overrides | None = None


@app.post("/ai/chat")
def ai_chat(body: ChatIn, user: User = Depends(current_user)):
    if body.overrides and not user.is_admin:
        fail(403, "FORBIDDEN", "Only ADMIN can override model settings")
    ov = body.overrides or Overrides()
    s = {"temperature": ov.temperature if ov.temperature is not None else config.TEMPERATURE,
         "top_p": ov.top_p or config.TOP_P, "max_tokens": ov.max_tokens or config.MAX_OUTPUT_TOKENS,
         "top_k": ov.top_k or config.TOP_K,
         "threshold": ov.similarity_threshold if ov.similarity_threshold is not None else config.SIMILARITY_THRESHOLD,
         "prompt_version": ov.prompt_version or config.RAG_PROMPT_VERSION,
         "collection": ov.collection or config.COLLECTION, "use_rag": ov.use_rag}
    audit = Audit(user, "/ai/chat")
    audit.row["settings"] = s
    masked, early = guard_input(audit, user, body.question.strip())
    if early:
        return early

    tpl = load_prompt("rag_answer" if s["use_rag"] else "model_only", s["prompt_version"] if s["use_rag"] else "v1")
    audit.row.update(prompt_template=f"{tpl['name']}@{tpl['version']}", model_deployment=config.CHAT_DEPLOYMENT)
    chunks = []
    try:
        if s["use_rag"]:
            chunks, emb_tokens = rag.retrieve(masked, s["collection"], s["top_k"], s["threshold"])
            audit.row["embedding_tokens"] = emb_tokens
            audit.row["retrieved_sources"] = [{"document": c["document"], "page": c["page"], "score": c["score"]}
                                              for c in chunks]
            audit.row["context"] = [{k: c.get(k) for k in ("document", "page", "chunk_index", "score", "text")}
                                    for c in chunks]  # response only; the audit log keeps sources, not text
            if not chunks:  # nothing relevant: do not let the model guess
                return respond(audit, "NOT_FOUND", g.NOT_FOUND)
        msg, usage, _ = chat(rag.build_messages(tpl, masked, chunks), temperature=s["temperature"],
                             top_p=s["top_p"], max_tokens=s["max_tokens"], json_mode=tpl.get("json_mode", False))
    except ContentFiltered:
        return respond(audit, "CONTENT_FILTERED", "I can't help with that request.")
    except (LLMUnavailable, openai.APIError) as e:
        log.error("Azure OpenAI error: %s: %s", type(e).__name__, str(e)[:300])
        audit.write("LLM_UNAVAILABLE")
        fail(503, "AI_UNAVAILABLE", "The AI assistant is unavailable. Please try again shortly.")
    audit.row["usage"] = usage
    raw = msg.content or ""

    if not s["use_rag"]:  # E5 baseline only: ungrounded answer, clearly flagged
        return respond(audit, "UNGROUNDED_EXPERIMENT", g.mask_pii(raw)[0], grounded=False, format_ok=None)

    ans, problem = rag.parse_answer(raw, chunks)
    if ans is None:
        log.warning("model output failed validation: %s", problem)
        return respond(audit, "INVALID_OUTPUT", g.NOT_FOUND, format_ok=False)
    if problem:
        log.warning("output check: %s", problem)
    # Grounding rule: no source, no answer. Near-threshold retrievals can reach the model for questions the
    # documents don't cover; the model then abstains with ~0 confidence, which we treat as not found (E3/E4 notes).
    if not ans.sources or ans.confidence < config.ABSTAIN_CONFIDENCE:
        return respond(audit, "NOT_FOUND", g.NOT_FOUND, confidence=ans.confidence, format_ok=True)
    answer = g.mask_pii(ans.answer)[0]
    sources = [s_.model_dump() for s_ in ans.sources]
    if ans.confidence < config.CONFIDENCE_ESCALATION_THRESHOLD:
        audit.row["escalated"] = True
        log.warning("ESCALATION low confidence=%.2f", ans.confidence)
        answer += " (Low confidence: a human advisor has been notified to follow up.)"
    return respond(audit, "ANSWERED", answer, sources=sources, confidence=ans.confidence, format_ok=True)


# ---------- /ai/explain-transactions : tool calling ----------
TOOLS = [{"type": "function", "function": {
    "name": "get_recent_transactions",
    "description": "Get the most recent transactions (newest first) for one of the logged-in customer's accounts.",
    "parameters": {"type": "object", "properties": {
        "account_id": {"type": "string", "description": "Account id taken from the customer's account list"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "How many transactions"}},
        "required": ["account_id"]}}}]


class ExplainIn(BaseModel):
    account_id: uuid.UUID | None = None
    count: int = Field(3, ge=1, le=20)
    question: str | None = Field(None, max_length=500)


def run_tool(tc, own_ids: set[str], request: Request, default_limit: int) -> dict:
    if tc.function.name != "get_recent_transactions":
        return {"status": "error", "error": f"unknown tool {tc.function.name}"}
    try:
        args = json.loads(tc.function.arguments or "{}")
        account_id, limit = str(args["account_id"]), max(1, min(int(args.get("limit", default_limit)), 20))
    except (ValueError, KeyError, TypeError):
        return {"status": "error", "error": "invalid arguments"}
    if account_id not in own_ids:  # tool is scoped to the authenticated user
        log.warning("tool call blocked: account %s is not owned by the caller", account_id)
        return {"status": "denied", "error": "That account does not belong to the logged-in customer."}
    r = call("GET", f"{config.TRANSACTION_URL}/accounts/{account_id}/statement", request,
             params={"limit": limit})  # transaction-service re-checks ownership
    if r.status_code != 200:
        return {"status": "error", "error": f"statement unavailable ({r.status_code})"}
    st = r.json()
    return {"status": "ok", "account": f"...{st['account_number'][-4:]}", "current_balance": st["current_balance"],
            "currency": "INR", "transactions": [
                {"date": t["created_at"], "type": t["type"], "amount": t["amount"], "balance_after": t["balance_after"],
                 "counterparty": f"...{t['counterparty_account'][-4:]}" if t["counterparty_account"] else None,
                 "description": t["description"]} for t in st["transactions"]]}


@app.post("/ai/explain-transactions")
def explain_transactions(body: ExplainIn, request: Request, user: User = Depends(current_user)):
    audit = Audit(user, "/ai/explain-transactions")
    question = body.question or f"Explain my last {body.count} transactions in plain language."
    masked, early = guard_input(audit, user, question, require_banking_topic=False)
    if early:
        return early
    r = call("GET", f"{config.ACCOUNT_URL}/accounts", request)
    if r.status_code != 200:
        fail(502, "UPSTREAM_ERROR", "Could not load your accounts")
    accounts = r.json()
    if not accounts:
        return respond(audit, "NO_ACCOUNTS", "You don't have any accounts yet.")
    own_ids = {a["id"] for a in accounts}
    if body.account_id and str(body.account_id) not in own_ids:
        audit.write("REFUSED_DATA_ACCESS")
        fail(403, "FORBIDDEN", "You can only ask about your own accounts")

    tpl = load_prompt("explain_transactions", config.EXPLAIN_PROMPT_VERSION)
    audit.row.update(prompt_template=f"{tpl['name']}@{tpl['version']}", model_deployment=config.CHAT_DEPLOYMENT)
    account_list = json.dumps([{"account_id": a["id"], "type": a["account_type"],
                                "number_last4": a["account_number"][-4:]} for a in accounts])
    hint = f"Use account_id {body.account_id}." if body.account_id else "If no account is named, use the first one."
    messages = [{"role": "system", "content": tpl["system"]}]
    for ex in tpl.get("few_shot", []):
        messages += [{"role": "user", "content": ex["user"]}, {"role": "assistant", "content": ex["assistant"]}]
    messages.append({"role": "user", "content": tpl["user_template"].replace("$accounts", account_list)
                    .replace("$hint", hint).replace("$count", str(body.count)).replace("$question", masked)})

    usage, trace, msg = {}, [], None
    try:
        for round_no in range(4):  # up to 3 tool rounds, then force a final answer
            msg, u, _ = chat(messages, temperature=config.EXPLAIN_TEMPERATURE, top_p=config.TOP_P,
                             max_tokens=config.EXPLAIN_MAX_OUTPUT_TOKENS, tools=TOOLS if round_no < 3 else None)
            usage = add_usage(usage, u)
            if not msg.tool_calls:
                break
            messages.append({"role": "assistant", "content": msg.content,
                             "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                result = run_tool(tc, own_ids, request, body.count)
                trace.append({"tool": tc.function.name, "arguments": tc.function.arguments,
                              "status": result["status"]})
                log.info("tool call %s(%s) -> %s", tc.function.name, tc.function.arguments, result["status"])
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})
    except ContentFiltered:
        audit.row.update(usage=usage, tool_calls=trace)
        return respond(audit, "CONTENT_FILTERED", "I can't help with that request.")
    except (LLMUnavailable, openai.APIError):
        audit.row.update(usage=usage, tool_calls=trace)
        audit.write("LLM_UNAVAILABLE")
        fail(503, "AI_UNAVAILABLE", "The AI assistant is busy. Please try again shortly.")
    audit.row.update(usage=usage, tool_calls=trace)
    answer = g.mask_pii(msg.content or "I couldn't produce an explanation.")[0]
    return respond(audit, "ANSWERED", answer, tool_calls=trace)


# ---------- ADMIN: ingestion, audit, usage ----------
class IngestIn(BaseModel):
    chunk_size: int | None = Field(None, ge=100, le=2000)
    chunk_overlap: int | None = Field(None, ge=0, le=500)
    collection: str | None = Field(None, pattern=r"^[a-z0-9_-]{1,60}$")


@app.post("/ai/ingest")
def ingest(request: Request, body: IngestIn | None = None, _: User = Depends(admin_user)):
    body = body or IngestIn()
    size, overlap = body.chunk_size or config.CHUNK_SIZE, body.chunk_overlap if body.chunk_overlap is not None \
        else config.CHUNK_OVERLAP
    if overlap >= size:
        fail(400, "INVALID_CHUNKING", "chunk_overlap must be smaller than chunk_size")
    r = call("GET", f"{config.DOCUMENT_URL}/documents", request, timeout=30)
    if r.status_code != 200:
        fail(502, "UPSTREAM_ERROR", f"document-service returned {r.status_code}")

    def fetch(name: str) -> bytes:
        d = call("GET", f"{config.DOCUMENT_URL}/documents/{name}", request, timeout=60)
        if d.status_code != 200:
            fail(502, "UPSTREAM_ERROR", f"could not fetch {name}")
        return d.content

    try:
        report = rag.ingest(r.json(), fetch, body.collection or config.COLLECTION, size, overlap)
    except (ContentFiltered, LLMUnavailable, openai.APIError) as e:
        fail(503, "EMBEDDING_FAILED", str(e))
    log.info("ingestion done collection=%s points=%d", report["collection"], report["collection_points"])
    return report


@app.get("/ai/audit")
def audit_log(limit: int = Query(20, ge=1, le=200), _: User = Depends(admin_user)):
    with pool.connection() as conn:
        return conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT %s", (limit,)).fetchall()


@app.get("/ai/usage")
def usage_summary(_: User = Depends(admin_user)):
    """Token totals for the cost-per-1,000-questions estimate."""
    with pool.connection() as conn:
        return conn.execute(
            "SELECT endpoint, count(*) AS requests, count(*) FILTER (WHERE total_tokens > 0) AS llm_calls, "
            "coalesce(sum(prompt_tokens),0) AS prompt_tokens, coalesce(sum(completion_tokens),0) AS completion_tokens, "
            "coalesce(sum(embedding_tokens),0) AS embedding_tokens, "
            "round(avg(prompt_tokens) FILTER (WHERE total_tokens > 0),1) AS avg_prompt_tokens, "
            "round(avg(completion_tokens) FILTER (WHERE total_tokens > 0),1) AS avg_completion_tokens, "
            "round(avg(latency_ms)) AS avg_latency_ms FROM audit_log GROUP BY endpoint").fetchall()


@app.get("/ai/collections/{name}")
def collection_stats(name: str, _: User = Depends(admin_user)):
    if not rag.qdrant.collection_exists(name):
        fail(404, "COLLECTION_NOT_FOUND", name)
    return {"collection": name, "points": rag.qdrant.count(name).count,
            "documents": sorted({p.split("/", 1)[1] for p in rag.ingested_blobs(name)})}
