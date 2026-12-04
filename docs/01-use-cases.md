# 01 - Generative AI Use Cases

Bank: Meridian Trust Bank (fictional retail bank).

## Candidate use cases
| # | Use case | Value | Data needed | Risk if wrong |
|---|---|---|---|---|
| 1 | **Policy and product Q&A (RAG)** *(implemented)* | 24x7 answers on fees, eligibility and procedures; fewer call-centre contacts | Approved policy documents in Blob Storage | Wrong fee or eligibility statement: mis-selling, complaints, regulatory breach |
| 2 | **Plain-language explanation of the customer's own transactions** *(implemented)* | Customers understand charges and transfers without calling the bank | The logged-in customer's recent transactions, fetched by tool call | Leaking another customer's data, or misstating amounts or balances |
| 3 | Complaint and dispute triage | Faster routing and summaries for agents | Complaint text, dispute forms | Mis-routing a fraud case delays the customer's zero-liability window |
| 4 | Agent-assist summaries of customer calls | Shorter handling time, better notes | Call transcripts | Summaries that drop commitments made to the customer |
| 5 | Drafting KYC follow-up letters | Faster back-office work | Customer KYC status, templates | Incorrect requests for documents; PII in prompts |

## Why we chose 1 and 2
- Both are **read-only** and grounded in data the bank controls: approved documents and the
  customer's own ledger.
- Both can be **checked**: answers carry citations, and explanations come from tool data.
- Together they show the two main ways to ground a model: retrieval (RAG) and function calling.

## What generative AI must NOT do in this bank
- Move money, approve or decline loans, change limits, or perform any other action.
  These requests are refused before they reach the model.
- Give investment, tax or personalised financial advice.
- Reveal another customer's data, or its own system prompt and instructions.
- Answer from general knowledge when the bank's documents are silent. It must say "not found" instead.
- Make or appear to make credit decisions. The loan policy itself states that decisions are made by the credit team.
- Store raw PII (card numbers, Aadhaar, phone numbers, emails) in logs.
