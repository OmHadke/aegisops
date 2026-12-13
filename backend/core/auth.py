"""Server-side authentication.

The role is NEVER taken from a client-supplied header. It is bound to a user
record on the server and carried in an HMAC-signed, expiring bearer token.

Configuration (see .env.example):
  AUTH_SECRET     signing key. If unset, a random key is generated per process
                  (tokens then die on restart) and a warning is logged.
  AUTH_USERS_JSON optional JSON: {"username": {"password": "...", "role": "engineer", "display": "Name"}}
                  If unset, DEMO users are seeded. Change them for any real deployment.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time

log = logging.getLogger("aegisops.auth")

TOKEN_TTL_SECONDS = int(os.getenv("AUTH_TOKEN_TTL_SECONDS", "28800"))

_SECRET = os.getenv("AUTH_SECRET") or ""
if not _SECRET:
    _SECRET = secrets.token_hex(32)
    log.warning("AUTH_SECRET not set; using an ephemeral key. Set AUTH_SECRET for stable tokens.")

_DEMO_USERS = {
    "asha": {"password": "ops-demo", "role": "ops_reporter", "display": "Asha (Ops Lead)"},
    "ravi": {"password": "ops-demo", "role": "ops_reporter", "display": "Ravi (Ops)"},
    "priya": {"password": "pm-demo", "role": "product_manager", "display": "Priya (PM)"},
    "eng": {"password": "eng-demo", "role": "engineer", "display": "Eng On-call"},
    "comp": {"password": "comp-demo", "role": "compliance_officer", "display": "Compliance Officer"},
    "admin": {"password": "admin-demo", "role": "admin", "display": "Admin"},
}


def _load_users() -> dict:
    raw = os.getenv("AUTH_USERS_JSON")
    if raw:
        return json.loads(raw)
    log.warning("Using DEMO users with default passwords. Do not deploy like this.")
    return _DEMO_USERS


USERS = _load_users()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sign(payload: str) -> str:
    return _b64(hmac.new(_SECRET.encode(), payload.encode(), hashlib.sha256).digest())


def authenticate(username: str, password: str) -> dict | None:
    user = USERS.get((username or "").lower())
    # compare against a dummy when the user is unknown to keep timing uniform
    expected = user["password"] if user else secrets.token_hex(8)
    if not hmac.compare_digest(expected.encode(), (password or "").encode()) or not user:
        return None
    return {"username": username.lower(), "role": user["role"], "display": user.get("display", username)}


def issue_token(user: dict) -> str:
    body = _b64(json.dumps({**user, "exp": int(time.time()) + TOKEN_TTL_SECONDS}).encode())
    return f"{body}.{_sign(body)}"


def verify_token(token: str) -> dict | None:
    try:
        body, sig = token.split(".", 1)
        if not hmac.compare_digest(sig, _sign(body)):
            return None
        data = json.loads(_unb64(body))
        if int(data["exp"]) < time.time():
            return None
        return data
    except Exception:
        return None


def headers_for(display: str, role: str) -> dict:
    """Test/eval helper: mint a valid signed token for an arbitrary identity.
    Only usable in-process (needs the server secret); it is not exposed over HTTP."""
    tok = issue_token({"username": display.lower(), "role": role, "display": display})
    return {"Authorization": f"Bearer {tok}"}
