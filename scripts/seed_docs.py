"""Upload bank documents to Azure Blob (via document-service) and run ingestion.
Usage: python scripts/seed_docs.py                 # the 5 base documents in sample-docs/
       python scripts/seed_docs.py sample-docs/demo/home-loan-prepayment-policy.txt   # demo step 5
"""
import json
import pathlib
import sys

from bankapi import admin_token, request, upload

ROOT = pathlib.Path(__file__).resolve().parent.parent
files = [pathlib.Path(p) for p in sys.argv[1:]] or sorted((ROOT / "sample-docs").glob("*.txt"))
token = admin_token()
for f in files:
    status, body = upload(token, f)
    print(f"upload {f.name}: {status} {body}")
    if status != 201:
        raise SystemExit(1)
status, report = request("POST", "/ai/ingest", token, body={})
print(f"ingest: {status}")
print(json.dumps(report, indent=2, default=str))
