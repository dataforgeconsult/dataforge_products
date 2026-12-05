"""Reservoir AI: one catalogue for subsurface data, decline forecasts with uncertainty, and prospectivity mapping.

Catalogue: well logs (LAS 2.0), daily production, well headers and seismic attribute grids are loaded, fingerprinted (SHA-256)
and listed with their well, row count and curve inventory, so the team can see what exists before they look for it.

Logs: from a LAS file the pay zone is summarised. Porosity is taken from an effective-porosity curve (PHIE/PHIT/NPHI) or from
bulk density (phi = (2.65 - RHOB) / (2.65 - 1.0)). Water saturation uses Archie (a=1, m=2, n=2) with Rw from settings
(default 0.05 ohm-m). Shale volume comes from linear GR scaling. Net pay counts samples with phi >= 0.12, Sw <= 0.5, Vsh <= 0.4.

Decline: Arps hyperbolic, q(t) = qi / (1 + b Di t)^(1/b), fitted to monthly mean rates from the peak onward (b bounded 0..1.5).
P10/P50/P90 come from refitting on residual-bootstrapped histories (200 resamples). The backtest hides the last 6 months,
fits on the rest and reports the forecast error on what was hidden. EUR is cumulative production to the economic limit.

Prospectivity: a Gaussian process (RBF + white noise) learns well performance (first 90 days, bbl/d) from position and the
seismic attribute at each well, then predicts every grid cell with a mean and a standard deviation. Sweet spots are ranked
by the probability of beating the field median, away from existing wells. Leave-one-out error is reported so the map is
judged on how well it predicts wells it has not seen.
"""
from __future__ import annotations

import hashlib
import io
import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from ..db import Facility, ProductionDaily, RDataset, SeismicCell, Well, session_scope, to_dict, utcnow
from ..services import audit
from .common import org_settings


# ------------------------------------------------------------------ LAS
def parse_las(text: str) -> dict[str, Any]:
    section, curves, well, data, null = "", [], {}, [], -999.25
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("~"):
            section = line[1:2].upper()
            continue
        if section == "A":
            try:
                data.append([float(x) for x in line.split()])
            except ValueError:
                continue
        elif section in ("W", "C", "V") and "." in line and ":" in line:
            mnem, rest = line.split(".", 1)
            mnem = mnem.strip().upper()
            unit_val, desc = rest.rsplit(":", 1)
            if unit_val[:1].isspace() or not unit_val:          # LAS: the unit follows the dot directly, else there is none
                unit, val = "", unit_val.strip()
            else:
                bits = unit_val.split(None, 1)
                unit, val = bits[0], (bits[1].strip() if len(bits) > 1 else "")
            if section == "C":
                curves.append({"mnemonic": mnem, "unit": unit, "description": desc.strip()})
            elif section == "W":
                well[mnem] = val
                if mnem == "NULL":
                    try:
                        null = float(val)
                    except ValueError:
                        pass
    if not curves or not data:
        raise ValueError("Not a readable LAS 2.0 file: no ~C curves or ~A data")
    n = len(curves)
    rows = [r[:n] for r in data if len(r) >= n]
    arr = np.array(rows, dtype=float)
    arr[np.isclose(arr, null)] = np.nan
    return {"well": well, "curves": curves, "data": {c["mnemonic"]: arr[:, i] for i, c in enumerate(curves)}, "rows": len(rows)}


def _pick(d: dict[str, np.ndarray], *names: str) -> Optional[np.ndarray]:
    for n in names:
        if n in d:
            return d[n]
    return None


def petrophysics(las: dict[str, Any], rw: float = 0.05) -> dict[str, Any]:
    d = las["data"]
    depth = _pick(d, "DEPT", "DEPTH", "MD")
    phi = _pick(d, "PHIE", "PHIT", "NPHI")
    if phi is None:
        rhob = _pick(d, "RHOB", "DEN")
        phi = None if rhob is None else np.clip((2.65 - rhob) / (2.65 - 1.0), 0, 0.45)
    elif np.nanmax(phi) > 1.5:
        phi = phi / 100.0
    rt = _pick(d, "RT", "ILD", "RESD", "LLD")
    gr = _pick(d, "GR", "SGR")
    if phi is None or rt is None or depth is None:
        return {"error": "Needs depth, a porosity or density curve and deep resistivity"}
    sw = np.clip(np.sqrt(rw / (np.maximum(phi, 0.01) ** 2 * np.maximum(rt, 0.01))), 0, 1)
    if gr is not None:
        lo, hi = np.nanpercentile(gr, 5), np.nanpercentile(gr, 95)
        vsh = np.clip((gr - lo) / max(hi - lo, 1e-6), 0, 1)
    else:
        vsh = np.zeros_like(phi)
    step = float(np.nanmedian(np.abs(np.diff(depth)))) if len(depth) > 1 else 0.0
    pay = (phi >= 0.12) & (sw <= 0.5) & (vsh <= 0.4) & ~np.isnan(phi) & ~np.isnan(sw)
    feet = "FT" in str(las["curves"][0].get("unit", "")).upper() or "F" == str(las["curves"][0].get("unit", "")).upper()
    net = float(pay.sum() * step) * (0.3048 if feet else 1.0)
    return {"net_pay_m": round(net, 1), "porosity": round(float(np.nanmean(phi[pay])), 3) if pay.any() else None,
            "sw": round(float(np.nanmean(sw[pay])), 3) if pay.any() else None, "samples": int(len(depth)), "pay_samples": int(pay.sum()),
            "top": round(float(np.nanmin(depth)), 1), "base": round(float(np.nanmax(depth)), 1)}


def load_las(org_id: str, filename: str, raw: bytes, actor: str) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace")
    las = parse_las(text)
    name = (las["well"].get("WELL") or filename.rsplit(".", 1)[0]).strip()[:60]
    pp = petrophysics(las, float(org_settings(org_id).get("archie_rw", 0.05)))
    with session_scope() as s:
        w = s.execute(select(Well).where(Well.org_id == org_id, Well.name == name)).scalar_one_or_none()
        if w is None:
            w = Well(org_id=org_id, name=name, status="unknown")
            s.add(w)
            s.flush()
        if "error" not in pp:
            w.porosity, w.sw, w.net_pay_m = pp["porosity"], pp["sw"], pp["net_pay_m"]
        ds = RDataset(org_id=org_id, kind="well_log", name=filename[:200], well_id=w.id, rows=las["rows"], sha256=hashlib.sha256(raw).hexdigest(),
                      uploaded_by=actor, meta={"curves": [c["mnemonic"] for c in las["curves"]], "header": {k: v for k, v in las["well"].items() if k in ("WELL", "FLD", "COMP", "STRT", "STOP", "STEP", "UWI", "LOC")},
                                               "petrophysics": pp})
        s.add(ds)
        audit(s, org_id, actor, "reservoir.las_loaded", name, {"rows": las["rows"]})
        return {**to_dict(ds), "well": name}


def register(org_id: str, kind: str, name: str, rows: int, raw: bytes, actor: str, meta: Optional[dict] = None, well_id: Optional[str] = None) -> None:
    with session_scope() as s:
        s.add(RDataset(org_id=org_id, kind=kind, name=name[:200], rows=rows, sha256=hashlib.sha256(raw).hexdigest(), uploaded_by=actor, meta=meta or {}, well_id=well_id))


def catalogue(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        names = {w.id: w.name for w in s.execute(select(Well).where(Well.org_id == org_id)).scalars()}
        return [{**to_dict(d), "well": names.get(d.well_id or "", "")} for d in s.execute(select(RDataset).where(RDataset.org_id == org_id)
                                                                                          .order_by(RDataset.uploaded_at.desc()).limit(500)).scalars()]


# ------------------------------------------------------------------ decline curves
def _arps(t, qi, di, b):
    b = np.maximum(b, 1e-4)
    return qi / np.power(1 + b * di * t, 1 / b)


def _fit(t: np.ndarray, q: np.ndarray) -> Optional[tuple[float, float, float]]:
    from scipy.optimize import curve_fit

    try:
        p, _ = curve_fit(_arps, t, q, p0=[max(q[0], 1), 0.08, 0.6], bounds=([0.1, 1e-4, 0.0], [max(q) * 3 + 1, 2.0, 1.5]), maxfev=8000)
        return float(p[0]), float(p[1]), float(p[2])
    except (RuntimeError, ValueError):
        return None


def _monthly(org_id: str, well_id: str) -> list[tuple[str, float]]:
    with session_scope() as s:
        rows = s.execute(select(ProductionDaily.day, ProductionDaily.oil_bbl, ProductionDaily.hours_on).where(
            ProductionDaily.org_id == org_id, ProductionDaily.well_id == well_id).order_by(ProductionDaily.day)).all()
    m = defaultdict(list)
    for d, oil, hrs in rows:
        if hrs and hrs > 2:
            m[d[:7]].append(oil * 24 / hrs)          # rate on an uptime-corrected basis
    return [(k, float(np.mean(v))) for k, v in sorted(m.items()) if len(v) >= 5]


def decline(org_id: str, well_id: str, months: int = 60, limit_bpd: Optional[float] = None) -> dict[str, Any]:
    hist = _monthly(org_id, well_id)
    if len(hist) < 8:
        return {"error": "Needs at least 8 months of production"}
    q = np.array([v for _, v in hist])
    pk = int(np.argmax(q[: max(3, len(q) // 3)]))
    t = np.arange(len(q) - pk, dtype=float)
    qq = q[pk:]
    base = _fit(t, qq)
    if base is None:
        return {"error": "The decline could not be fitted"}
    limit = limit_bpd if limit_bpd is not None else float(org_settings(org_id).get("economic_limit_bpd", 10))
    fut = np.arange(len(qq), len(qq) + months, dtype=float)
    p50_curve = _arps(fut, *base)
    resid = qq - _arps(t, *base)
    rng = np.random.default_rng(7)
    sims = []
    for _ in range(200):
        sample = np.clip(_arps(t, *base) + rng.choice(resid, size=len(resid), replace=True), 0.1, None)
        f = _fit(t, sample)
        if f:
            sims.append(_arps(fut, *f))
    sims = np.array(sims) if sims else np.array([p50_curve])
    p10, p90 = np.percentile(sims, 90, axis=0), np.percentile(sims, 10, axis=0)   # P10 = high case (10% chance of exceeding)

    def eur(curve):
        c = curve[curve >= limit]
        return float(np.sum(c) * 30.4)

    # backtest
    bt = None
    if len(qq) >= 14:
        f = _fit(t[:-6], qq[:-6])
        if f:
            pred = _arps(t[-6:], *f)
            bt = {"months": 6, "mape_pct": round(float(np.mean(np.abs(pred - qq[-6:]) / np.maximum(qq[-6:], 1))) * 100, 1),
                  "actual_bbl": round(float(np.sum(qq[-6:]) * 30.4)), "forecast_bbl": round(float(np.sum(pred) * 30.4))}
    y, mo = map(int, hist[-1][0].split("-"))
    labels = []
    for i in range(months):
        mo += 1
        if mo > 12:
            y, mo = y + 1, 1
        labels.append(f"{y}-{mo:02d}")
    cum = float(sum(v for _, v in hist) * 30.4)
    return {"history": [{"month": k, "bpd": round(v, 1)} for k, v in hist], "peak_month": hist[pk][0],
            "params": {"qi": round(base[0], 1), "di_monthly": round(base[1], 4), "b": round(base[2], 3)},
            "forecast": [{"month": labels[i], "p10": round(float(p10[i]), 1), "p50": round(float(p50_curve[i]), 1), "p90": round(float(p90[i]), 1)} for i in range(months)],
            "eur_remaining": {"p90": round(eur(p90)), "p50": round(eur(p50_curve)), "p10": round(eur(p10))}, "cum_bbl": round(cum),
            "economic_limit_bpd": limit, "backtest": bt, "resamples": int(len(sims))}


def field_declines(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        wells = [(w.id, w.name) for w in s.execute(select(Well).where(Well.org_id == org_id, Well.kind == "oil")).scalars()]
    out = []
    for wid, name in wells:
        d = decline(org_id, wid, months=36)
        if "error" in d:
            continue
        out.append({"well_id": wid, "well": name, "current_bpd": d["history"][-1]["bpd"], **d["params"], "eur_p50": d["eur_remaining"]["p50"],
                    "eur_p90": d["eur_remaining"]["p90"], "eur_p10": d["eur_remaining"]["p10"], "backtest_mape": (d["backtest"] or {}).get("mape_pct")})
    return sorted(out, key=lambda x: -x["eur_p50"])


# ------------------------------------------------------------------ prospectivity
def prospectivity(org_id: str, field_id: str, actor: str = "system") -> dict[str, Any]:
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import RBF, ConstantKernel, WhiteKernel

    with session_scope() as s:
        cells = [(c.x_km, c.y_km, c.amplitude) for c in s.execute(select(SeismicCell).where(SeismicCell.org_id == org_id, SeismicCell.field_id == field_id)).scalars()]
        wells = s.execute(select(Well).where(Well.org_id == org_id, Well.facility_id == field_id, Well.x_km.is_not(None))).scalars().all()
        perf = []
        for w in wells:
            rows = s.execute(select(ProductionDaily.oil_bbl).where(ProductionDaily.org_id == org_id, ProductionDaily.well_id == w.id)
                             .order_by(ProductionDaily.day).limit(90)).scalars().all()
            if len(rows) >= 60:
                perf.append((w.name, w.x_km, w.y_km, float(np.mean(rows))))
    if len(cells) < 50 or len(perf) < 6:
        return {"error": "Needs a seismic attribute grid and at least 6 wells with 60+ days of production"}
    grid = np.array(cells)
    gx, gy = grid[:, 0], grid[:, 1]

    def amp_at(x, y):
        i = int(np.argmin((gx - x) ** 2 + (gy - y) ** 2))
        return grid[i, 2]

    X = np.array([[x, y, amp_at(x, y)] for _, x, y, _ in perf])
    y = np.log(np.array([p for *_, p in perf]))
    mu, sd = X.mean(axis=0), X.std(axis=0) + 1e-9
    Xs = (X - mu) / sd
    import warnings

    from sklearn.exceptions import ConvergenceWarning

    kernel = ConstantKernel(1.0) * RBF(length_scale=[1.0, 1.0, 1.0], length_scale_bounds=(0.05, 100)) + WhiteKernel(0.1, (1e-6, 2))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)      # a length scale at its bound just means that input matters little
        gp = GaussianProcessRegressor(kernel=kernel, normalize_y=True, random_state=0, n_restarts_optimizer=2).fit(Xs, y)
    # leave-one-out with the fitted kernel held fixed
    errs = []
    for i in range(len(y)):
        m = np.ones(len(y), bool)
        m[i] = False
        g = GaussianProcessRegressor(kernel=gp.kernel_, optimizer=None, normalize_y=True).fit(Xs[m], y[m])
        errs.append(float(np.exp(g.predict(Xs[i:i + 1])[0]) - np.exp(y[i])))
    obs = np.exp(y)
    loo_mae = float(np.mean(np.abs(errs)))
    base_mae = float(np.mean(np.abs(obs - np.median(obs))))
    G = (grid - mu) / sd
    mean, std = gp.predict(G, return_std=True)
    med = float(np.median(y))
    from scipy.stats import norm

    p_beat = 1 - norm.cdf((med - mean) / np.maximum(std, 1e-6))
    wx, wy = X[:, 0], X[:, 1]
    dmin = np.min(np.sqrt((gx[:, None] - wx[None, :]) ** 2 + (gy[:, None] - wy[None, :]) ** 2), axis=1)
    cand = np.where(dmin >= 0.6)[0]
    order = cand[np.argsort(-p_beat[cand])]
    spots, taken = [], []
    for i in order:
        if all((gx[i] - a) ** 2 + (gy[i] - b) ** 2 >= 0.8 ** 2 for a, b in taken):
            taken.append((gx[i], gy[i]))
            spots.append({"x_km": round(float(gx[i]), 2), "y_km": round(float(gy[i]), 2), "p50_bpd": round(float(np.exp(mean[i])), 1),
                          "p90_bpd": round(float(np.exp(mean[i] - 1.2816 * std[i])), 1), "p10_bpd": round(float(np.exp(mean[i] + 1.2816 * std[i])), 1),
                          "p_beat_median": round(float(p_beat[i]), 3), "nearest_well_km": round(float(dmin[i]), 2)})
        if len(spots) == 8:
            break
    with session_scope() as s:
        audit(s, org_id, actor, "reservoir.prospectivity", field_id, {"wells": len(perf), "loo_mae": round(loo_mae, 1)})
    return {"grid": [{"x": round(float(a), 2), "y": round(float(b), 2), "mean": round(float(np.exp(m)), 1), "std": round(float(sdv), 3), "amp": round(float(c), 3)}
                     for (a, b, c), m, sdv in zip(cells, mean, std)],
            "wells": [{"name": n, "x_km": x, "y_km": yv, "bpd": round(p, 1)} for n, x, yv, p in perf], "sweet_spots": spots,
            "validation": {"loo_mae_bpd": round(loo_mae, 1), "median_baseline_mae_bpd": round(base_mae, 1), "wells": len(perf),
                           "skill_pct": round((1 - loo_mae / base_mae) * 100, 1) if base_mae else None},
            "kernel": str(gp.kernel_), "field_median_bpd": round(float(np.exp(med)), 1)}


def overview(org_id: str) -> dict[str, Any]:
    with session_scope() as s:
        n_wells = len(s.execute(select(Well.id).where(Well.org_id == org_id)).all())
        n_ds = len(s.execute(select(RDataset.id).where(RDataset.org_id == org_id)).all())
        logged = len(s.execute(select(Well.id).where(Well.org_id == org_id, Well.net_pay_m.is_not(None))).all())
        fields = []
        for f in s.execute(select(Facility).where(Facility.org_id == org_id, Facility.kind == "field")).scalars():
            fields.append({"id": f.id, "name": f.name, "wells": len(s.execute(select(Well.id).where(Well.org_id == org_id, Well.facility_id == f.id)).all()),
                           "seismic_cells": len(s.execute(select(SeismicCell.id).where(SeismicCell.org_id == org_id, SeismicCell.field_id == f.id)).all())})
    return {"wells": n_wells, "datasets": n_ds, "wells_with_logs": logged, "fields": sorted(fields, key=lambda f: -f["seismic_cells"])}


def wells(org_id: str) -> list[dict[str, Any]]:
    with session_scope() as s:
        return [to_dict(w) for w in s.execute(select(Well).where(Well.org_id == org_id).order_by(Well.name)).scalars()]
