"""Geospatial helpers: geohash, haversine, offline gazetteer of Nigerian (and key global) markets, optional Nominatim."""
from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import Optional

import httpx

from ..settings import get_settings

_B32 = "0123456789bcdefghjkmnpqrstuvwxyz"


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


def geohash_neighbors(gh: str) -> list[str]:
    """The cell and its 8 neighbours (computed by decoding the centre and stepping one cell)."""
    lat, lon, dlat, dlon = decode(gh)
    out = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            out.append(geohash(max(-89.99, min(89.99, lat + dy * dlat * 2)), ((lon + dx * dlon * 2 + 180) % 360) - 180, len(gh)))
    return list(dict.fromkeys(out))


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


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# zone -> (lat, lon, city, base NGN price per m2 for a good-condition flat; used for AVM priors and sample data)
ZONES: dict[str, tuple[float, float, str, float]] = {
    "Ikoyi": (6.4520, 3.4350, "Lagos", 1_450_000), "Victoria Island": (6.4281, 3.4219, "Lagos", 1_250_000),
    "Banana Island": (6.4669, 3.4501, "Lagos", 2_300_000), "Lekki Phase 1": (6.4478, 3.4723, "Lagos", 900_000),
    "Lekki": (6.4698, 3.5852, "Lagos", 520_000), "Ajah": (6.4672, 3.5684, "Lagos", 330_000),
    "Ikeja GRA": (6.5805, 3.3544, "Lagos", 650_000), "Ikeja": (6.6018, 3.3515, "Lagos", 420_000),
    "Yaba": (6.5095, 3.3711, "Lagos", 380_000), "Surulere": (6.5000, 3.3500, "Lagos", 300_000),
    "Gbagada": (6.5527, 3.3895, "Lagos", 340_000), "Magodo": (6.6157, 3.3896, "Lagos", 450_000),
    "Maitama": (9.0843, 7.4951, "Abuja", 1_050_000), "Asokoro": (9.0430, 7.5250, "Abuja", 980_000),
    "Wuse 2": (9.0790, 7.4700, "Abuja", 720_000), "Gwarinpa": (9.1099, 7.4042, "Abuja", 360_000),
    "Jabi": (9.0700, 7.4250, "Abuja", 600_000), "Old GRA Port Harcourt": (4.7880, 7.0100, "Port Harcourt", 420_000),
    "Trans Amadi": (4.8100, 7.0400, "Port Harcourt", 300_000), "Bodija": (7.4300, 3.9100, "Ibadan", 210_000),
    "Independence Layout": (6.4400, 7.5000, "Enugu", 260_000),
}
ALIASES = {"vi": "Victoria Island", "v.i": "Victoria Island", "v/i": "Victoria Island", "lekki ph 1": "Lekki Phase 1", "lekki phase one": "Lekki Phase 1",
           "lekki 1": "Lekki Phase 1", "ikoyi lagos": "Ikoyi", "gra ikeja": "Ikeja GRA", "wuse ii": "Wuse 2", "wuse2": "Wuse 2",
           "banana": "Banana Island", "maitama abuja": "Maitama", "ph gra": "Old GRA Port Harcourt", "gra phase 2": "Old GRA Port Harcourt"}


def canonical_zone(text: str) -> Optional[str]:
    t = re.sub(r"[^a-z0-9/ .]", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    for a, z in ALIASES.items():
        if re.search(rf"(^|\b){re.escape(a)}(\b|$)", t):
            return z
    best = None
    for z in sorted(ZONES, key=len, reverse=True):
        if z.lower() in t:
            best = z
            break
    return best


def nearest_zone(lat: float, lon: float) -> str:
    return min(ZONES, key=lambda z: haversine_m(lat, lon, ZONES[z][0], ZONES[z][1]))


@lru_cache(maxsize=4096)
def geocode(address: str) -> Optional[tuple[float, float, str]]:
    """Return (lat, lon, method). Uses the offline gazetteer, then Nominatim when configured."""
    z = canonical_zone(address)
    if z:
        lat, lon, _, _ = ZONES[z]
        return lat, lon, "gazetteer"
    url = get_settings().nominatim_url
    if url and address.strip():
        try:
            r = httpx.get(url.rstrip("/") + "/search", params={"q": address, "format": "json", "limit": 1, "countrycodes": "ng"},
                          headers={"User-Agent": "dataforge-realestate/1.0"}, timeout=8)
            js = r.json()
            if js:
                return float(js[0]["lat"]), float(js[0]["lon"]), "nominatim"
        except Exception:
            return None
    return None
