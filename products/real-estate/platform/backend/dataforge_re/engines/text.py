"""String similarity used by entity resolution (no third-party dependency; rapidfuzz is used if installed)."""
from __future__ import annotations

import re
import unicodedata

STOP = {"the", "estate", "estates", "apartment", "apartments", "apt", "apts", "residence", "residences", "court", "towers", "tower",
        "block", "flat", "flats", "plot", "street", "st", "road", "rd", "avenue", "ave", "close", "crescent", "cres", "lagos", "abuja",
        "nigeria", "ltd", "limited", "and", "of", "at", "by", "in", "phase", "ph"}
ABBR = {"rd": "road", "st": "street", "ave": "avenue", "cres": "crescent", "cl": "close", "est": "estate", "apt": "apartment",
        "bldg": "building", "hse": "house", "no": "", "vi": "victoria island"}


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    toks = [ABBR.get(t, t) for t in s.split()]
    return " ".join(t for t in toks if t)


def tokens(s: str) -> set[str]:
    return {t for t in normalize(s).split() if t and t not in STOP}


def jaro_winkler(a: str, b: str) -> float:
    try:
        from rapidfuzz.distance import JaroWinkler  # type: ignore

        return JaroWinkler.similarity(a, b)
    except ImportError:
        pass
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    rng = max(la, lb) // 2 - 1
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
    t, k = 0, 0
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


def token_set_ratio(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return jaro_winkler(normalize(a), normalize(b))
    inter = ta & tb
    if not inter:
        # fuzzy token overlap for misspellings
        score = sum(max(jaro_winkler(x, y) for y in tb) for x in ta) / len(ta)
        return score * 0.85
    sa, sb = " ".join(sorted(inter)), " ".join(sorted(inter))
    ra = " ".join(sorted(ta - inter))
    rb = " ".join(sorted(tb - inter))
    c1 = jaro_winkler(sa, (sa + " " + ra).strip())
    c2 = jaro_winkler(sb, (sb + " " + rb).strip())
    c3 = jaro_winkler((sa + " " + ra).strip(), (sb + " " + rb).strip())
    return max(len(inter) / max(len(ta), len(tb)), c1 * 0.9, c2 * 0.9, c3)


def house_number(s: str) -> str:
    m = re.search(r"\b(\d{1,5}[a-z]?)\b", (s or "").lower())
    return m.group(1) if m else ""
