# 02 - LLM Fundamentals in this system

## Concepts
- **Tokens.** Models read and write tokens (sub-word pieces, roughly 4 characters of English each), not
  characters. Cost, latency and limits are all measured in tokens. We chunk documents in tokens
  (`tiktoken`, `cl100k_base`) so chunk sizes match what the model actually sees.
- **Context window.** The maximum number of tokens (prompt plus completion) the model can handle in one
  call. Everything the model "knows" about the request must fit: system prompt, few-shot examples,
  retrieved chunks and the question. `TOP_K × CHUNK_SIZE` is the main driver of prompt size, so these two
  settings trade answer coverage against cost and latency.
- **Hallucination.** A model generates the most plausible continuation, not a checked fact. Without
  the right source text it will still produce fluent, confident and possibly wrong fees, dates or rules.
- **Why grounding matters in a bank.** A wrong fee or eligibility rule is a mis-selling and compliance
  problem. So the assistant:
  - answers **only from retrieved bank documents**;
  - must cite them, and uncited answers are dropped;
  - returns "not found" without calling the model when retrieval finds nothing relevant.

## How the code applies this
| Requirement | Implementation |
|---|---|
| Token logging on every call | `llm.chat()` and `llm.embed()` read `response.usage` and log `prompt_tokens`, `completion_tokens` and `total_tokens`. Each AI response has a `usage` block, the audit log stores the counts, and `GET /ai/usage` totals them |
| Max input size | `MAX_INPUT_CHARS=2000` (about 500 tokens). Longer questions are **rejected** with `400 QUESTION_TOO_LONG`. We reject rather than truncate because a truncated banking question could change its meaning |
| Configurable parameters | `TEMPERATURE`, `TOP_P`, `MAX_OUTPUT_TOKENS` (Q&A), `EXPLAIN_TEMPERATURE`, `EXPLAIN_MAX_OUTPUT_TOKENS`. ADMIN can override them per request for experiments |

**Values per task**
- **Policy Q&A: temperature 0.2, top_p 1.0, max_tokens 500.** We want the same answer every time and
  wording that stays close to the source. 500 tokens is enough for the JSON answer (we ask for at most
  120 words) and stops runaway output. *(Confirm or update from experiment E2.)*
- **Transaction explanation: temperature 0.3, max_tokens 400.** Slightly more natural wording is fine,
  because the facts come from tool data, not from the model.
- **top_p** stays at 1.0. We change only one sampling control (temperature) to keep experiments clean.

## Cost per 1,000 questions
Fill this in from `GET /ai/usage` after running the evaluation set, and use the **current Azure OpenAI
price for your deployed model and region** (Azure pricing page, checked on: ____).

| Item | Value |
|---|---|
| Avg prompt tokens per answered question (`avg_prompt_tokens`) | ____ |
| Avg completion tokens per answered question (`avg_completion_tokens`) | ____ |
| Avg embedding tokens per question | ____ |
| Share of questions that reach the chat model (others are blocked or not-found) | ____ % |
| Chat input price per 1M tokens (model: ____) | $____ |
| Chat output price per 1M tokens | $____ |
| Embedding price per 1M tokens | $____ |

```
cost_per_1000 = 1000 × [ share_llm × (avg_prompt × in_price + avg_completion × out_price)
                         + avg_embedding × emb_price ] / 1,000,000
```
**Result:** $____ per 1,000 questions.

**Design decision driven by the token logs:** _(e.g. "top-k 8 almost doubled prompt tokens with no
accuracy gain in E4, so we kept top-k 4")_.
