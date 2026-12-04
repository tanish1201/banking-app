# Screenshots

| File | Shows | Captured by |
|---|---|---|
| `qdrant-collections.png` | Qdrant: `bank_docs` (10 points, final 300/40 chunking) and the three E3 experiment collections, all green, 1536-dimension cosine vectors | Headless Chrome, live dashboard |
| `qdrant-bank-docs.png` | One `bank_docs` chunk with its metadata: document, blob_path, page, chunk_index, chunk_id, etag, upload_date, ingested_at, chunk_size/overlap | Headless Chrome, live dashboard |
| `rabbitmq-queues.png` | Durable `notification-service` queue, running, nothing backlogged | Headless Chrome, logged into the management UI |
| `compose-ps.png` | All 11 containers healthy; only the gateway (8090) and the demo UIs are published | `docker compose ps` output |
| `ai-chat-citation.png` | Live `/ai/chat` answer: citation, confidence, token usage, prompt version, retrieval scores, disclaimer | Real API response |
| `web-ui.png` | Web UI at the gateway root, after a scripted run: profile, two accounts, deposit, transfer then replay (no second debit), statement, notifications, cited AI answer | Headless Chrome driving the UI |
| `ai-console-rag.png` | AI console: answer inspector with the 7 pipeline steps, settings, tokens, cost and the retrieved chunks (scores, cited marks, text) | Headless Chrome driving the UI |
| `ai-console-tools.png` | Explain-transactions: tool call `get_recent_transactions` with its arguments and result | Headless Chrome |
| `ai-console-guardrails.png` | Guardrail suite 9/9: injection, PII, action, data access, out-of-scope, escalation; blocked requests use 0 model tokens | Headless Chrome |
| `ai-console-playground.png` | E5 live: same question with RAG (INR 5,000, cited) vs without RAG (invents "$500") | Headless Chrome, admin |
| `ai-console-kb.png` | Blob documents with index status, Qdrant collections (production + E3), ingestion form | Headless Chrome, admin |
| `ai-console-monitoring.png` | Usage and cost tiles, outcome breakdown, audit log with row details | Headless Chrome, admin |
| `newman.png` | Postman collection: 42 requests, 22 assertions, 0 failures | newman CLI output |
| `azure-blob-proof.png` | Azure Blob: storage account `bankpolicies` (StorageV2, RA-GRS), private container `bank-policies` with the 5 policy documents, listed live by document-service | Script run inside the container with the app's own credentials (no keys shown) |
| `azure-openai-proof.png` | Azure OpenAI: `gpt-4.1-mini` (2025-04-14) chat and `text-embedding-3-small` (1536 dimensions) calls, HTTP 200 from East US, with token usage | Script run inside ai-assistant-service (no keys shown) |
