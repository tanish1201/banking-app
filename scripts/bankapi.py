"""Tiny stdlib HTTP client for the gateway (no pip install needed)."""
import json
import os
import pathlib
import urllib.error
import urllib.request
import uuid

def load_env(path=pathlib.Path(__file__).resolve().parent.parent / ".env") -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


BASE = os.getenv("BASE_URL", f"http://localhost:{load_env().get('GATEWAY_PORT', '8080')}")


def request(method, path, token=None, body=None, raw=None, content_type=None, timeout=180):
    headers = {"X-Correlation-Id": f"script-{uuid.uuid4().hex[:12]}"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if raw is not None:
        data, headers["Content-Type"] = raw, content_type
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, payload = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, payload = e.code, e.read()
    try:
        return status, json.loads(payload) if payload else None
    except json.JSONDecodeError:
        return status, payload.decode(errors="replace")


def login(email, password) -> str:
    status, body = request("POST", "/auth/login", body={"email": email, "password": password})
    if status != 200:
        raise SystemExit(f"login failed for {email}: {status} {body}")
    return body["access_token"]


def admin_token() -> str:
    env = load_env()
    return login(os.getenv("ADMIN_EMAIL", env.get("ADMIN_EMAIL", "admin@bank.local")),
                 os.getenv("ADMIN_PASSWORD", env.get("ADMIN_PASSWORD", "")))


def upload(token, file_path: pathlib.Path):
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_path.name}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + file_path.read_bytes() + \
        f"\r\n--{boundary}--\r\n".encode()
    return request("POST", "/documents", token, raw=body, content_type=f"multipart/form-data; boundary={boundary}")
