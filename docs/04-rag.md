# 04 - Retrieval-Augmented Generation and Vector Database

## Components
| Role | Choice | Why |
|---|---|---|
| Document store | **Azure Blob Storage**, container `bank-policies`, owned by document-service | Mandatory; the only place documents are read from |
| Text extraction | `pypdf` (PDF, per page), `python-docx` (DOCX), UTF-8 text (TXT; form feed = page break) | Page numbers are kept for citations |
| Chunking | `tiktoken` `cl100k_base`, **300 tokens with 40 overlap**, never across pages | Token-based sizes match what the model sees; chosen by E3 |
| Embeddings | Azure OpenAI `text-embedding-3-small` (1536 dimensions) | Cheap ($0.02 per 1M tokens) and accurate enough for policy text |
| Vector database | **Qdrant**, running locally in Docker, cosine distance, keyword index on `blob_path` | Simple API, filterable payloads, dashboard for evidence |
| Chat model | Azure OpenAI `gpt-4.1-mini` | Supports JSON mode and tool calling |

## Ingestion pipeline (`POST /ai/ingest`, ADMIN)
1. **Upload:** `POST /documents` (ADMIN) puts the file in Blob with `uploaded_by` and `uploaded_at` metadata.
2. **List:** ai-assistant asks document-service for blob names and ETags. It never reads another
   service's store directly.
3. **Change detection:** for each blob, compare its ETag with the ETag stored on its chunks in Qdrant.
   - unchanged → skip;
   - changed → delete its old chunks, then re-ingest;
   - blob deleted → delete its chunks.
4. **Extract → chunk → embed** (batches of 16) **→ upsert**, with deterministic IDs
   `uuid5("bank-policies/<name>#p<page>#c<index>")`. Re-running ingestion therefore overwrites instead of
   duplicating.
5. **Metadata per chunk:**
   - `document`, `blob_path`, `page`, `chunk_index`, `chunk_id`;
   - `upload_date` (blob last-modified), `etag`, `ingested_at`;
   - `chunk_size`, `chunk_overlap`;
   - `text`.
6. **Report:** documents added, updated, unchanged or deleted, embedding tokens and the total point count.

Ingestion can also write to a separate collection with different chunking (`{"chunk_size", "chunk_overlap",
"collection"}`). Experiment E3 used this to compare chunk sizes without touching production data.

## Query pipeline (`POST /ai/chat`)
1. Input guardrails: size limit, PII masking, injection, scope (see `06-governance.md`).
2. **Embed** the masked question.
3. **Retrieve** the top-k (4) chunks with `score_threshold` = 0.40.
4. **No chunk above the threshold → return "I could not find this in the bank's documents" without
   calling the chat model** (zero chat tokens).
5. Build the prompt from `rag_answer.v2`. Each chunk is headed `[Source: <document> | page <n>]`.
6. Generate a JSON answer, validate it, and keep only citations that match retrieved chunks.
7. No valid citation, or confidence < 0.3 → the same "not found" response.
8. Return `answer`, `sources` (document + page), `confidence`, `usage`, `retrieved` (with scores) and the
   disclaimer.

## Why the threshold and the abstain rule
Measured top scores on the final index: answerable questions **0.455-0.635**; unanswerable questions
**0.340 and 0.452**. Because one unanswerable question scores almost exactly like the weakest answerable
one, the threshold (0.40) stops clearly unrelated questions cheaply, and the model's own abstention
(confidence 0.0 → not found) handles near-misses. Details: `05-experiments.md`.

## Evidence
[`evidence/rag-evidence.md`](evidence/rag-evidence.md) contains:
- the blob listing;
- a fresh ingestion log;
- proof that re-ingestion does not duplicate;
- Qdrant statistics and the per-chunk metadata;
- 10 test questions with cited answers;
- 2 correct "not found" answers.

Screenshots go in `evidence/screenshots/`.

## Demo: adding a document live
```bash
python scripts/seed_docs.py sample-docs/demo/home-loan-prepayment-policy.txt   # upload + ingest
# Qdrant dashboard: bank_docs grows by the new document's chunks
# POST /ai/chat {"question": "Is there a charge for prepaying a fixed-rate home loan from my own funds?"}
#   expected: "2% of the amount prepaid", cited as home-loan-prepayment-policy.txt p1
```
