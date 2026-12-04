# Screenshots

| File | Shows | Captured by |
|---|---|---|
| `qdrant-collections.png` | Qdrant: `bank_docs` (10 points, final 300/40 chunking) and the three E3 experiment collections, all green, 1536-dimension cosine vectors | Headless Chrome, live dashboard |
| `qdrant-bank-docs.png` | One `bank_docs` chunk with its metadata: document, blob_path, page, chunk_index, chunk_id, etag, upload_date, ingested_at, chunk_size/overlap | Headless Chrome, live dashboard |
| `rabbitmq-queues.png` | Durable `notification-service` queue, running, nothing backlogged | Headless Chrome, logged into the management UI |
| `compose-ps.png` | All 11 containers healthy; only the gateway (8090) and the demo UIs are published | `docker compose ps` output |
| `ai-chat-citation.png` | Live `/ai/chat` answer: citation, confidence, token usage, prompt version, retrieval scores, disclaimer | Real API response |
| `web-ui.png` | Web UI at the gateway root, after a scripted run: profile, two accounts, deposit, transfer then replay (no second debit), statement, notifications, cited AI answer | Headless Chrome driving the UI |
| `newman.png` | Postman collection: 42 requests, 22 assertions, 0 failures | newman CLI output |
| `blob-container.png` | **TODO (needs Azure portal sign-in):** storage account `bankpolicies` → Containers → `bank-policies` with the 5 documents | Manual |
