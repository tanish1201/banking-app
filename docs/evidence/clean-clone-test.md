# Clean-clone deployment test

Mandatory gate: *the application can be started locally from a clean clone using the README.*

| Step | Command | Result |
|---|---|---|
| Clone | `git clone https://github.com/tanish1201/banking-app.git` (commit `97ba6dd`) | OK |
| Configure | `cp .env.example .env`, then fill in values (README section 3) | OK |
| Build | `docker compose build --no-cache` (no cached layers) | OK |
| Start | `docker compose up -d` on new, empty volumes | 11/11 containers healthy; Postgres created 6 per-service databases on first start |
| Seed | `python scripts/seed_docs.py` | 5 uploads (201), ingest 200, 10 points |
| Verify | `python scripts/smoke_test.py` | **ALL CHECKS PASSED** (B1-B7 and AI checks) |

Run on 2026-12-04 on Windows Server 2022 with Docker Desktop. The test used a separate Compose project
(`-p bankclean`) so it could not reuse any existing volume, and it was removed afterwards with
`docker compose -p bankclean down -v`.
