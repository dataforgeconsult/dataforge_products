"""Leg matcher - forward / backward / two-way reconciliation with multi-column, multi-rule matching.

Matching model
  * Primary rule  : leg.keys (AND of all key pairs) [+ leg.join_condition, any SQL boolean logic on l./r. columns]
  * Fallback rules: leg.match_rules - each rule = AND of its keys [+ condition]; rules are OR-ed as a waterfall:
                    records unmatched after rule N are tried with rule N+1. Within a fallback pass a pair is only
                    accepted when it is unique on BOTH sides (ambiguous pairs fall through to the next rule).
  * Compare       : each compare field yields a boolean; leg.compare_logic (e.g. "amount AND (date OR value_date)")
                    decides MATCHED vs MISMATCHED (default: all fields must agree). mismatch_fields always lists
                    every field that differed, for investigation.

Status: MATCHED | MISMATCHED | FORWARD_UNMATCHED (left not in right) | BACKWARD_UNMATCHED (right not in left)
        + DUPLICATE_LEFT / DUPLICATE_RIGHT (primary-key duplicates, duplicates=flag|first)

Performance
  * Fast path (no fallback rules): ONE join (left_outer / right_outer / full_outer by direction), optional
    co-partitioning by key (leg.partitions) or broadcast of the small side.
  * Waterfall path: inner join per rule over persisted remaining sets, anti-joins by row id.
  * The result is persisted once; all metrics come from ONE groupBy aggregation.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from ..config.models import CompareField, KeyMapping, LegConfig
from ..spark_session import storage_level

log = logging.getLogger(__name__)

MATCHED, MISMATCHED = "MATCHED", "MISMATCHED"
FWD, BWD = "FORWARD_UNMATCHED", "BACKWARD_UNMATCHED"
DUP_L, DUP_R = "DUPLICATE_LEFT", "DUPLICATE_RIGHT"
STATUS = "recon_status"
RULE = "match_rule"


@dataclass
class LegResult:
    result: Any  # joined dataframe with status (persisted)
    dup_left: Any = None
    dup_right: Any = None
    metrics: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------------- expressions
def rewrite_lr(cond: str) -> str:
    """'l.amount - r.amt' -> '`L__amount` - `R__amt`' (string literals untouched)."""
    parts = re.split(r"('(?:[^']|'')*')", cond)

    def sub(p: str) -> str:
        return re.sub(r"(?<![\w.`])([lLrR])\.`?([A-Za-z_][A-Za-z0-9_]*)`?",
                      lambda m: f"`{m.group(1).upper()}__{m.group(2)}`", p)

    return "".join(p if p.startswith("'") else sub(p) for p in parts)


def _key_expr(side: str, k: KeyMapping):
    """Key column over the ORIGINAL (unprefixed) column names of one side."""
    from pyspark.sql import functions as F

    expr = k.left_expr if side == "L" else k.right_expr
    c = F.expr(expr) if expr else F.col(f"`{k.left if side == 'L' else k.right}`")
    if k.cast:
        c = c.cast(k.cast)
    if k.trim and (not k.cast or k.cast == "string"):
        c = F.trim(c.cast("string"))
    if k.case_insensitive:
        c = F.upper(c.cast("string"))
    return c


def _compare_expr(cf: CompareField):
    """Boolean Column: True when the pair is considered equal."""
    from pyspark.sql import functions as F

    l, r = F.col(f"`L__{cf.left}`"), F.col(f"`R__{cf.right}`")
    if cf.type == "numeric":
        l, r = l.cast("decimal(38,10)"), r.cast("decimal(38,10)")
        tol = F.lit(cf.tolerance)
        if cf.tolerance_pct:
            tol = F.greatest(tol, F.abs(l) * F.lit(cf.tolerance_pct))
        eq = F.abs(l - r) <= tol
    elif cf.type in ("date", "timestamp"):
        fn = F.to_date if cf.type == "date" else F.to_timestamp
        l = fn(l.cast("string"), cf.left_format) if cf.left_format else l.cast(cf.type)
        r = fn(r.cast("string"), cf.right_format) if cf.right_format else r.cast(cf.type)
        if cf.type == "timestamp" and cf.time_tolerance_seconds:
            eq = F.abs(F.unix_timestamp(l) - F.unix_timestamp(r)) <= cf.time_tolerance_seconds
        else:
            eq = l == r
    elif cf.type == "boolean":
        l, r = l.cast("boolean"), r.cast("boolean")
        eq = l == r
    else:
        l, r = l.cast("string"), r.cast("string")
        if cf.trim:
            l, r = F.trim(l), F.trim(r)
        if cf.case_insensitive:
            l, r = F.upper(l), F.upper(r)
        eq = l == r
    return (F.when(l.isNull() & r.isNull(), F.lit(cf.null_equals_null))
            .when(l.isNull() | r.isNull(), F.lit(False)).otherwise(eq))


def _rule_keys(leg: LegConfig) -> list[tuple[str, list[KeyMapping], Optional[str]]]:
    rules = [("primary", leg.keys, leg.join_condition)]
    rules += [(r.name, r.keys, r.condition) for r in leg.match_rules]
    return rules


def _kcol(side: str, rule_idx: int, i: int) -> str:
    return f"__{side.lower()}k{i}" if rule_idx == 0 else f"__{side.lower()}k_r{rule_idx}_{i}"


def _prepare_side(df, side: str, leg: LegConfig):
    """Filter + key columns (all rules) on original names, then prefix original columns with L__/R__."""
    from pyspark.sql import functions as F

    flt = leg.left_filter if side == "L" else leg.right_filter
    if flt:
        df = df.filter(F.expr(flt))
    keys = []
    for ri, (_, kmaps, _) in enumerate(_rule_keys(leg)):
        keys += [_key_expr(side, k).alias(_kcol(side, ri, i)) for i, k in enumerate(kmaps)]
    return df.select(*[F.col(f"`{c}`").alias(f"{side}__{c}") for c in df.columns], *keys,
                     F.lit(True).alias(f"__{side}"))


def _dedupe(df, side: str, leg: LegConfig):
    from pyspark.sql import Window, functions as F

    if leg.duplicates == "allow":
        return df, None
    w = Window.partitionBy(*[_kcol(side, 0, i) for i in range(len(leg.keys))])
    if leg.duplicates == "flag":
        df = df.withColumn("__dupcnt", F.count(F.lit(1)).over(w))
        return df.filter("__dupcnt = 1").drop("__dupcnt"), df.filter("__dupcnt > 1").drop("__dupcnt")
    order = F.expr(rewrite_lr(leg.duplicate_order_by)) if leg.duplicate_order_by else F.lit(1)
    df = df.withColumn("__rn", F.row_number().over(w.orderBy(order)))
    return df.filter("__rn = 1").drop("__rn"), df.filter("__rn > 1").drop("__rn")


def _join_cond(L, R, ri: int, kmaps: list[KeyMapping], extra: Optional[str]):
    from pyspark.sql import functions as F

    cond = None
    for i in range(len(kmaps)):
        c = L[_kcol("L", ri, i)] == R[_kcol("R", ri, i)]
        cond = c if cond is None else cond & c
    if extra:
        cond = cond & F.expr(rewrite_lr(extra))
    return cond


# ----------------------------------------------------------------------------- matching
def run_leg(spark, leg: LegConfig, left_df, right_df) -> LegResult:
    from pyspark.sql import Window, functions as F

    L = _prepare_side(left_df, "L", leg)
    R = _prepare_side(right_df, "R", leg)
    lk = [_kcol("L", 0, i) for i in range(len(leg.keys))]
    rk = [_kcol("R", 0, i) for i in range(len(leg.keys))]
    if leg.partitions:  # co-partition: window (dedupe) + join reuse the same hash partitioning
        L = L.repartition(leg.partitions, *lk)
        R = R.repartition(leg.partitions, *rk)
    L, dup_l = _dedupe(L, "L", leg)
    R, dup_r = _dedupe(R, "R", leg)
    lvl = storage_level(leg.persist)

    if not leg.match_rules:  # ---- fast path: one outer join
        Lj = F.broadcast(L) if leg.broadcast == "left" else L
        Rj = F.broadcast(R) if leg.broadcast == "right" else R
        how = {"forward": "left_outer", "backward": "right_outer", "both": "full_outer"}[leg.direction]
        J = Lj.join(Rj, _join_cond(Lj, Rj, 0, leg.keys, leg.join_condition), how)
        J = J.withColumn(RULE, F.when(F.col("__L").isNotNull() & F.col("__R").isNotNull(), F.lit("primary")))
    else:  # ---- waterfall path: OR across rules
        L = L.withColumn("__lid", F.monotonically_increasing_id())
        R = R.withColumn("__rid", F.monotonically_increasing_id())
        if lvl is not None:
            L, R = L.persist(lvl), R.persist(lvl)
        remL, remR, pairs = L, R, None
        for ri, (rname, kmaps, extra) in enumerate(_rule_keys(leg)):
            Lj = F.broadcast(remL) if leg.broadcast == "left" else remL
            Rj = F.broadcast(remR) if leg.broadcast == "right" else remR
            p = Lj.join(Rj, _join_cond(Lj, Rj, ri, kmaps, extra), "inner")
            if ri > 0:  # accept only unambiguous one-to-one pairs in fallback passes
                p = (p.withColumn("__nl", F.count(F.lit(1)).over(Window.partitionBy("__lid")))
                      .withColumn("__nr", F.count(F.lit(1)).over(Window.partitionBy("__rid")))
                      .filter("__nl = 1 AND __nr = 1").drop("__nl", "__nr"))
            p = p.withColumn(RULE, F.lit(rname))
            if lvl is not None:
                p = p.persist(lvl)
            pairs = p if pairs is None else pairs.unionByName(p)
            remL = remL.join(p.select("__lid"), "__lid", "left_anti")
            remR = remR.join(p.select("__rid"), "__rid", "left_anti")
        J = pairs
        if leg.direction != "backward":
            J = J.unionByName(remL, allowMissingColumns=True)
        if leg.direction != "forward":
            J = J.unionByName(remR, allowMissingColumns=True)
        J = J.drop("__lid", "__rid")
        J = J.withColumn(RULE, F.when(F.col("__L").isNotNull() & F.col("__R").isNotNull(), F.col(RULE)))

    # ---- compare + status
    both = F.col("__L").isNotNull() & F.col("__R").isNotNull()
    if leg.compare:
        cmp_cols = [f"__c{i}" for i in range(len(leg.compare))]
        for c, cf in zip(cmp_cols, leg.compare):
            J = J.withColumn(c, _compare_expr(cf))
        checks = [F.when(~F.col(c), F.lit(cf.label)) for c, cf in zip(cmp_cols, leg.compare)]
        mism = F.filter(F.array(*checks), lambda x: x.isNotNull())
        if leg.compare_logic:
            logic = leg.compare_logic
            for name, i in sorted(leg.compare_names().items(), key=lambda kv: -len(kv[0])):
                logic = re.sub(rf"(?<![\w`]){re.escape(name)}(?![\w`])", f"`__c{i}`", logic)
            ok = F.expr(logic)
        else:
            ok = F.lit(True)
            for c in cmp_cols:
                ok = ok & F.col(c)
    else:
        cmp_cols, mism, ok = [], F.array().cast("array<string>"), F.lit(True)
    J = J.withColumn("mismatch_fields", F.when(both, mism))
    J = J.withColumn(STATUS, F.when(F.col("__R").isNull(), F.lit(FWD)).when(F.col("__L").isNull(), F.lit(BWD))
                     .when(ok, F.lit(MATCHED)).otherwise(F.lit(MISMATCHED)))
    J = J.drop(*cmp_cols)
    if lvl is not None:
        J = J.persist(lvl)
        dup_l = dup_l.persist(lvl) if dup_l is not None else None
        dup_r = dup_r.persist(lvl) if dup_r is not None else None
    return LegResult(result=J, dup_left=dup_l, dup_right=dup_r)


def compute_leg_metrics(leg: LegConfig, res: LegResult, left_count_fn: Optional[Any] = None,
                        right_count_fn: Optional[Any] = None) -> dict[str, Any]:
    """All status counts, per-rule counts and amount sums in ONE aggregation pass over the persisted result."""
    from pyspark.sql import functions as F

    aggs = [F.count(F.lit(1)).alias("n")]
    if leg.amount_left:
        aggs.append(F.sum(F.col(f"`L__{leg.amount_left}`").cast("decimal(38,4)")).alias("amt_l"))
    if leg.amount_right:
        aggs.append(F.sum(F.col(f"`R__{leg.amount_right}`").cast("decimal(38,4)")).alias("amt_r"))
    rows = res.result.groupBy(STATUS, RULE).agg(*aggs).collect()
    counts = {s: 0 for s in (MATCHED, MISMATCHED, FWD, BWD)}
    amounts: dict[str, dict[str, float]] = {}
    by_rule: dict[str, dict[str, int]] = {}
    for r in rows:
        st = r[STATUS]
        counts[st] += int(r["n"])
        a = amounts.setdefault(st, {"left": 0.0 if leg.amount_left else None, "right": 0.0 if leg.amount_right else None})
        if leg.amount_left and r["amt_l"] is not None:
            a["left"] += float(r["amt_l"])
        if leg.amount_right and r["amt_r"] is not None:
            a["right"] += float(r["amt_r"])
        if r[RULE]:
            by_rule.setdefault(r[RULE], {})[st] = int(r["n"])
    dup_l = res.dup_left.count() if res.dup_left is not None else 0
    dup_r = res.dup_right.count() if res.dup_right is not None else 0
    paired = counts[MATCHED] + counts[MISMATCHED]
    left_total = paired + counts[FWD] + dup_l
    right_total = paired + counts[BWD] + dup_r
    # one-directional joins drop the other side's orphans, so count that side directly (cheap: persisted)
    if leg.direction == "forward" and right_count_fn is not None:
        right_total = int(right_count_fn())
    if leg.direction == "backward" and left_count_fn is not None:
        left_total = int(left_count_fn())
    exceptions = counts[MISMATCHED] + dup_l + dup_r + (counts[FWD] if leg.direction != "backward" else 0) + (
        counts[BWD] if leg.direction != "forward" else 0)

    top_fields: dict[str, int] = {}
    if counts[MISMATCHED] and leg.compare:
        for r in (res.result.filter(F.col(STATUS) == MISMATCHED)
                  .select(F.explode("mismatch_fields").alias("f")).groupBy("f").count()
                  .orderBy(F.desc("count")).limit(20).collect()):
            top_fields[r["f"]] = int(r["count"])

    def rate(a: int, b: int) -> Optional[float]:
        return round(a / b, 6) if b else None

    return {
        "leg": leg.name, "direction": leg.direction,
        "left_count": left_total, "right_count": right_total,
        "matched": counts[MATCHED], "mismatched": counts[MISMATCHED],
        "forward_unmatched": counts[FWD], "backward_unmatched": counts[BWD],
        "duplicates_left": dup_l, "duplicates_right": dup_r, "exceptions": exceptions,
        "match_rate_forward": rate(counts[MATCHED], left_total),
        "match_rate_backward": rate(counts[MATCHED], right_total),
        "exception_rate": rate(exceptions, max(left_total, right_total)),
        "matched_by_rule": by_rule, "amounts": amounts, "top_mismatch_fields": top_fields,
    }


# ----------------------------------------------------------------------------- outputs
def unprefixed(df, side: str):
    from pyspark.sql import functions as F

    p = f"{side}__"
    return df.select(*[F.col(f"`{c}`").alias(c[len(p):]) for c in df.columns if c.startswith(p)])


META_COLS = ["recon_id", "run_id", "leg", "business_date", "exception_type"]


def build_outputs(leg: LegConfig, res: LegResult, ctx: dict[str, Any], column_mode: str = "all",
                  include_json: bool = False, columns: Optional[list[str]] = None,
                  include_meta: bool = True) -> dict[str, Any]:
    """Shape matched / exception frames (one common schema) and apply the user's column selection."""
    from pyspark.sql import functions as F

    J = res.result
    lcols = [c for c in J.columns if c.startswith("L__")]
    rcols = [c for c in J.columns if c.startswith("R__")]
    if column_mode == "compact" and not columns:
        wanted = ({f"L__{k.left}" for k in leg.keys} | {f"L__{c.left}" for c in leg.compare}
                  | {f"R__{k.right}" for k in leg.keys} | {f"R__{c.right}" for c in leg.compare})
        lcols = [c for c in lcols if c in wanted]
        rcols = [c for c in rcols if c in wanted]
    meta = [F.lit(ctx["recon_id"]).alias("recon_id"), F.lit(ctx["run_id"]).alias("run_id"),
            F.lit(leg.name).alias("leg"), F.lit(str(ctx.get("business_date", ""))).alias("business_date")]

    def body(df, side_cols):
        return [F.col(f"`{c}`").alias(("left_" if c.startswith("L__") else "right_") + c[3:]) for c in side_cols
                if c in df.columns]

    def keys(df):
        out = []
        for k in leg.keys:
            parts = [F.col(f"`{c}`").cast("string") for c in (f"L__{k.left}", f"R__{k.right}") if c in df.columns]
            out.append(F.coalesce(*parts).alias(f"key_{k.left}"))
        return out

    def shape(df, status_col):
        extra = [F.to_json(F.struct(*[F.col(f"`{c}`") for c in lcols + rcols if c in df.columns])).alias("record_json")] \
            if include_json else []
        return df.select(*meta, status_col.alias("exception_type"), *keys(df),
                         (F.col(RULE) if RULE in df.columns else F.lit(None).cast("string")).alias(RULE),
                         (F.col("mismatch_fields") if "mismatch_fields" in df.columns
                          else F.lit(None).cast("array<string>")).alias("mismatch_fields"),
                         *body(df, lcols + rcols), *extra, F.current_timestamp().alias("recon_ts"))

    full = shape(J, F.col(STATUS))
    for d, label in ((res.dup_left, DUP_L), (res.dup_right, DUP_R)):
        if d is not None:
            full = full.unionByName(shape(d, F.lit(label)), allowMissingColumns=True)

    def select(df):
        if not columns:
            return df
        head = list(META_COLS) if include_meta else []
        exprs = head + [c for c in columns if c not in head]
        if include_meta and "recon_ts" not in columns:
            exprs.append("recon_ts")
        return df.selectExpr(*[f"`{c}`" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", c) else c for c in exprs])

    def cat(*types):
        return select(full.filter(F.col("exception_type").isin(*types)))

    has_dup = res.dup_left is not None or res.dup_right is not None
    exc_types = [MISMATCHED, DUP_L, DUP_R] + ([FWD] if leg.direction != "backward" else []) + \
                ([BWD] if leg.direction != "forward" else [])
    return {
        "matched": cat(MATCHED),
        "mismatched": cat(MISMATCHED),
        "forward_unmatched": cat(FWD) if leg.direction != "backward" else None,
        "backward_unmatched": cat(BWD) if leg.direction != "forward" else None,
        "duplicates": cat(DUP_L, DUP_R) if has_dup else None,
        "exceptions": cat(*exc_types),
        # chainable views with the ORIGINAL column names of each side
        "view_forward_unmatched": unprefixed(J.filter(F.col(STATUS) == FWD), "L") if leg.direction != "backward" else None,
        "view_backward_unmatched": unprefixed(J.filter(F.col(STATUS) == BWD), "R") if leg.direction != "forward" else None,
    }
