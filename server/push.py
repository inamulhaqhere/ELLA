"""ELLA · push — reach the phone when the tab is closed.

Approvals, reminders and "the build broke" only matter if they arrive. The service
worker had no push handler at all, so this adds the missing half.

Two honest constraints:

  * VAPID signing is implemented here in pure Python (P-256 ECDSA, ~60 lines of
    arithmetic) instead of pulling in `cryptography` or `pywebpush`.
  * The push itself carries **no payload** — an empty "tickle". Waking the worker
    and letting it fetch `/api/push/pending` needs no aes128gcm encryption, which
    is the part that would have needed a crypto library. Same result, one round
    trip more, zero new dependencies.

Keys live in the SQLite file, so a restart keeps the same VAPID identity and
existing subscriptions keep working.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from typing import Any

import httpx

# ── P-256 ────────────────────────────────────────────────────────────────

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)

COORD_BYTES = 32                      # P-256 coordinate width
SIG_BYTES = COORD_BYTES * 2           # ES256 is r||s
PUB_BYTES = 1 + COORD_BYTES * 2       # uncompressed point: 0x04 || X || Y

Point = tuple[int, int] | None


def _inv(x: int) -> int:
    """Field inverse mod P — for coordinates only."""
    return pow(x % P, P - 2, P)


def _inv_n(x: int) -> int:
    """Scalar inverse mod the curve order — for k and s, never for coordinates."""
    return pow(x % N, N - 2, N)


def point_add(p1: Point, p2: Point) -> Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    if p1[0] == p2[0] and (p1[1] + p2[1]) % P == 0:
        return None
    if p1 == p2:
        lam = (3 * p1[0] * p1[0] + A) * _inv(2 * p1[1]) % P
    else:
        lam = (p2[1] - p1[1]) * _inv(p2[0] - p1[0]) % P
    x = (lam * lam - p1[0] - p2[0]) % P
    return x, (lam * (p1[0] - x) - p1[1]) % P


def point_mul(k: int, p: Point = G) -> Point:
    out: Point = None
    addend = p
    while k > 0:
        if k & 1:
            out = point_add(out, addend)
        addend = point_add(addend, addend)
        k >>= 1
    return out


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64u_dec(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_keypair() -> dict[str, Any]:
    d = secrets.randbelow(N - 1) + 1
    q = point_mul(d)
    assert q is not None
    pub = b"\x04" + q[0].to_bytes(32, "big") + q[1].to_bytes(32, "big")
    return {"d": d, "pub": pub, "pub_b64": _b64u(pub)}


def sign(private: int, message: bytes) -> bytes:
    """ES256: r||s, low-s normalised, as JWS wants it."""
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    k = secrets.randbelow(N - 1) + 1
    rp = point_mul(k)
    assert rp is not None
    r = rp[0] % N
    s = _inv_n(k) * (z + r * private) % N
    if s > N // 2:
        s = N - s
    return r.to_bytes(COORD_BYTES, "big") + s.to_bytes(COORD_BYTES, "big")


def verify(public: bytes, message: bytes, sig: bytes) -> bool:
    """Structural check first: a wrong-shaped key or signature can never verify."""
    if len(sig) != SIG_BYTES or len(public) != PUB_BYTES or public[0] != 4:
        return False
    x = int.from_bytes(public[1:1 + COORD_BYTES], "big")
    y = int.from_bytes(public[1 + COORD_BYTES:], "big")
    r = int.from_bytes(sig[:COORD_BYTES], "big")
    s = int.from_bytes(sig[COORD_BYTES:], "big")
    if not (1 <= r < N and 1 <= s < N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = _inv_n(s)
    u1, u2 = z * w % N, r * w % N
    pt = point_add(point_mul(u1), point_mul(u2, (x, y)))
    return pt is not None and pt[0] % N == r


def vapid_token(private: int, aud: str, sub: str, exp: float | None = None) -> str:
    """The bearer the push service wants: a JWT signed with ES256."""
    head = _b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = _b64u(json.dumps(
        {"aud": aud, "exp": int(exp or time.time() + 12 * 3600), "sub": sub},
        separators=(",", ":"),
    ).encode())
    signing_input = f"{head}.{body}".encode()
    return f"{head}.{body}.{_b64u(sign(private, signing_input))}"


# ── storage ──────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS vapid (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  priv TEXT NOT NULL,
  pub TEXT NOT NULL,
  sub TEXT NOT NULL DEFAULT 'mailto:ella@localhost',
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subs (
  endpoint TEXT PRIMARY KEY,
  p256dh TEXT NOT NULL DEFAULT '',
  auth TEXT NOT NULL DEFAULT '',
  ua TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL,
  fails INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS push_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  tag TEXT NOT NULL DEFAULT '',
  sent INTEGER NOT NULL DEFAULT 0
);
"""


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


async def keys(db, sub: str = "mailto:ella@localhost") -> dict[str, Any]:
    """The one VAPID identity for this install, created on first use."""
    cur = await db.execute("SELECT priv, pub, sub FROM vapid WHERE id=1")
    row = await cur.fetchone()
    if row:
        return {"private": int(row["priv"]), "public": row["pub"], "sub": row["sub"]}
    kp = new_keypair()
    await db.execute(
        "INSERT INTO vapid(id, priv, pub, sub, created) VALUES (1,?,?,?,?)",
        (str(kp["d"]), kp["pub_b64"], sub, time.time()),
    )
    await db.commit()
    return {"private": kp["d"], "public": kp["pub_b64"], "sub": sub}


async def public_key(db) -> str:
    return (await keys(db))["public"]


async def subscribe(db, endpoint: str, p256dh: str = "", auth: str = "", ua: str = "") -> dict[str, Any]:
    await db.execute(
        "INSERT OR REPLACE INTO push_subs(endpoint, p256dh, auth, ua, at, fails) VALUES (?,?,?,?,?,0)",
        (endpoint[:500], p256dh[:200], auth[:100], ua[:160], time.time()),
    )
    await db.commit()
    return {"ok": True, "devices": await count(db)}


async def unsubscribe(db, endpoint: str) -> bool:
    cur = await db.execute("DELETE FROM push_subs WHERE endpoint=?", (endpoint[:500],))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def count(db) -> int:
    cur = await db.execute("SELECT count(*) FROM push_subs")
    return (await cur.fetchone())[0]


async def notify(db, title: str, body: str = "", tag: str = "") -> int:
    """Queue a notification. Delivery happens on the next `flush`."""
    cur = await db.execute(
        "INSERT INTO push_queue(ts, title, body, tag, sent) VALUES (?,?,?,?,0)",
        (time.time(), title[:120], body[:400], tag[:40]),
    )
    await db.commit()
    return cur.lastrowid or 0


async def pending(db, limit: int = 20) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT id, ts, title, body, tag FROM push_queue WHERE sent=0 "
                           "ORDER BY id ASC LIMIT ?", (limit,))
    return [dict(r) for r in await cur.fetchall()]


async def ack(db, ids: list[int]) -> None:
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    await db.execute(f"UPDATE push_queue SET sent=1 WHERE id IN ({marks})", tuple(ids))
    await db.commit()


async def flush(db, timeout: float = 8.0) -> dict[str, Any]:
    """Send an empty tickle to every device; the worker fetches what to show."""
    k = await keys(db)
    cur = await db.execute("SELECT endpoint, fails FROM push_subs")
    subs = [dict(r) for r in await cur.fetchall()]
    if not subs:
        return {"devices": 0, "sent": 0, "gone": 0, "note": "no device subscribed"}
    sent = gone = 0
    async with httpx.AsyncClient(timeout=timeout) as c:
        for s in subs:
            origin = "{u.scheme}://{u.netloc}".format(u=httpx.URL(s["endpoint"]))
            try:
                tok = vapid_token(k["private"], origin, k["sub"])
                r = await c.post(
                    s["endpoint"],
                    headers={
                        "Authorization": f"vapid t={tok}, k={k['public']}",
                        "TTL": "600",
                        "Urgency": "normal",
                        "Content-Length": "0",
                    },
                    content=b"",
                )
                if r.status_code in (200, 201, 202, 204):
                    sent += 1
                elif r.status_code in (404, 410):
                    await unsubscribe(db, s["endpoint"])
                    gone += 1
                else:
                    await db.execute("UPDATE push_subs SET fails=fails+1 WHERE endpoint=?",
                                     (s["endpoint"],))
            except Exception:
                await db.execute("UPDATE push_subs SET fails=fails+1 WHERE endpoint=?", (s["endpoint"],))
    await db.commit()
    return {"devices": len(subs), "sent": sent, "gone": gone}
