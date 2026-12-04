"""Money movement. Balances and the ledger live in ONE database so transfers are atomic.
Idempotency: transfers.request_id is a primary key. Events: transactional outbox -> RabbitMQ."""
import datetime as dt
import os
import threading
import time
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, Query, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from common import (User, call, correlation_id, create_app, current_user, db_check, fail, log, make_pool,
                    publish_events)

ACCOUNT = os.getenv("ACCOUNT_URL", "http://account-service:8000")

SCHEMA = """
CREATE TABLE IF NOT EXISTS balances(
  account_id UUID PRIMARY KEY,
  balance NUMERIC(18,2) NOT NULL DEFAULT 0 CHECK (balance >= 0),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS transactions(
  id BIGSERIAL PRIMARY KEY,
  account_id UUID NOT NULL,
  txn_type TEXT NOT NULL CHECK (txn_type IN ('DEPOSIT','WITHDRAWAL','TRANSFER_IN','TRANSFER_OUT')),
  amount NUMERIC(18,2) NOT NULL CHECK (amount > 0),
  balance_after NUMERIC(18,2) NOT NULL,
  counterparty_account TEXT,
  request_id TEXT,
  description TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ix_txn_account_time ON transactions(account_id, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS transfers(
  request_id TEXT PRIMARY KEY,
  user_id UUID NOT NULL,
  from_account_id UUID NOT NULL,
  to_account_id UUID NOT NULL,
  amount NUMERIC(18,2) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS outbox(
  id BIGSERIAL PRIMARY KEY,
  routing_key TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ);
"""
pool = make_pool(SCHEMA)
app = create_app("transaction-service", health_check=db_check(pool))

Amount = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=2)]


class MoneyIn(BaseModel):
    account_id: uuid.UUID
    amount: Amount
    description: str | None = Field(None, max_length=140)


class TransferIn(BaseModel):
    request_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    amount: Amount
    description: str | None = Field(None, max_length=140)


def get_account(account_id: uuid.UUID, request: Request) -> dict:
    r = call("GET", f"{ACCOUNT}/internal/accounts/{account_id}", request)
    if r.status_code == 404:
        fail(404, "ACCOUNT_NOT_FOUND", f"Account {account_id} not found")
    if r.status_code != 200:
        fail(502, "UPSTREAM_ERROR", "Could not read account from account-service")
    return r.json()


def owned_account(account_id: uuid.UUID, user: User, request: Request) -> dict:
    acc = get_account(account_id, request)
    if acc["user_id"] != user.id and not user.is_admin:
        log.warning("user %s denied access to account %s", user.id, account_id)
        fail(403, "FORBIDDEN", "You can only access your own accounts")
    return acc


def lock_balances(conn, ids: list[uuid.UUID]) -> dict:
    ids = sorted(set(ids))  # fixed lock order prevents deadlocks between opposite transfers
    for i in ids:
        conn.execute("INSERT INTO balances(account_id) VALUES (%s) ON CONFLICT DO NOTHING", (i,))
    rows = conn.execute("SELECT account_id, balance FROM balances WHERE account_id = ANY(%s) "
                        "ORDER BY account_id FOR UPDATE", (ids,)).fetchall()
    return {r["account_id"]: r["balance"] for r in rows}


def set_balance(conn, account_id, balance):
    conn.execute("UPDATE balances SET balance=%s, updated_at=now() WHERE account_id=%s", (balance, account_id))


def add_txn(conn, account_id, txn_type, amount, balance_after, counterparty=None, request_id=None, description=None):
    return conn.execute(
        "INSERT INTO transactions(account_id,txn_type,amount,balance_after,counterparty_account,request_id,description) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (account_id, txn_type, amount, balance_after, counterparty, request_id, description)).fetchone()


def txn_out(row: dict) -> dict:
    return {"id": row["id"], "account_id": str(row["account_id"]), "type": row["txn_type"],
            "amount": str(row["amount"]), "balance_after": str(row["balance_after"]),
            "counterparty_account": row["counterparty_account"], "request_id": row["request_id"],
            "description": row["description"], "created_at": row["created_at"]}


def insufficient(balance, amount):
    fail(400, "INSUFFICIENT_FUNDS", f"Insufficient funds: available balance is {balance}, requested {amount}")


@app.post("/transactions/deposit", status_code=201)
def deposit(body: MoneyIn, request: Request, user: User = Depends(current_user)):
    owned_account(body.account_id, user, request)
    with pool.connection() as conn:  # commits on success, rolls back on exception
        bal = lock_balances(conn, [body.account_id])[body.account_id] + body.amount
        set_balance(conn, body.account_id, bal)
        row = add_txn(conn, body.account_id, "DEPOSIT", body.amount, bal, description=body.description)
    return txn_out(row)


@app.post("/transactions/withdraw", status_code=201)
def withdraw(body: MoneyIn, request: Request, user: User = Depends(current_user)):
    owned_account(body.account_id, user, request)
    with pool.connection() as conn:
        bal = lock_balances(conn, [body.account_id])[body.account_id]
        if bal < body.amount:
            insufficient(bal, body.amount)
        bal -= body.amount
        set_balance(conn, body.account_id, bal)
        row = add_txn(conn, body.account_id, "WITHDRAWAL", body.amount, bal, description=body.description)
    return txn_out(row)


@app.post("/transactions/transfer", status_code=201)
def transfer(body: TransferIn, request: Request, user: User = Depends(current_user)):
    if body.from_account_id == body.to_account_id:
        fail(400, "SAME_ACCOUNT", "Source and destination accounts must differ")
    src = owned_account(body.from_account_id, user, request)
    dst = get_account(body.to_account_id, request)
    with pool.connection() as conn:
        # Claim the request_id first; a concurrent duplicate blocks here until we commit or roll back.
        claimed = conn.execute(
            "INSERT INTO transfers(request_id,user_id,from_account_id,to_account_id,amount) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (request_id) DO NOTHING RETURNING request_id",
            (body.request_id, user.id, body.from_account_id, body.to_account_id, body.amount)).fetchone()
        if not claimed:
            prev = conn.execute("SELECT * FROM transfers WHERE request_id=%s", (body.request_id,)).fetchone()
            same = (str(prev["user_id"]) == user.id and prev["from_account_id"] == body.from_account_id
                    and prev["to_account_id"] == body.to_account_id and prev["amount"] == body.amount)
            if not same:
                fail(409, "IDEMPOTENCY_KEY_REUSED", "request_id was already used for a different transfer")
            rows = conn.execute("SELECT * FROM transactions WHERE request_id=%s ORDER BY id",
                                (body.request_id,)).fetchall()
            log.info("idempotent replay of transfer %s", body.request_id)
            return {"status": "COMPLETED", "idempotent_replay": True, "request_id": body.request_id,
                    "transactions": [txn_out(r) for r in rows]}

        bals = lock_balances(conn, [body.from_account_id, body.to_account_id])
        if bals[body.from_account_id] < body.amount:
            insufficient(bals[body.from_account_id], body.amount)  # rollback also releases the request_id
        new_src = bals[body.from_account_id] - body.amount
        new_dst = bals[body.to_account_id] + body.amount
        set_balance(conn, body.from_account_id, new_src)
        set_balance(conn, body.to_account_id, new_dst)
        debit = add_txn(conn, body.from_account_id, "TRANSFER_OUT", body.amount, new_src,
                        dst["account_number"], body.request_id, body.description)
        credit = add_txn(conn, body.to_account_id, "TRANSFER_IN", body.amount, new_dst,
                         src["account_number"], body.request_id, body.description)
        event = {"event_id": str(uuid.uuid4()), "type": "transfer.completed", "request_id": body.request_id,
                 "from_account_number": src["account_number"], "to_account_number": dst["account_number"],
                 "from_user_id": src["user_id"], "to_user_id": dst["user_id"], "amount": str(body.amount),
                 "occurred_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                 "correlation_id": correlation_id.get()}
        conn.execute("INSERT INTO outbox(routing_key,payload) VALUES (%s,%s)", ("transfer.completed", Jsonb(event)))
    log.info("transfer %s completed amount=%s", body.request_id, body.amount)
    return {"status": "COMPLETED", "idempotent_replay": False, "request_id": body.request_id,
            "transactions": [txn_out(debit), txn_out(credit)]}


@app.get("/accounts/{account_id}/statement")
def statement(account_id: uuid.UUID, request: Request,
              from_date: dt.date | None = Query(None, alias="from"),
              to_date: dt.date | None = Query(None, alias="to"),
              limit: int = Query(100, ge=1, le=500),
              user: User = Depends(current_user)):
    acc = owned_account(account_id, user, request)
    if from_date and to_date and from_date > to_date:
        fail(400, "INVALID_DATE_RANGE", "'from' must be on or before 'to'")
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT * FROM transactions WHERE account_id=%s "
            "AND (%s::date IS NULL OR created_at >= %s::date) "
            "AND (%s::date IS NULL OR created_at < %s::date + 1) "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (account_id, from_date, from_date, to_date, to_date, limit)).fetchall()
        bal = conn.execute("SELECT balance FROM balances WHERE account_id=%s", (account_id,)).fetchone()
    return {"account_id": str(account_id), "account_number": acc["account_number"],
            "from": from_date, "to": to_date, "current_balance": str(bal["balance"] if bal else Decimal("0.00")),
            "transactions": [txn_out(r) for r in rows]}  # balance_after is the running balance


@app.get("/internal/balances")
def internal_balances(ids: list[uuid.UUID] = Query(...)):
    with pool.connection() as conn:
        rows = conn.execute("SELECT account_id, balance FROM balances WHERE account_id = ANY(%s)", (ids,)).fetchall()
    found = {str(r["account_id"]): str(r["balance"]) for r in rows}
    return {str(i): found.get(str(i), "0.00") for i in ids}


def outbox_publisher():
    """At-least-once delivery: an event is marked published only after the broker confirms it."""
    while True:
        try:
            with pool.connection() as conn:
                rows = conn.execute("SELECT id, routing_key, payload FROM outbox WHERE published_at IS NULL "
                                    "ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED").fetchall()
                if rows:
                    publish_events([(r["routing_key"], r["payload"]) for r in rows])
                    conn.execute("UPDATE outbox SET published_at=now() WHERE id = ANY(%s)", ([r["id"] for r in rows],))
                    log.info("published %d outbox event(s)", len(rows))
        except Exception as e:
            log.warning("outbox publish failed, will retry: %s", e)
            time.sleep(4)
        time.sleep(1)


threading.Thread(target=outbox_publisher, daemon=True, name="outbox").start()
