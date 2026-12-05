"""Shared helpers: geohash and distances, retail name similarity, phone normalisation, Merkle trees, short codes, alert webhooks."""
from __future__ import annotations

import hashlib
import logging
import math
import re
import secrets
import unicodedata
from datetime import datetime
from typing import Any, Iterable, Optional

import httpx

from ..db import Org, session_scope
from ..settings import get_settings

log = logging.getLogger("nxe")
_B32 = "0123456789bcdefghjkmnpqrstuvwxyz"


# ------------------------------------------------------------------ geo
def geohash(lat: float, lon: float, precision: int = 7) -> str:
    lat_r, lon_r = [-90.0, 90.0], [-180.0, 180.0]
    out, bits, ch, even = [], 0, 0, True
    while len(out) < precision:
        rng, val = (lon_r, lon) if even else (lat_r, lat)
        mid = (rng[0] + rng[1]) / 2
        if val >= mid:
            ch = (ch << 1) | 1
            rng[0] = mid
        else:
            ch <<= 1
            rng[1] = mid
        even = not even
        bits += 1
        if bits == 5:
            out.append(_B32[ch])
            bits, ch = 0, 0
    return "".join(out)


def decode(gh: str) -> tuple[float, float, float, float]:
    lat_r, lon_r, even = [-90.0, 90.0], [-180.0, 180.0], True
    for c in gh:
        cd = _B32.index(c)
        for mask in (16, 8, 4, 2, 1):
            rng = lon_r if even else lat_r
            mid = (rng[0] + rng[1]) / 2
            if cd & mask:
                rng[0] = mid
            else:
                rng[1] = mid
            even = not even
    return (lat_r[0] + lat_r[1]) / 2, (lon_r[0] + lon_r[1]) / 2, (lat_r[1] - lat_r[0]) / 2, (lon_r[1] - lon_r[0]) / 2


def geohash_neighbors(gh: str) -> list[str]:
    """The cell and its 8 neighbours, so records either side of a cell edge are still compared."""
    lat, lon, dlat, dlon = decode(gh)
    out = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            out.append(geohash(max(-89.99, min(89.99, lat + dy * dlat * 2)), ((lon + dx * dlon * 2 + 180) % 360) - 180, len(gh)))
    return list(dict.fromkeys(out))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(min(1.0, a)))


def path_km(points: Iterable[Iterable[float]]) -> float:
    pts = [tuple(p) for p in points]
    return sum(haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:]))


# ------------------------------------------------------------------ names and phones
# Words that describe the kind of outlet rather than which outlet it is. "Iya", "Mama", "Alhaji" are kept: they identify.
STOP = {"store", "stores", "shop", "shops", "enterprise", "enterprises", "ent", "ventures", "venture", "nig", "nigeria", "ltd", "limited",
        "and", "co", "company", "provision", "provisions", "supermarket", "mart", "kiosk", "general", "merchant", "merchants", "trading",
        "the", "of", "&", "int", "intl", "global", "services", "plaza", "stall", "no"}


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().replace("'", "")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return " ".join(s.split())


def name_tokens(s: str) -> list[str]:
    """Identifying words only: drops a trailing "(area)" the distributor added, outlet words and their plurals."""
    s = re.sub(r"\([^)]*\)", " ", s or "")
    out = []
    for t in normalize(s).split():
        base = t[:-1] if len(t) > 3 and t.endswith("s") else t
        if t in STOP or base in STOP:
            continue
        out.append(base)
    return out


def jaro_winkler(a: str, b: str) -> float:
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    rng = max(0, max(la, lb) // 2 - 1)
    am, bm = [False] * la, [False] * lb
    m = 0
    for i in range(la):
        for j in range(max(0, i - rng), min(lb, i + rng + 1)):
            if not bm[j] and a[i] == b[j]:
                am[i] = bm[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t = k = 0
    for i in range(la):
        if am[i]:
            while not bm[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    jaro = (m / la + m / lb + (m - t / 2) / m) / 3
    p = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        p += 1
    return jaro + p * 0.1 * (1 - jaro)


def _tok_sim(x: str, y: str) -> float:
    if x == y:
        return 1.0
    if (len(x) == 1 and y.startswith(x)) or (len(y) == 1 and x.startswith(y)):
        return 0.9                                   # an initial: "Iya B." vs "Iya Basira"
    return jaro_winkler(x, y)


def name_similarity(a: str, b: str) -> float:
    """Symmetric best-match token similarity, robust to word order, outlet words, plurals, initials and misspellings."""
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return jaro_winkler(normalize(a), normalize(b))
    s1 = sum(max(_tok_sim(x, y) for y in tb) for x in ta) / len(ta)
    s2 = sum(max(_tok_sim(y, x) for x in ta) for y in tb) / len(tb)
    return round(min(s1, s2) * 0.6 + max(s1, s2) * 0.4, 4)


def phone_norm(p: str, country: str = "234") -> str:
    d = re.sub(r"\D", "", p or "")
    if not d:
        return ""
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("0") and len(d) == 11:
        d = country + d[1:]
    return d if len(d) >= 10 else ""


def mask_phone(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    return f"{d[:4]}•••{d[-4:]}" if len(d) >= 8 else ""


# ------------------------------------------------------------------ hashing / codes
def h(s: str | bytes) -> str:
    return hashlib.sha256(s if isinstance(s, bytes) else s.encode()).hexdigest()


def short_code(prefix: str, n: int = 6) -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return prefix + "-" + "".join(secrets.choice(alphabet) for _ in range(n))


def merkle_leaf(code: str, sku: str, expires: str) -> str:
    return h(f"leaf|{code}|{sku}|{expires}")


def merkle_root_and_levels(leaves: list[str]) -> tuple[str, list[list[str]]]:
    if not leaves:
        return h("empty"), [[]]
    levels = [list(leaves)]
    while len(levels[-1]) > 1:
        cur = levels[-1]
        nxt = [h("node|" + cur[i] + (cur[i + 1] if i + 1 < len(cur) else cur[i])) for i in range(0, len(cur), 2)]
        levels.append(nxt)
    return levels[-1][0], levels


def merkle_proof(levels: list[list[str]], index: int) -> list[tuple[str, str]]:
    """[(side, sibling_hash)] from the leaf up; side is 'L' if the sibling sits on the left."""
    proof = []
    for lvl in levels[:-1]:
        sib = index ^ 1
        sibling = lvl[sib] if sib < len(lvl) else lvl[index]
        proof.append(("L" if sib < index else "R", sibling))
        index //= 2
    return proof


def merkle_verify(leaf: str, proof: list[Any], root: str) -> bool:
    cur = leaf
    for side, sib in proof:
        cur = h("node|" + (sib + cur if side == "L" else cur + sib))
    return cur == root


# ------------------------------------------------------------------ org settings and alerts
DEFAULTS = {"failure_alert_threshold": 0.5, "leak_imbalance_pct": 2.0, "leak_persist_minutes": 3, "volume_tolerance_pct": 0.5,
            "route_corridor_km": 3.0, "stop_minutes": 20, "flare_cap_intensity": 0.5, "carbon_price_usd": 12.0, "theft_threshold": 60,
            "flare_penalty_usd_per_mscf": None, "reporting_currency": "USD", "tco2e_per_mscf": 0.066, "backbill_months": 6,
            "economic_limit_bpd": 10, "archie_rw": 0.05, "tariff_ngn_kwh": {}, "fuel_prices_usd": {}}


def org_settings(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        o = s.get(Org, org_id)
        return {**DEFAULTS, **((o.settings or {}) if o else {})}


def notify(org_id: str, event: str, title: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Send an alert to every webhook the organisation configured for this event. Never raises."""
    hooks = [w for w in (org_settings(org_id).get("alert_webhooks") or []) if isinstance(w, dict) and w.get("url")
             and (not w.get("events") or event in w["events"])]
    out = []
    for w in hooks:
        body = {"text": f"{title}"} if w.get("kind") == "slack" else {"event": event, "title": title, **payload}
        try:
            r = httpx.post(w["url"], json=body, timeout=get_settings().alert_webhook_timeout)
            out.append({"url": w["url"][:60], "status": r.status_code, "at": datetime.utcnow().isoformat()})
        except Exception as e:  # noqa: BLE001 - alerts must never break the pipeline
            log.warning("alert webhook failed: %s", e)
            out.append({"url": w["url"][:60], "error": str(e)[:120]})
    return out


def parse_dt(v: Any) -> Optional[datetime]:
    from datetime import timezone

    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                d = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ signed, hash-chained ledger
def _ledger_key(org_id: str):
    """Each organisation's Ed25519 signing key is derived from the platform secret, so no extra key needs storing; the public
    key is published so anyone holding an export can verify entries without trusting the platform."""
    import hmac as _hmac

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from ..security import secret_key

    seed = _hmac.new(secret_key(), f"ledger:{org_id}".encode(), hashlib.sha256).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def ledger_public_key(org_id: str) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return _ledger_key(org_id).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


def _canon(seq: int, kind: str, ref: str, payload: dict, prev: str, at: str) -> bytes:
    import json as _json

    return _json.dumps({"seq": seq, "kind": kind, "ref": ref, "payload": payload, "prev": prev, "at": at}, sort_keys=True, separators=(",", ":"), default=str).encode()


def ledger_append(s, org_id: str, kind: str, ref: str, payload: dict) -> Any:
    from sqlalchemy import select as _select

    from ..db import LedgerEntry, utcnow

    last = s.execute(_select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq.desc()).limit(1)).scalar_one_or_none()
    seq, prev = (last.seq + 1, last.hash) if last else (1, "0" * 64)
    at = utcnow().replace(microsecond=0)
    body = _canon(seq, kind, ref, payload, prev, at.isoformat())
    e = LedgerEntry(org_id=org_id, seq=seq, kind=kind, ref=ref, payload=payload, prev_hash=prev, hash=h(body),
                    signature=_ledger_key(org_id).sign(body).hex(), created_at=at)
    s.add(e)
    s.flush()
    return e


def ledger_verify(org_id: str) -> dict:
    from cryptography.exceptions import InvalidSignature
    from sqlalchemy import select as _select

    from ..db import LedgerEntry, aware

    pub = _ledger_key(org_id).public_key()
    prev = "0" * 64
    with session_scope() as s:
        rows = s.execute(_select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq)).scalars().all()
        for i, e in enumerate(rows, start=1):
            body = _canon(e.seq, e.kind, e.ref, e.payload, e.prev_hash, aware(e.created_at).isoformat())
            ok = e.seq == i and e.prev_hash == prev and h(body) == e.hash
            try:
                pub.verify(bytes.fromhex(e.signature), body)
            except (InvalidSignature, ValueError):
                ok = False
            if not ok:
                return {"valid": False, "entries": len(rows), "broken_at": e.seq, "public_key": ledger_public_key(org_id)}
            prev = e.hash
        return {"valid": True, "entries": len(rows), "head": prev, "public_key": ledger_public_key(org_id)}
