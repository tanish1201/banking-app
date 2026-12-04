"""Account metadata (number, type, owner). Balances are owned by transaction-service so that
money movement stays atomic in a single database."""
import os
import secrets
import uuid
from typing import Literal

import psycopg
from fastapi import Depends, Request
from pydantic import BaseModel

from common import User, call, create_app, current_user, db_check, fail, make_pool

CUSTOMER = os.getenv("CUSTOMER_URL", "http://customer-service:8000")
TXN = os.getenv("TRANSACTION_URL", "http://transaction-service:8000")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id UUID PRIMARY KEY,
  account_number TEXT UNIQUE NOT NULL,
  user_id UUID NOT NULL,
  account_type TEXT NOT NULL CHECK (account_type IN ('SAVINGS','CURRENT')),
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ix_accounts_user ON accounts(user_id);
"""
pool = make_pool(SCHEMA)
app = create_app("account-service", health_check=db_check(pool))


class AccountIn(BaseModel):
    account_type: Literal["SAVINGS", "CURRENT"]


def out(row: dict, balance: str | None = None) -> dict:
    return {"id": str(row["id"]), "account_number": row["account_number"], "user_id": str(row["user_id"]),
            "account_type": row["account_type"], "status": row["status"], "created_at": row["created_at"],
            **({"balance": balance} if balance is not None else {})}


def balances(ids: list[str], request: Request) -> dict:
    if not ids:
        return {}
    r = call("GET", f"{TXN}/internal/balances", request, params=[("ids", i) for i in ids])
    if r.status_code != 200:
        fail(502, "UPSTREAM_ERROR", "Could not read balances from transaction-service")
    return r.json()


@app.post("/accounts", status_code=201)
def open_account(body: AccountIn, request: Request, user: User = Depends(current_user)):
    r = call("GET", f"{CUSTOMER}/customers/me", request)
    if r.status_code == 404:
        fail(400, "PROFILE_REQUIRED", "Create a customer profile (POST /customers) before opening an account")
    if r.status_code != 200:
        fail(502, "UPSTREAM_ERROR", "Could not verify customer profile")
    for _ in range(5):  # retry on the (unlikely) account-number collision
        number = "10" + "".join(secrets.choice("0123456789") for _ in range(8))
        try:
            with pool.connection() as conn:
                row = conn.execute(
                    "INSERT INTO accounts(id,account_number,user_id,account_type) VALUES (%s,%s,%s,%s) RETURNING *",
                    (uuid.uuid4(), number, user.id, body.account_type)).fetchone()
            return out(row, "0.00")
        except psycopg.errors.UniqueViolation:
            continue
    fail(500, "ACCOUNT_NUMBER_EXHAUSTED", "Could not generate a unique account number")


@app.get("/accounts")
def list_accounts(request: Request, user: User = Depends(current_user)):
    with pool.connection() as conn:
        rows = conn.execute("SELECT * FROM accounts WHERE user_id=%s ORDER BY created_at", (user.id,)).fetchall()
    bals = balances([str(r["id"]) for r in rows], request)
    return [out(r, bals.get(str(r["id"]), "0.00")) for r in rows]


@app.get("/accounts/{account_id}")
def get_account(account_id: uuid.UUID, request: Request, user: User = Depends(current_user)):
    with pool.connection() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id=%s", (account_id,)).fetchone()
    if not row:
        fail(404, "ACCOUNT_NOT_FOUND", "Account not found")
    if str(row["user_id"]) != user.id and not user.is_admin:
        fail(403, "FORBIDDEN", "You can only access your own accounts")
    return out(row, balances([str(account_id)], request).get(str(account_id), "0.00"))


@app.get("/internal/accounts/{account_id}")
def internal_account(account_id: uuid.UUID):
    """Service-to-service lookup (not routed by the gateway)."""
    with pool.connection() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE id=%s", (account_id,)).fetchone()
    if not row:
        fail(404, "ACCOUNT_NOT_FOUND", "Account not found")
    return out(row)
