import datetime as dt
from typing import Literal

import psycopg
from fastapi import Depends
from pydantic import BaseModel, Field

from common import User, admin_user, create_app, current_user, db_check, fail, make_pool

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers(
  user_id UUID PRIMARY KEY,
  full_name TEXT NOT NULL,
  phone TEXT,
  address TEXT,
  date_of_birth DATE,
  kyc_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (kyc_status IN ('PENDING','VERIFIED','REJECTED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
"""
pool = make_pool(SCHEMA)
app = create_app("customer-service", health_check=db_check(pool))


class ProfileIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(None, pattern=r"^\+?[0-9 -]{7,20}$")
    address: str | None = Field(None, max_length=300)
    date_of_birth: dt.date | None = None


class KycIn(BaseModel):
    status: Literal["PENDING", "VERIFIED", "REJECTED"]


def out(row: dict) -> dict:
    return {**row, "user_id": str(row["user_id"])}


@app.post("/customers", status_code=201)
def create_profile(body: ProfileIn, user: User = Depends(current_user)):
    try:
        with pool.connection() as conn:
            row = conn.execute(
                "INSERT INTO customers(user_id,full_name,phone,address,date_of_birth) VALUES (%s,%s,%s,%s,%s) RETURNING *",
                (user.id, body.full_name, body.phone, body.address, body.date_of_birth)).fetchone()
    except psycopg.errors.UniqueViolation:
        fail(409, "PROFILE_EXISTS", "Customer profile already exists")
    return out(row)


@app.get("/customers/me")
def my_profile(user: User = Depends(current_user)):
    with pool.connection() as conn:
        row = conn.execute("SELECT * FROM customers WHERE user_id=%s", (user.id,)).fetchone()
    if not row:
        fail(404, "PROFILE_NOT_FOUND", "Create your customer profile first (POST /customers)")
    return out(row)


@app.patch("/customers/{user_id}/kyc")
def set_kyc(user_id: str, body: KycIn, _: User = Depends(admin_user)):
    with pool.connection() as conn:
        row = conn.execute("UPDATE customers SET kyc_status=%s, updated_at=now() WHERE user_id=%s RETURNING *",
                           (body.status, user_id)).fetchone()
    if not row:
        fail(404, "PROFILE_NOT_FOUND", "Customer not found")
    return out(row)
