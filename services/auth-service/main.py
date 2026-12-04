import datetime as dt
import hashlib
import hmac
import os
import secrets
import uuid

import jwt
import psycopg
from fastapi import Request
from pydantic import BaseModel, Field

from common import correlation_id, create_app, db_check, fail, log, make_pool, publish_events

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_TTL_MINUTES = int(os.getenv("JWT_TTL_MINUTES", "60"))
if len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET must be at least 32 characters")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id UUID PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('CUSTOMER','ADMIN')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now());
"""
pool = make_pool(SCHEMA)
app = create_app("auth-service", health_check=db_check(pool))

EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, iterations, salt, digest = stored.split("$")
    check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(check.hex(), digest)


def create_user(email: str, password: str, role: str) -> dict:
    with pool.connection() as conn:
        return conn.execute(
            "INSERT INTO users(id,email,password_hash,role) VALUES (%s,%s,%s,%s) RETURNING id,email,role,created_at",
            (uuid.uuid4(), email.lower(), hash_password(password), role)).fetchone()


# Seed the ADMIN account from env so the demo works from a clean clone.
if os.getenv("ADMIN_EMAIL") and os.getenv("ADMIN_PASSWORD"):
    try:
        create_user(os.environ["ADMIN_EMAIL"], os.environ["ADMIN_PASSWORD"], "ADMIN")
        log.info("seeded admin user")
    except psycopg.errors.UniqueViolation:
        pass


class Credentials(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=254)
    password: str = Field(min_length=8, max_length=128)


@app.post("/auth/register", status_code=201)
def register(body: Credentials):
    try:
        user = create_user(body.email, body.password, "CUSTOMER")
    except psycopg.errors.UniqueViolation:
        fail(409, "EMAIL_TAKEN", "An account with this email already exists")
    log.info("registered user_id=%s", user["id"])
    return {"user_id": str(user["id"]), "email": user["email"], "role": user["role"]}


@app.post("/auth/login")
def login(body: Credentials):
    with pool.connection() as conn:
        user = conn.execute("SELECT * FROM users WHERE email=%s", (body.email.lower(),)).fetchone()
    if not user or not verify_password(body.password, user["password_hash"]):
        log.warning("failed login attempt")
        fail(401, "INVALID_CREDENTIALS", "Invalid email or password")
    now = dt.datetime.now(dt.timezone.utc)
    token = jwt.encode({"sub": str(user["id"]), "role": user["role"], "email": user["email"], "iss": "bank-auth",
                        "iat": now, "exp": now + dt.timedelta(minutes=JWT_TTL_MINUTES)}, JWT_SECRET, algorithm="HS256")
    try:  # login events are informational; a broker outage must not block login
        publish_events([("user.login", {"event_id": str(uuid.uuid4()), "type": "user.login",
                                        "user_id": str(user["id"]), "occurred_at": now.isoformat(),
                                        "correlation_id": correlation_id.get()})])
    except Exception as e:
        log.warning("could not publish login event: %s", e)
    return {"access_token": token, "token_type": "bearer", "expires_in": JWT_TTL_MINUTES * 60,
            "user_id": str(user["id"]), "role": user["role"]}


@app.get("/auth/validate")
def validate(request: Request):
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        fail(401, "UNAUTHENTICATED", "Missing bearer token")
    try:
        claims = jwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"], issuer="bank-auth")
    except jwt.ExpiredSignatureError:
        fail(401, "TOKEN_EXPIRED", "Token has expired")
    except jwt.InvalidTokenError:
        fail(401, "INVALID_TOKEN", "Token is invalid")
    return {"user_id": claims["sub"], "role": claims["role"], "email": claims["email"]}
