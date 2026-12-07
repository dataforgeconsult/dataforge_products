"""Fuzzy text similarity, 0..1, without third-party libraries.

Used for:
  * compare fields of type "fuzzy"            (narrations, names, descriptions that are written differently)
  * fuzzy_score(a, b [, method]) in Spark SQL  (match-rule conditions and best-match ranking)
  * fuzzy search over bank statement lines     (StatementOptions.search, the statement preview)

Methods
  token_set     words compared as sets after normalising: order and repeated words do not matter
                ("TRF FROM JOHN DOE REF 123" vs "John Doe transfer 123" scores high). The default.
  levenshtein   edit distance relative to the longer string: good for typos in codes and names.
  jaro_winkler  favours a shared beginning: good for short names.
  partial       best match of the shorter text inside the longer one: good when one side adds noise.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Optional

METHODS = ("token_set", "levenshtein", "jaro_winkler", "partial")
_WORD = re.compile(r"[a-z0-9]+")
# words that carry no meaning in bank narrations
STOPWORDS = {"the", "and", "of", "to", "for", "from", "by", "on", "in", "a", "an", "ltd", "limited", "plc", "nig", "ng"}
SYNONYMS = {"trf": "transfer", "trsf": "transfer", "tfr": "transfer", "xfer": "transfer", "pymt": "payment",
            "pmt": "payment", "pay": "payment", "chq": "cheque", "check": "cheque", "dep": "deposit", "wdl": "withdrawal",
            "atm": "atm", "pos": "pos", "ref": "reference", "inv": "invoice", "sal": "salary", "chg": "charge",
            "chgs": "charges", "comm": "commission", "int": "interest", "rev": "reversal", "co": "company"}


def normalise(text: Optional[str]) -> str:
    if text is None:
        return ""
    words = _WORD.findall(str(text).lower())
    return " ".join(SYNONYMS.get(w, w) for w in words)


def _tokens(text: str) -> set[str]:
    t = set(normalise(text).split())
    return (t - STOPWORDS) or t


def _ratio(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def token_set(a: Optional[str], b: Optional[str]) -> float:
    ta, tb = _tokens(a or ""), _tokens(b or "")
    if not ta or not tb:
        return 1.0 if ta == tb else 0.0
    inter = " ".join(sorted(ta & tb))
    ra = " ".join(sorted(ta - tb))
    rb = " ".join(sorted(tb - ta))
    s1 = (inter + " " + ra).strip()
    s2 = (inter + " " + rb).strip()
    scores = [_ratio(s1, s2)]
    if inter:
        scores += [_ratio(inter, s1), _ratio(inter, s2)]
    # soft token match: each word of the shorter text finds its closest word in the other (typos, plurals)
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    soft = []
    for w in small:
        best_w = max((_ratio(w, x) for x in big), default=0.0)
        if w.isdigit():  # numbers must agree exactly
            best_w = 1.0 if w in big else 0.0
        soft.append(best_w if best_w >= 0.75 else 0.0)
    if soft:
        scores.append(sum(soft) / len(soft) * (0.97 if len(small) < len(big) else 1.0))
    # numbers (references, amounts) must agree when both sides have them
    na = {w for w in ta if w.isdigit() and len(w) >= 4}
    nb = {w for w in tb if w.isdigit() and len(w) >= 4}
    best = max(scores)
    if na and nb and not (na & nb):
        best *= 0.7
    return round(best, 4)


def levenshtein(a: Optional[str], b: Optional[str]) -> float:
    a, b = normalise(a), normalise(b)
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return round(1 - prev[-1] / len(a), 4)


def jaro_winkler(a: Optional[str], b: Optional[str], p: float = 0.1) -> float:
    s1, s2 = normalise(a), normalise(b)
    if s1 == s2:
        return 1.0
    if not s1 or not s2:
        return 0.0
    rng = max(len(s1), len(s2)) // 2 - 1
    m1, m2 = [False] * len(s1), [False] * len(s2)
    m = 0
    for i, c in enumerate(s1):
        for j in range(max(0, i - rng), min(i + rng + 1, len(s2))):
            if not m2[j] and s2[j] == c:
                m1[i] = m2[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t, k = 0, 0
    for i in range(len(s1)):
        if m1[i]:
            while not m2[k]:
                k += 1
            t += s1[i] != s2[k]
            k += 1
    jaro = (m / len(s1) + m / len(s2) + (m - t / 2) / m) / 3
    prefix = 0
    for x, y in zip(s1[:4], s2[:4]):
        if x != y:
            break
        prefix += 1
    return round(jaro + prefix * p * (1 - jaro), 4)


def partial(a: Optional[str], b: Optional[str]) -> float:
    a, b = normalise(a), normalise(b)
    if not a or not b:
        return 1.0 if a == b else 0.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if short in long_:
        return 1.0
    n = len(short)
    best = 0.0
    for blk in SequenceMatcher(None, short, long_, autojunk=False).get_matching_blocks():
        start = max(0, blk.b - blk.a)
        best = max(best, _ratio(short, long_[start:start + n]))
    return round(best, 4)


_FN = {"token_set": token_set, "levenshtein": levenshtein, "jaro_winkler": jaro_winkler, "partial": partial}


@lru_cache(maxsize=200_000)
def score(a: Optional[str], b: Optional[str], method: str = "token_set") -> float:
    """Similarity of two texts, 0 (nothing alike) to 1 (the same after normalising)."""
    if a is None or b is None:
        return 0.0
    fn = _FN.get((method or "token_set").lower())
    if fn is None:
        raise ValueError(f"unknown fuzzy method '{method}', use one of {METHODS}")
    return fn(str(a), str(b))


def register_spark(spark) -> None:
    """Make fuzzy_score(a, b [, method]) available in Spark SQL and expressions (idempotent)."""
    from pyspark.sql.types import DoubleType

    def _udf(a, b, method="token_set"):
        return float(score(None if a is None else str(a), None if b is None else str(b), method or "token_set"))

    spark.udf.register("fuzzy_score", _udf, DoubleType())


FUZZY_CALL = re.compile(r"fuzzy_score\s*\(", re.I)


def score_terms(condition: Optional[str]) -> list[str]:
    """The fuzzy_score(...) calls inside a condition, so best-match can rank candidates by them."""
    out = []
    if not condition:
        return out
    for m in FUZZY_CALL.finditer(condition):
        depth, i = 0, m.end() - 1
        while i < len(condition):
            if condition[i] == "(":
                depth += 1
            elif condition[i] == ")":
                depth -= 1
                if depth == 0:
                    out.append(condition[m.start():i + 1])
                    break
            i += 1
    return out
