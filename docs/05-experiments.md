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
- **Runner:** `python eval/run_eval.py <E1..E5|baseline> "note"`. It changes **one variable per run**
  through ADMIN request overrides, leaving everything else at the defaults in `.env`.
- **Automatic scoring:**
  - `correct` means the status matches the expected one *and* every expected keyword appears in the answer;
  - `retrieval_hit_rate` means the expected document was among the retrieved chunks;
  - `format_ok_rate` means the model JSON passed schema validation;
  - average tokens and latency are recorded per run;
  - for E2, `avg_distinct_answers` over 5 repeats (1.0 = perfectly consistent).
- **Log:** a summary row per configuration goes to `eval/experiment_log.csv`, with per-question detail in
  `eval/results/`.
- **Manual review:** for E5, count unsupported statements by reading the answers in the results file.

## Results
Fill in from `eval/experiment_log.csv`.

### E1 - Prompt design (v1 plain, v2 structured, v3 structured + few-shot)
| Config | Accuracy | Format OK | Avg tokens | Notes |
|---|---|---|---|---|
| v1 | | | | |
| v2 | | | | |
| v3 | | | | |
**Conclusion:**

### E2 - Temperature (5 repeats of 5 answerable questions)
| Temperature | Accuracy | Avg distinct answers | Notes |
|---|---|---|---|
| 0.0 | | | |
| 0.3 | | | |
| 0.7 | | | |
| 1.0 | | | |
**Conclusion:**

### E3 - Chunk size (overlap about 13-15%)
| Chunk / overlap | Retrieval hit rate | Accuracy | Avg tokens | Notes |
|---|---|---|---|---|
| 300 / 40 | | | | |
| 600 / 80 | | | | |
| 1000 / 150 | | | | |
**Conclusion:**

### E4 - Top-k
| Top-k | Accuracy | Avg tokens | Avg latency (ms) | Notes |
|---|---|---|---|---|
| 2 | | | | |
| 4 | | | | |
| 8 | | | | |
**Conclusion:**

### E5 - Grounding (RAG vs model only)
| Config | Accuracy | Unsupported statements (manual count) | Unanswerable questions answered anyway | Notes |
|---|---|---|---|---|
| with RAG | | | | |
| model only | | | | |
**Conclusion:**

## Final configuration
| Setting | Value | Evidence |
|---|---|---|
| Prompt version | | E1 |
| Temperature | | E2 |
| Chunk size / overlap | | E3 |
| Top-k | | E4 |
| Similarity threshold | | Tuned so both unanswerable questions return NOT_FOUND while answerable ones still retrieve |
| Grounding | RAG required | E5 |

Committed in `.env.example` and `services/ai-assistant-service/config.py` defaults.
