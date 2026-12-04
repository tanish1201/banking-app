# Architecture

## 1. Service diagram
```mermaid
flowchart TB
  C[Client: web UI / Postman / scripts] -->|HTTPS + JWT| GW[api-gateway<br/>routing, JWT check, rate limit]
  GW -->|validate token| AUTH[auth-service]
  GW --> CUS[customer-service]
  GW --> ACC[account-service]
  GW --> TXN[transaction-service]
  GW --> NOT[notification-service]
  GW --> DOC[document-service]
  GW --> AI[ai-assistant-service]
  ACC -->|profile exists?| CUS
  ACC -->|balances| TXN
  TXN -->|owner lookup| ACC
  TXN -->|outbox -> transfer.completed| MQ[(RabbitMQ<br/>bank.events)]
  AUTH -->|user.login| MQ
  MQ --> NOT
  DOC --> BLOB[(Azure Blob Storage<br/>bank-policies)]
  AI -->|list/fetch docs| DOC
  AI -->|accounts / statement, as the caller| ACC & TXN
  AI --> VDB[(Qdrant)]
  AI --> AOAI[Azure OpenAI<br/>chat + embeddings]
  AUTH --- DB1[(auth_db)]
  CUS --- DB2[(customer_db)]
  ACC --- DB3[(account_db)]
  TXN --- DB4[(transaction_db)]
  NOT --- DB5[(notification_db)]
  AI --- DB6[(ai_db: audit_log)]
```

## 2. Data ownership
| Service | Owns | Store |
|---|---|---|
| auth-service | users, password hashes (PBKDF2), roles | `auth_db` |
| customer-service | profile, KYC status | `customer_db` |
| account-service | account number, type, owner, status | `account_db` |
| transaction-service | **balances**, ledger, transfer idempotency keys, outbox | `transaction_db` |
| notification-service | notifications | `notification_db` |
| document-service | policy documents | Azure Blob `bank-policies` |
| ai-assistant-service | vectors and chunk metadata; AI audit log | Qdrant; `ai_db` |

There is one Postgres *server*, but each service has its **own database and its own login**. `PUBLIC` connect is
revoked, so no service can read another's data (`infra/postgres/init-databases.sh`). Services exchange
data only through REST APIs or events.

**Why balances live in transaction-service.** A transfer must debit one account and credit another
atomically (B4). If balances lived in account-service, that would be a distributed transaction across
two databases. Keeping the balance next to the ledger makes it a single local ACID transaction.
account-service stays the owner of account *identity* and asks transaction-service for balances.

## 3. Request flow and cross-cutting rules
- **Gateway**: the only port exposed to the host. For every non-public route it calls
  `auth-service /auth/validate`, then forwards `X-User-Id`, `X-Role` and `X-Correlation-Id`. It drops
  any identity headers the client sends. `/internal/*` routes are never exposed.
- **Ownership (B7)**: each service compares the owner of the requested resource with `X-User-Id` and
  returns 403.
- **REST calls** use timeouts (5 s by default) and map failures to structured `503/504` errors.
- **Errors** always look like `{"error": {"code", "message", "correlation_id"}}`.
- **Health**: every service has `GET /health`; Compose health checks gate startup order.
- **Correlation ID**: taken from the request header or generated, then logged as `cid=...` by every
  service and forwarded on REST calls and in RabbitMQ message headers.

## 4. Event flow (B6)
1. `POST /transactions/transfer` runs one DB transaction: claim `request_id`, lock both balance rows in
   a fixed order, debit, credit, write two ledger rows, write the `transfer.completed` event to the **outbox**.
2. A background publisher sends unpublished outbox rows to the `bank.events` topic exchange, using publisher
   confirms and `mandatory=true`. A row is marked published only after the broker confirms it.
3. notification-service consumes from a durable queue, inserts notifications with a unique `event_id`
   (duplicates ignored), then acks.

If notification-service is down, events wait in the durable queue. If RabbitMQ is down, events wait in
the outbox. Either way the transfer API is unaffected.

**Idempotency (B4).** `transfers.request_id` is a primary key, inserted first in the same transaction.
A repeat with the same payload returns the original result (`idempotent_replay: true`). A repeat with a
different payload returns 409. A failed transfer rolls back its key, so it can be retried.

## 5. AI flows
**Ingestion (`POST /ai/ingest`, ADMIN)**
1. List blobs through document-service.
2. Skip any blob whose ETag is already stored.
3. Extract text per page (PDF via pypdf, DOCX, TXT).
4. Chunk by tokens (`tiktoken`) with overlap.
5. Embed in batches of 16.
6. Upsert to Qdrant with deterministic IDs `uuid5(blob_path#page#chunk)` and metadata (document, blob
   path, page, chunk id, upload date, etag).
7. Delete the chunks of any blob that has been removed.

**Q&A (`POST /ai/chat`)**
1. Rate limit, then input-size check.
2. Mask PII.
3. Check for injection, escalation requests, other customers' data, action requests and out-of-scope topics.
4. Embed the question and retrieve the top-k chunks above the threshold. If none pass, return `NOT_FOUND`
   **without calling the chat model**.
5. Build the prompt from a versioned template.
6. Call the chat model in JSON mode, then validate with Pydantic.
7. Keep only sources that were really retrieved. No source, or confidence below 0.3, means no answer.
8. Escalate if confidence is low.
9. Mask PII in the output and add the disclaimer.
10. Write the audit log.

**Transaction explanation (`POST /ai/explain-transactions`)**
1. Load the caller's account list, as the caller.
2. The model calls the tool `get_recent_transactions(account_id)`.
3. The service checks the account is in the caller's list, then calls transaction-service **with the
   caller's identity** (which re-checks ownership).
4. Only the minimised data (last 4 digits, amounts, dates) goes back to the model.

**AI request sequence (policy Q&A)**
```mermaid
sequenceDiagram
  participant C as Client
  participant G as api-gateway
  participant A as auth-service
  participant AI as ai-assistant
  participant Q as Qdrant
  participant O as Azure OpenAI
  participant DB as ai_db (audit)
  C->>G: POST /ai/chat (Bearer JWT)
  G->>A: GET /auth/validate
  A-->>G: user_id, role
  G->>AI: forward + X-User-Id, X-Role, X-Correlation-Id
  AI->>AI: rate limit, size check, mask PII, injection/scope checks
  AI->>O: embed(masked question)
  AI->>Q: top-k search, score >= threshold
  alt no chunk passes
    AI->>DB: audit NOT_FOUND (0 chat tokens)
  else chunks found
    AI->>O: chat (prompt v2, JSON mode)
    AI->>AI: validate JSON, check citations, abstain/escalate
    AI->>DB: audit ANSWERED + tokens + sources
  end
  AI-->>C: answer, sources, confidence, usage, disclaimer
```

## 6. API summary
| Service | Endpoints (via gateway) | Auth |
|---|---|---|
| auth | `POST /auth/register`, `POST /auth/login` | Public |
| customer | `POST /customers`, `GET /customers/me`, `PATCH /customers/{user_id}/kyc` | Customer; KYC update ADMIN |
| account | `POST /accounts`, `GET /accounts`, `GET /accounts/{id}` | Owner or ADMIN |
| transaction | `POST /transactions/deposit`, `/withdraw`, `/transfer`; `GET /accounts/{id}/statement?from=&to=` | Owner or ADMIN |
| notification | `GET /notifications` | Own; ADMIN sees all |
| document | `POST /documents`, `GET /documents`, `GET /documents/{name}`, `DELETE /documents/{name}` | ADMIN |
| ai-assistant | `POST /ai/chat`, `POST /ai/explain-transactions` | Customer |
| ai-assistant | `POST /ai/ingest`, `GET /ai/audit`, `GET /ai/usage`, `GET /ai/collections/{name}` | ADMIN |
| all | `GET /health` | Public |

Internal-only (never routed by the gateway): `GET /internal/accounts/{id}`, `GET /internal/balances`.
Full collection: `postman/bank-genai.postman_collection.json`.

## 7. Security model
| Layer | Control |
|---|---|
| Edge | Only the gateway is published on the host. Infrastructure ports (Qdrant 6333, RabbitMQ 15672) are exposed for the demo only |
| Authentication | Passwords hashed with PBKDF2-SHA256 (200k iterations, random salt); HS256 JWT with 60-minute expiry and issuer check |
| Identity propagation | Gateway validates the token and sets `X-User-Id` / `X-Role`, dropping any client-supplied values. Services trust these headers only because they are unreachable from outside the Docker network |
| Authorisation | Ownership checks in account, transaction and AI tool code; ADMIN-only routes use an `admin_user` dependency |
| Data stores | One login per database, `PUBLIC` connect revoked; containers run as a non-root user |
| Secrets | Only in `.env` (git-ignored); Compose passes each service only the secrets it needs (e.g. only document-service sees the storage connection string) |
| Abuse | Gateway rate limit (120/min per user or IP); AI limit (10/min per user) |

## 8. Failure scenarios
| Failure | Behaviour |
|---|---|
| notification-service down | Transfers still succeed; events wait in the durable queue and are recorded when it returns |
| RabbitMQ down | Transfers still succeed; events wait in the outbox table and are published (with confirms) when the broker returns |
| Same transfer submitted twice (retry, double click) | Second call returns the first result with `idempotent_replay: true`; no second debit |
| Two concurrent opposite transfers | Rows are locked in sorted account-id order, so there is no deadlock; balances never go negative (also a DB `CHECK`) |
| account-service slow or down | Callers time out after 5 s and return a structured `504` or `503`, never hang |
| Azure OpenAI 429 or timeout | Retry with back-off; then `503 AI_UNAVAILABLE`; core banking unaffected |
| Azure Blob unreachable | document-service stays healthy and returns `503 BLOB_STORAGE_UNAVAILABLE` per request |
| Retrieval finds nothing relevant | `NOT_FOUND` without a model call |

## 9. Technology choices
| Need | Choice | Reason |
|---|---|---|
| Services | Python 3.12, FastAPI, Uvicorn | One stack for banking and AI code; native Azure OpenAI, tiktoken and Qdrant clients |
| Relational data | PostgreSQL 16 | Row locks (`FOR UPDATE`, `SKIP LOCKED`) for transfers and the outbox |
| Broker | RabbitMQ 3 (topic exchange, durable queue, publisher confirms) | Reliable delivery with a management UI for the demo |
| Vector DB | Qdrant | Local container, payload filters, dashboard |
| Orchestration | Docker Compose with health checks and `depends_on: service_healthy` | One command, ordered start-up |

## 10. Moving beyond Docker Compose (viva prep)
- **Secrets**: move them to Azure Key Vault with managed identity. Use Entra ID auth for Azure OpenAI and Blob instead of keys.
- **Scaling**:
  - run on AKS or Container Apps;
  - move the in-memory rate limiters to Redis;
  - use one managed Postgres (Flexible Server) per service, or at least separate servers for money data;
  - use Azure Service Bus instead of RabbitMQ.
- **Monitoring**: OpenTelemetry tracing keyed on the correlation ID, and Application Insights dashboards for token spend, error rates and guardrail outcomes.
- **Gateway**: Azure API Management, with JWT validation at the edge.
