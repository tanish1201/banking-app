# Demo runbook (D9: 15 minutes + 5 minutes Q&A)

The assessment (section 8) requires the 10-step scenario to run **live, from a clean start, without editing
code**. This runbook covers preparation, the minute-by-minute demo, fallbacks and viva answers.

---

## 1. Preparation journey

### The day before (about 2 hours)
| # | Task | Done when |
|---|---|---|
| 1 | Pre-build images: `docker compose build` | Nothing needs `--build` on demo day |
| 2 | Full check: `docker compose up -d`, then `python scripts/smoke_test.py` (with AI) | `ALL CHECKS PASSED` (proves Azure keys, quota and Blob work) |
| 3 | Take `docs/evidence/screenshots/blob-container.png` in the Azure portal (storage `bankpolicies` → Containers → `bank-policies`) | The last missing evidence screenshot exists |
| 4 | Build the slides (section 5) | 6-7 slides, 3 minutes |
| 5 | **Rehearsal 1**: run section 3 end to end with a timer, from `docker compose down -v` | Under 15 minutes; note where you hesitate |
| 6 | After rehearsal, **delete the demo document** (AI console → Knowledge base → Delete `home-loan-prepayment-policy.txt`) | Blob holds only the 5 base documents |
| 7 | **Rehearsal 2**, speaking the "Say" lines aloud; then delete the demo document again | Smooth, under 14 minutes |
| 8 | Record one clean run (OBS or Xbox Game Bar, Win+Alt+R) | A backup video if the network fails |
| 9 | Read section 6 (viva) aloud twice | You can answer each in 30 seconds |

### 60 minutes before
1. Docker Desktop running; `docker compose ps` works.
2. Check `.env`: `AI_RATE_LIMIT_PER_MINUTE=10` (not 120 from experiments), `GATEWAY_PORT=8090`.
3. Blob holds exactly the 5 base documents; the demo document is **not** there (portal, or `GET /documents`).
4. Internet is stable (Azure OpenAI and Blob are remote). Turn off Windows notifications (Focus assist).
5. Pick passwords for the two demo customers (8+ characters) and keep them on paper, not on screen.

### 15 minutes before: clean start
```bash
cd bank-genai-capstone
docker compose down -v        # wipes Postgres, RabbitMQ and Qdrant: this is the "clean start"
```
Leave it down; step 1 brings it up live.
**Side effects of `down -v`:** audit history, token totals and the E3 experiment collections are gone.
Monitoring shows only today's traffic, and experiment evidence comes from `docs/05-experiments.md` and
`eval/experiment_log.csv`. **Don't use the E3 preset** in the playground (its collections no longer exist).

### Screen layout (open before you start; browser zoom 125%)
| Window / tab | URL or file | Used in step |
|---|---|---|
| Terminal (large font) | repo root | 1 |
| Tab 1, **Customer A** | http://localhost:8090/ | 2, 3, 4, 6-9 |
| Tab 2, **Customer B** | http://localhost:8090/ (typed into a new tab) | 2, 3 |
| Tab 3, **Admin** | http://localhost:8090/ai-console (typed into a new tab) | 1, 5, 9, 10 |
| Tab 4 | http://localhost:6333/dashboard (Qdrant) | 5 |
| Tab 5 | Azure portal → `bankpolicies` → Containers → `bank-policies` | 5 |
| Tab 6 (optional) | http://localhost:15672 (RabbitMQ) | 3 |
| Editor | `docs/05-experiments.md`, `eval/experiment_log.csv` | 10 |
| Slides | | intro and close |

Each tab keeps its own sign-in (sessionStorage is per tab). **Type** the URL into a new tab rather than
opening a link, so the session isn't copied from another tab.

---

## 2. Time plan
| Time | Part |
|---|---|
| 0:00-2:30 | Slides: problem, use cases, architecture, AI flow |
| 2:30-12:30 | Live demo, steps 1-9 (about 1 minute each) |
| 12:30-14:30 | Step 10: token usage, experiments, final configuration |
| 14:30-15:00 | Close: what you would do next |
| 15:00-20:00 | Q&A (section 6) |

AI request budget: Customer A makes 5 AI calls in steps 6-9. The limit is 10 per minute per user, so don't
run the guardrail suite as Customer A during the demo.

---

## 3. The live demo, step by step
The click-by-click presenter script, with what you'll see and what to say at each step, is in
[`demo-walkthrough.md`](demo-walkthrough.md). In brief: compose up and ingest the 5 base documents (10 chunks) →
two customers → deposit 10000, transfer 2500, replay → 403 on B's account → upload and ingest the demo
document (10 → 11 chunks) → Q1 answered with a citation → Q2 not found with no model call → explain
transactions (tool call) → card plus injection, then the audit log → usage, experiment log, final configuration.

---

## 4. If something goes wrong
| Symptom | Do this | Say |
|---|---|---|
| A container isn't healthy after 90 s | `docker compose ps`, then `docker compose restart <service>` | "Health checks gate startup order." |
| AI returns `503 AI_UNAVAILABLE` | Show `ai-console-rag.png` / `ai-console-playground.png` from `docs/evidence/screenshots`, or the backup video | "Retries with back-off ran, then it failed safely; banking is unaffected." |
| `429 AI_RATE_LIMITED` | Wait 60 s, or continue as Customer B | "Per-user AI rate limit: a governance control." |
| Blob upload fails (`503 BLOB_STORAGE_UNAVAILABLE`) | Check network; show the portal; use the Postman *Upload demo document* request | |
| Web UI misbehaves | Postman folders *1 Core banking*, *2 Admin*, *3 AI assistant* cover every step | "Same API underneath." |
| Demo document already in Blob before step 5 | Delete it in Knowledge base, Run ingestion (back to 10), then continue | |

---

## 5. Slides (6-7 slides, about 2.5 minutes)
1. **Title**: Bank application with Gen AI on microservices (name, date).
2. **Problem and use cases**: policy Q&A with citations, transaction explanation; why Gen AI fits (`docs/01-use-cases.md`).
3. **Architecture**: the service diagram from `docs/architecture.md`; data ownership in one line.
4. **AI flow**: guardrails → retrieval → prompt v2 → JSON validation → audit (the sequence diagram).
5. **Experiments**: E1-E5 in one table, plus the final configuration.
6. **Governance**: PII masking, injection block, scope, escalation, audit, rate limit; cost per 1,000 questions.
7. **Live demo** (switch to the browser), then return here for the close.

---

## 6. Viva answers (the instructor's questions, section 10)
**Why does each service own its database? What breaks if two share one?**
Each service has its own database and login, with PUBLIC connect revoked. Sharing couples schemas: one
service's migration breaks another, and a service could bypass the owner's rules (e.g. edit balances
directly). Balances sit in transaction-service so a transfer is one local ACID transaction (`docs/architecture.md` §2).

**How is the transfer idempotent? What if notification-service is down?**
`transfers.request_id` is a primary key inserted first in the same transaction. A repeat returns the
original result (`idempotent_replay: true`); a different payload with the same ID returns 409. The event
is written to an outbox in the same transaction and published with confirms; if notification-service is
down it waits in a durable queue, and duplicates are ignored by `event_id`.

**What is a token, and how did token logs change a design decision?**
A sub-word unit (about 4 characters of English); cost and the context window are counted in tokens. The
logs showed few-shot prompt v3 used about 20% more tokens for the same accuracy, so v2 was chosen. Gating
on the similarity threshold means "not found" answers use 0 chat tokens. Estimate: about $0.48 per 1,000
questions (`docs/02-llm-fundamentals.md`).

**Why this chunk size and overlap?**
E3 compared 300, 600 and 1000 tokens: 300/40 raised the retrieval hit rate from 0.8 to 1.0. Larger chunks
mixed topics, which lowered similarity scores and missed answers (`docs/05-experiments.md`, E3).

**What happens when retrieval returns nothing relevant, and why?**
`NOT_FOUND` without calling the chat model. E5 showed 8 fabricated answers without context and 0 with it.
It is also free. Near-misses that pass the threshold are caught by the abstain rule (confidence < 0.3).

**Function calling vs putting transaction data in the prompt: which is safer?**
With tools the model only *requests* data; our code checks the account belongs to the caller, and
transaction-service checks again. Data is minimised (last 4 digits) and every call is audited. Pasting data
in exposes everything up front, and an injection could make the model leak it.

**Show how guardrails stop an injection. What would still get through?**
Demo step 9: regex patterns run before any model call. Behind them sit the system prompt's rules, JSON-only
output, Pydantic validation and the citation cross-check. **Honest gaps:** paraphrased or obfuscated attacks
(another language, base64, "set aside what you were told earlier"), and indirect injection hidden inside an
uploaded document. Mitigations: Azure AI Content Safety Prompt Shields, an LLM classifier, document scanning
at upload.

**What PII could still end up in logs, and how would you detect it?**
The regexes cover email, card, Aadhaar and Indian phone numbers. They miss names, addresses, PAN, account
numbers under 13 digits and obfuscated forms ("name at gmail dot com"). Detection: a scheduled scan of
`audit_log` and the container logs with a PII detector (Azure AI Language PII or Presidio), alerting on hits.

**How would you move this to a managed environment?**
AKS or Azure Container Apps; secrets in Key Vault with managed identity (Entra ID auth for Azure OpenAI and
Blob, no keys); Postgres Flexible Server per service; Azure Service Bus instead of RabbitMQ; Redis for rate
limits; API Management at the edge; OpenTelemetry and App Insights keyed on the correlation ID
(`docs/architecture.md` §10).
