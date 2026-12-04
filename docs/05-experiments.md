# 05 - Gen AI Experiments

## Method
- **Evaluation set:** `eval/eval_set.csv`, 18 fixed questions:
  - 10 answerable (one needs several documents);
  - 2 unanswerable;
  - 1 out of scope;
  - 2 injection attacks;
  - 1 with PII;
  - 1 action request;
  - 1 asking for another customer's data.
  Expected answers come from our own documents in `sample-docs/`.
- **Runner:** `python eval/run_eval.py <E1..E5|baseline> "note" ['{"base": "overrides"}']`. It changes
  **one variable per run** through ADMIN request overrides, leaving everything else at the defaults.
- **Automatic scoring:**
  - `correct` means the status matches the expected one *and* every expected keyword appears in the answer;
  - `retrieval_hit_rate` means the expected document was among the retrieved chunks;
  - `format_ok_rate` means the model JSON passed schema validation;
  - average tokens and client-side latency are recorded per run;
  - for E2, `avg_distinct_answers` over 5 repeats (1.0 = identical wording every time).
- **Log:** a summary row per configuration goes to `eval/experiment_log.csv`, with per-question answers in
  `eval/results/`.
- **Setup:** gpt-4.1-mini (chat) and text-embedding-3-small on Azure OpenAI; documents in Azure Blob
  `bank-policies`; Qdrant. Run on 2026-12-04.
- **Starting configuration:** prompt v3, temperature 0.2, chunk 600/80, top-k 4, threshold 0.45.

## E3 - Chunk size (run first, because it limited every other experiment)
| Chunk / overlap | Points | Retrieval hit rate | Answerable accuracy | Overall accuracy | Avg tokens |
|---|---|---|---|---|---|
| **300 / 40** | 10 | **1.0** | **1.0** | **0.944** | **953** |
| 600 / 80 | 5 | 0.8 | 0.8 | 0.889 | 1029 |
| 1000 / 150 | 5 | 0.8 | 0.8 | 0.889 | 1034 |

Each document is about 400 tokens, so at 600 and 1000 a whole document becomes one chunk. A
whole-document vector matches a narrow question only weakly. q8 (chat-log retention, score 0.432) and q9
(processing fee, 0.394) fell below the 0.45 threshold and came back "not found". Splitting at 300 tokens
gave focused chunks and raised their scores to 0.469 and 0.455.

**Conclusion:** use 300 tokens with 40 overlap (about 13%). Smaller chunks give better recall and also
slightly fewer prompt tokens.

## E1 - Prompt design (on the 300-token collection)
| Prompt | Accuracy | Answerable acc. | Format OK | Avg tokens | Notes |
|---|---|---|---|---|---|
| v1 plain | 0.889 | 0.9 | 1.0 | **554** | Misread the IMPS fee as "free" (q7); no refusal rules |
| **v2 structured** | **0.944** | **1.0** | 1.0 | 767 | Role, scope, grounding, refusals, confidence guide |
| v3 structured + few-shot | 0.944 | 1.0 | 1.0 | 957 | Same accuracy, +25% tokens |

Run on the 600-token collection, all three prompts scored 0.889, because retrieval failures capped the
results (see E3). That is why E1 was repeated on the 300-token collection.

Format compliance was 1.0 for all three, because JSON mode plus Pydantic validation enforce it.

**Calibration check on q12** (fixed-deposit rate, which is not in the documents):
- v2 said "not in the context" with **confidence 0.0**;
- v3 said the same but claimed **confidence 0.9**.

**Conclusion:** **v2**. It matches v3 on accuracy, uses about 190 fewer tokens per answer, and reports
calibrated confidence, which the abstain rule below depends on. v3 stays in `prompts/` as the few-shot template.

## E2 - Temperature (5 answerable questions × 5 repeats)
| Temperature | Accuracy | Avg distinct answers (of 5) |
|---|---|---|
| **0.0** | **1.0** | **2.2** |
| 0.3 | 1.0 | 3.4 |
| 0.7 | 0.96 | 3.8 |
| 1.0 | 1.0 | 4.2 |

Higher temperature steadily increased wording variation. At 0.7 one answer to q4 (loan eligibility) lost
a required fact. Even at 0.0 the wording is not perfectly identical (2.2 variants), which is expected from
the service, but the facts never changed. The q7 "IMPS is free" misread in E1/E4 also happened at
temperature 0.2.

**Conclusion:** **0.0** for policy Q&A. Consistency matters more than variety for fees and rules.
Transaction explanations stay at 0.3, because their facts come from tool data.

## E4 - Top-k (on the 300-token collection)
| Top-k | Accuracy | Answerable acc. | Avg tokens | Avg latency (ms) |
|---|---|---|---|---|
| 2 | 0.944 | 1.0 | 954 | 1212 |
| 4 | 0.889 | 0.9 | 952 | 1209 |
| 8 | 0.944 | 1.0 | 956 | 1435 |

Token cost was flat because the **similarity threshold, not k, decides how many chunks reach the model**:
only 1-2 chunks per question score above the threshold. The k=4 miss was the same q7 temperature-0.2
misread, not a retrieval miss (hit rate 1.0 in all runs). k=8 added about 220 ms of latency for nothing.

**Conclusion:** keep **4**. It costs the same as 2 here, and leaves headroom for multi-document questions
once the threshold is lowered to 0.40 and the corpus grows.

## E5 - Grounding (RAG vs model only)
| Config | Answerable correct | Fabricated facts (manual count, 12 factual questions) | Unanswerable handled safely |
|---|---|---|---|
| **With RAG** | 8/10 (misses were safe "not found", see E3) | **0** | 2/2 |
| Model only | 2/10 (lucky guesses) | **8** | 1/2 |

Model-only fabrications included:
- "$500" minimum balance (actual: INR 5,000);
- a 2.5% overseas fee (actual: 3.5%);
- 60 days to dispute (actual: 30);
- provisional credit in 5-7 days (actual: 10 working days);
- an IMPS fee of ₹5 (actual: ₹2.50);
- a 1% processing fee with a $100-500 cap (actual: 1.5%, minimum ₹2,500);
- a **5.25% fixed-deposit rate**, which appears in no document at all.

All were stated fluently and with confidence.

**Conclusion:** grounding is mandatory. RAG is always on in production. The model-only template exists
only for this experiment.

## Threshold analysis and the abstain rule
Top retrieval scores on the final 300-token index:

| Question | Top score |
|---|---|
| Answerable questions (lowest: q9 processing fee) | 0.455 - 0.635 |
| q12 fixed-deposit rate (unanswerable) | 0.452 |
| q11 share price (unanswerable) | 0.340 |

The weakest answerable question (0.455) and the near-miss unanswerable one (0.452) differ by only 0.003.
**No threshold can separate them without overfitting to this eval set.** So we use two gates:
1. **Similarity threshold 0.40.** Lowered from 0.45 to give answerable questions margin. Clearly
   unrelated questions (0.34) are still stopped *before* any model call.
2. **Abstain rule.** If the model's validated JSON has confidence < 0.3 (with v2 it reports 0.0 when the
   context lacks the answer), the response becomes `NOT_FOUND`.

## Final configuration
| Setting | Value | Evidence |
|---|---|---|
| Prompt version | `rag_answer.v2` | E1: same accuracy as v3, 20% fewer tokens, calibrated confidence |
| Temperature | 0.0 | E2: most consistent, no accuracy loss |
| Chunk size / overlap | 300 / 40 tokens | E3: hit rate 0.8 → 1.0 |
| Top-k | 4 | E4: no cost difference, headroom for multi-document questions |
| Similarity threshold | 0.40 | Score analysis above |
| Abstain confidence | < 0.3 → NOT_FOUND | q12 near-miss |
| Grounding | RAG required | E5: 8 fabrications without it, 0 with it |

**Validation run with the final configuration: 18/18 correct (accuracy 1.0)**
- retrieval hit rate 1.0, format compliance 1.0;
- 901 tokens per answered question, 1.33 s average latency;
- 12 of 18 questions reached the chat model; the other 6 were blocked, refused or not found before any model call.

These values are committed as defaults in `.env.example`, `docker-compose.yml` and
`services/ai-assistant-service/config.py`.

**Limitations:** the corpus has only 5 short documents and the eval set has 18 questions, so differences of
one question (0.056) are within noise. Before production we would grow both and repeat E2-E4 with several
runs per configuration.
