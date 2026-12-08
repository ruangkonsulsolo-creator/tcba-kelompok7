"""Login dashboard: username + password -> token bertanda tangan (HMAC-SHA256), berlaku 12 jam.

- Daftar pengguna disimpan di Key Vault (secret `dashboard-users`) sebagai JSON
  {"username": {"salt": "...", "hash": "..."}}; password di-hash PBKDF2-SHA256 (200.000 iterasi), tidak pernah disimpan polos.
- Kunci penanda tangan token di Key Vault (secret `auth-secret`).
- Keduanya dibaca Function lewat app setting referensi Key Vault: DASHBOARD_USERS, AUTH_SECRET.
- Endpoint data memanggil `require(req)`: tanpa token sah -> HTTP 401.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

TTL = 12 * 3600
ITER = 200_000


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, salt: str) -> str:
    return _b64(hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITER))


def _secret() -> bytes:
    s = os.getenv("AUTH_SECRET", "")
    if len(s) < 16:
        raise RuntimeError("AUTH_SECRET belum diatur")
    return s.encode()


def _users() -> dict:
    try:
        return json.loads(os.getenv("DASHBOARD_USERS", "{}") or "{}")
    except ValueError:
        return {}


def login(username: str, password: str) -> tuple[int, dict]:
    u = (username or "").strip().lower()
    rec = _users().get(u)
    if not rec or not hmac.compare_digest(hash_password(password or "", rec["salt"]), rec["hash"]):
        time.sleep(1.0)  # perlambat tebakan password
        return 401, {"error": "username atau password salah"}
    exp = int(time.time()) + TTL
    body = _b64(json.dumps({"u": u, "exp": exp}).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return 200, {"token": f"{body}.{sig}", "user": u, "expires": exp}


def verify(token: str) -> str | None:
    """Kembalikan username bila token sah dan belum kedaluwarsa."""
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        if data.get("exp", 0) < time.time() or data.get("u") not in _users():
            return None
        return data["u"]
    except Exception:  # noqa: BLE001
        return None


def require(headers) -> str | None:
    h = headers.get("authorization") or headers.get("Authorization") or ""
    return verify(h[7:].strip()) if h.lower().startswith("bearer ") else None
