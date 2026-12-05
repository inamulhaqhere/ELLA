"""Signed updates: a manifest ELLA will only act on if the maths agrees.

The installer and the update payload are hashed; the manifest that names those
hashes is signed with the owner's Ed25519 key. Verification is pure Python so a
Windows box with no extra wheels can still check a signature, and the public
key is pinned in `ELLA_UPDATE_PUBKEY` (base64, 32 bytes) or `var/update_pubkey.txt`.

An update that fails either check is reported as refused, with the reason —
never silently skipped, never applied.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x: int) -> int:
    return pow(x, P - 2, P)


_D = -121665 * _inv(121666) % P
_I = pow(2, (P - 1) // 4, P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(_D * y * y + 1)
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = (x * _I) % P
    if x % 2 != 0:
        x = P - x
    return x


_BY = 4 * _inv(5) % P
_BX = _xrecover(_BY)
_B = (_BX % P, _BY % P, 1, (_BX * _BY) % P)


def _add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = t1 * 2 * _D * t2 % P
    dd = z1 * 2 * z2 % P
    e, f, g, h = b - a, dd - c, dd + c, b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(point, n: int):
    if n == 0:
        return (0, 1, 1, 0)
    q = _mul(point, n // 2)
    q = _add(q, q)
    return _add(q, point) if n & 1 else q


def _decode(s: bytes):
    if len(s) != 32:
        raise ValueError("point must be 32 bytes")
    y = int.from_bytes(s, "little") & ((1 << 255) - 1)
    x = _xrecover(y)
    if (x & 1) != (s[31] >> 7) & 1:
        x = P - x
    if (-x * x + y * y - 1 - _D * x * x * y * y) % P != 0:
        raise ValueError("point not on curve")
    return (x, y, 1, x * y % P)


def _same(p1, p2) -> bool:
    return (p1[0] * p2[2] - p2[0] * p1[2]) % P == 0 and (p1[1] * p2[2] - p2[1] * p1[2]) % P == 0


def verify(pubkey: bytes, message: bytes, signature: bytes) -> bool:
    """True only for a valid Ed25519 signature. Pure Python, no dependencies."""
    if len(pubkey) != 32 or len(signature) != 64:
        return False
    try:
        a = _decode(pubkey)
        r = _decode(signature[:32])
    except ValueError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + pubkey + message).digest(), "little") % L
    return _same(_mul(_B, s), _add(r, _mul(a, h)))


def pubkey() -> bytes | None:
    raw = os.environ.get("ELLA_UPDATE_PUBKEY", "").strip()
    if raw:
        try:
            return base64.b64decode(raw)[:32]
        except Exception:
            return None
    path = Path(os.environ.get("ELLA_UPDATE_PUBKEY_FILE", "var/update_pubkey.txt"))
    if path.exists():
        try:
            return base64.b64decode(path.read_text().strip())[:32]
        except Exception:
            return None
    return None


def current_version() -> str:
    if os.environ.get("ELLA_VERSION"):
        return os.environ["ELLA_VERSION"]
    try:
        return json.loads(Path("package.json").read_text()).get("version", "0.0.0")
    except Exception:
        return "0.0.0"


def _newer(a: str, b: str) -> bool:
    def parts(v: str) -> tuple:
        out = []
        for piece in str(v).lstrip("v").replace("-", ".").split("."):
            out.append(int(piece) if piece.isdigit() else 0)
        return tuple(out + [0, 0, 0])[:4]
    return parts(a) > parts(b)


async def fetch(url: str, timeout: float = 12.0) -> tuple[dict[str, Any], bytes]:
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        r = await client.get(url)
    r.raise_for_status()
    raw = r.content
    try:
        return json.loads(raw), raw
    except ValueError:
        raise ValueError("manifest is not JSON")


async def check(url: str | None = None, platform: str = "win") -> dict[str, Any]:
    """Fetch a manifest, verify its signature, report what would happen."""
    url = url or os.environ.get("ELLA_UPDATE_URL", "")
    if not url:
        return {"ok": False, "reason": "no update URL configured", "current": current_version()}
    key = pubkey()
    if not key:
        return {"ok": False, "reason": "no pinned update public key", "current": current_version()}
    try:
        manifest, raw = await fetch(url)
    except Exception as exc:
        return {"ok": False, "reason": f"manifest fetch failed: {type(exc).__name__}", "current": current_version()}

    sig_b64 = str(manifest.get("signature") or "")
    signed = {k: v for k, v in manifest.items() if k != "signature"}
    body = json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()
    try:
        sig = base64.b64decode(sig_b64)
    except Exception:
        sig = b""
    verified = verify(key, body, sig)
    version = str(manifest.get("version") or "")
    artifact = (manifest.get("platforms") or {}).get(platform) or manifest.get("platforms", {}).get("*") or {}
    newest = _newer(version, current_version())
    return {
        "ok": True, "current": current_version(), "version": version,
        "update_available": bool(newest and verified), "verified": verified,
        "reason": "" if verified else "signature does not match the pinned key",
        "artifact": {"url": artifact.get("url"), "sha256": artifact.get("sha256"),
                     "size": artifact.get("size")},
        "signed_bytes": len(body), "at": time.time(),
    }


async def download_verified(artifact: dict[str, Any], dest: str) -> dict[str, Any]:
    """Fetch the payload and refuse it unless the hash matches the manifest."""
    url = artifact.get("url") or ""
    want = (artifact.get("sha256") or "").lower()
    if not url or not want:
        raise ValueError("artifact needs url and sha256")
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        r = await client.get(url)
        r.raise_for_status()
    data = r.content
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise ValueError(f"sha256 mismatch: {got[:12]} != {want[:12]}")
    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": str(path), "bytes": len(data), "sha256": got, "verified": True}
