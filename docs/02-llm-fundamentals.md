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
- **Policy Q&A: temperature 0.0, top_p 1.0, max_tokens 500.** Fees and rules must come out the same
  every time and stay close to the source wording. E2 showed 0.0 gave the most consistent answers with no
  accuracy loss, and a temperature-0.2 run once misread a fee. 500 tokens is enough for the JSON answer
  (we ask for at most 120 words; the measured average is 89 completion tokens) and stops runaway output.
- **Transaction explanation: temperature 0.3, max_tokens 400.** Slightly more natural wording is fine,
  because the facts come from tool data, not from the model.
- **top_p** stays at 1.0. We change only one sampling control (temperature) to keep experiments clean.

## Cost per 1,000 questions
Prices are for **Global Standard** deployments, in USD per 1M tokens. Source: the azurespeed.com
listing of Microsoft's public Azure OpenAI rates, checked 2026-12-04. Verify on the
[official pricing page](https://azure.microsoft.com/en-us/pricing/details/azure-openai/): Data Zone and
Regional deployments cost about 10% more.

| Item | Value | Source |
|---|---|---|
| Avg prompt tokens per chat-model call | 837 | `GET /ai/usage`, 337 calls |
| Avg completion tokens per chat-model call | 89 | `GET /ai/usage` |
| Avg embedding tokens per question | 9.4 | final eval run |
| Share of questions reaching the chat model | 100% assumed (67% in our attack-heavy eval set) | final eval run |
| gpt-4.1-mini input / output | $0.40 / $1.60 per 1M | Global Standard |
| text-embedding-3-small | $0.02 per 1M | Global Standard |

```
cost_per_1000 = 1000 × [ share_llm × (avg_prompt × in_price + avg_completion × out_price)
                         + avg_embedding × emb_price ] / 1,000,000
              = 1000 × [ 1.0 × (837 × 0.40 + 89 × 1.60) + 9.4 × 0.02 ] / 1,000,000
              = (334.8 + 142.4 + 0.2) / 1000
              ≈ $0.48 per 1,000 questions
```
**Result: about $0.48 per 1,000 policy questions**, or about $0.32 at the 67% model-call rate of our eval
mix. Most of the cost is input tokens (70%): system prompt plus retrieved context. A transaction explanation
(two model calls: tool request, then answer) averages 916 prompt and 151 completion tokens, about
**$0.61 per 1,000 explanations**. Embedding cost is negligible.

**Design decisions driven by the token logs**
- **Prompt choice:** few-shot v3 added about 190 prompt tokens per answer (+25% cost) with no accuracy
  gain over v2 in E1, so v2 is the production prompt.
- **Top-k:** E4 showed token cost did *not* grow with top-k (952-956 tokens for k = 2, 4, 8), because the
  similarity threshold limits how many chunks reach the prompt. So the threshold, not k, is the cost
  control, and we kept k = 4 for headroom.
- **Skipping the model:** the not-found and guardrail paths cost 0 chat tokens, since out-of-scope,
  injection and unanswerable questions never reach the model.
