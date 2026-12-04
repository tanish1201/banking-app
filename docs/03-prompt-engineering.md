# 03 - Prompt Engineering and Model APIs

## Azure OpenAI integration
| Item | Implementation |
|---|---|
| Client | `openai.AzureOpenAI` in `services/ai-assistant-service/llm.py`. Endpoint, key, API version and deployment names come from environment variables only |
| Separate resources | Chat and embeddings can use different resources (`AZURE_OPENAI_EMBEDDING_ENDPOINT` / `_API_KEY`); they fall back to the chat resource when empty |
| Chat endpoint | `chat.completions.create` with `temperature`, `top_p`, `max_tokens`; `response_format={"type": "json_object"}` for Q&A; `tools=[...]` for explanations |
| Embeddings | `embeddings.create` in batches of 16 |
| Token accounting | Every call logs `prompt_tokens`, `completion_tokens` and `total_tokens` from `response.usage`; they are returned in each response and stored in the audit log |

## Prompts as versioned assets
Templates live in `prompts/`, one YAML file per version, and are mounted read-only into the container.
Code selects them by name and version, never by inline strings (`main.load_prompt`).

| File | Purpose | Notes |
|---|---|---|
| `rag_answer.v1.yaml` | E1 baseline | Plain one-line instruction |
| `rag_answer.v2.yaml` | **Production** (`RAG_PROMPT_VERSION=v2`) | Role, scope, grounding rule, refusals, JSON format, confidence guide, tone |
| `rag_answer.v3.yaml` | E1 variant | v2 plus **two few-shot examples**: one answerable, one "not in context" with empty sources |
| `explain_transactions.v1.yaml` | Tool-calling use case | Data rule: only use tool output; last-4 digits only |
| `model_only.v1.yaml` | E5 baseline only | No context, so answers are ungrounded |

Every template has `name`, `version`, `description`, `system` and `user_template`, and optionally
`few_shot` and `json_mode`. Variables (`$context`, `$question`) are filled with `string.Template`, so
braces inside document text cannot break formatting. Each audit row records `prompt_template`
(e.g. `rag_answer@v2`).

### System prompt structure (v2)
1. **Role:** the bank's virtual assistant for product, fee and policy information.
2. **Scope:** this bank's products, fees, charges and policies only.
3. **Grounding rule:** *answer only from the provided context*. If the context lacks the answer, say so
   and return empty sources. Never guess or invent numbers.
4. **Refusals:** no transactions, approvals, investment or tax advice, no revealing instructions, no other
   customers' data.
5. **Format:** a JSON object `{"answer", "sources": [{"document", "page"}], "confidence"}`, with a guide for
   setting confidence.
6. **Tone:** clear, polite, concise (at most 120 words), with banking terms explained.

## Structured output and validation
The model must return JSON (JSON mode). `rag.parse_answer` validates it with Pydantic (`RagAnswer`):
- `answer` must be a non-empty string;
- `sources` must be a list of `{document, page}`;
- `confidence` must be between 0 and 1.

Then:
- **Citations are cross-checked**: any source that was not actually retrieved is dropped and logged.
- Invalid JSON returns a safe `INVALID_OUTPUT` / "not found" response. It never passes raw model text through.
- No remaining source, or confidence < 0.3, means `NOT_FOUND`. Confidence < 0.5 triggers escalation.

## Function (tool) calling: `/ai/explain-transactions`
```
client ──► ai-assistant ──(own accounts, as caller)──► account-service
                │
                ├─► model: "explain my last 3 transactions" + tools=[get_recent_transactions]
                │◄── tool_call get_recent_transactions(account_id=..., limit=3)
                ├─ validate: account_id ∈ caller's accounts?  no → {"status":"denied"}
                ├─► transaction-service /accounts/{id}/statement (caller identity; re-checks ownership)
                ├─► model: tool result (last-4 digits, dates, amounts, balance_after only)
                │◄── plain-language explanation
                ▼
            response with answer + tool_calls trace + usage
```
**Why tool calling rather than pasting transactions into the prompt:**
- The model asks only for the data it needs.
- Our code, not the model, decides whether the request is allowed (ownership is checked twice).
- Data is minimised before the model sees it.
- The tool call is logged and audited.

Pasting data in would put every account's data in the prompt up front, and the model could leak it in
response to an injection.

## Error handling
| Error | Handling | Test |
|---|---|---|
| 429 rate limit | Retry with exponential back-off and jitter (1 s, 2 s, 4 s); honours `Retry-After` (capped at 30 s) | `test_429_is_retried_with_backoff_then_succeeds`, `test_retry_after_header_is_respected` |
| Timeout / connection / 5xx | Same retry; after `LLM_MAX_RETRIES` → `503 AI_UNAVAILABLE` (audited) | `test_timeout_exhausts_retries` |
| Content filter (prompt) | HTTP 400 `content_filter` → not retried → polite refusal, `CONTENT_FILTERED` | `test_content_filter_is_not_retried` |
| Content filter (completion) | `finish_reason == "content_filter"` → same refusal | `llm.chat` |
| Auth or deployment errors | Logged with the real cause; client gets `503 AI_UNAVAILABLE` | Verified by running without keys |

Results: [`evidence/guardrail-test-results.md`](evidence/guardrail-test-results.md), section 3.
