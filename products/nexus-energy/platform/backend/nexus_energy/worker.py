"""Background worker: scheduled work for every active organisation.

Run exactly one replica (`nxe worker`). It also takes an advisory lock in PostgreSQL so an accidental second replica idles.
  * every 2 min  - pipeline leak and interference scans (detection time matters most here)
  * every 15 min - equipment health scoring, trial reminders
  * hourly       - flare satellite attribution, corrosion forecasts
  * daily 02:00 UTC - failure-model retraining, theft scoring, inspection queue and auto-assignment, credit estimates
"""
from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from .db import Org, engine, init_db, session_scope, utcnow
from .services import send_email
from .settings import get_settings

log = logging.getLogger("nxe.worker")
_stop = threading.Event()


def _active_orgs() -> list[tuple[str, list[str]]]:
    with session_scope() as s:
        return [(o.id, list(o.modules or [])) for o in s.execute(select(Org).where(Org.status.in_(["trialing", "active"]))).scalars()]


def _safe(name, fn, *a):
    try:
        fn(*a)
    except Exception as e:
        log.warning("%s failed: %s", name, e)


def tick_daily():
    from .engines import flare, optimus, revenue

    period = (utcnow().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    for oid, mods in _active_orgs():
        if "optimus" in mods:
            _safe("optimus.train", optimus.train, oid, "scheduler")
        if "revenue" in mods:
            _safe("revenue.score", revenue.score, oid, "scheduler")
            _safe("revenue.risk", revenue.risk, oid)
            _safe("revenue.queue", revenue.build_queue, oid, "scheduler")
            _safe("revenue.assign", revenue.auto_assign, oid, "scheduler")
        if "flare" in mods:
            _safe("flare.credits", flare.estimate_credits, oid, period, "scheduler")
            _safe("flare.credits_current", flare.estimate_credits, oid, utcnow().strftime("%Y-%m"), "scheduler")


def tick_hourly():
    from .engines import flare, sentinel

    for oid, mods in _active_orgs():
        if "flare" in mods:
            _safe("flare.attribute", flare.attribute, oid)
        if "sentinel" in mods:
            _safe("sentinel.corrosion", sentinel.forecast_corrosion, oid)


def tick_frequent():
    from .engines import optimus

    for oid, mods in _active_orgs():
        if "optimus" in mods:
            _safe("optimus.score", optimus.score, oid, "scheduler")


def tick_fast():
    """Every 2 minutes: leaks are raised within minutes of the imbalance appearing, not at the next hourly run."""
    from .engines import sentinel

    for oid, mods in _active_orgs():
        if "sentinel" in mods:
            _safe("sentinel.leaks", sentinel.detect_leaks, oid, 6, "scheduler")
            _safe("sentinel.interference", sentinel.detect_interference, oid, 6)


def tick_billing():
    st = get_settings()
    now = utcnow()
    with session_scope() as s:
        for o in s.execute(select(Org).where(Org.status == "trialing")).scalars():
            if not o.trial_ends_at:
                continue
            end = o.trial_ends_at if o.trial_ends_at.tzinfo else o.trial_ends_at.replace(tzinfo=timezone.utc)
            days = (end - now).days
            sent = set((o.settings or {}).get("trial_reminders", []))
            for mark in (3, 1):
                if days < mark and str(mark) not in sent and end > now:
                    from .db import Membership, User

                    owners = s.execute(select(User.email).join(Membership, Membership.user_id == User.id)
                                       .where(Membership.org_id == o.id, Membership.role == "owner")).scalars().all()
                    send_email(owners, f"Your {st.product_name} trial ends in {mark} day{'s' if mark > 1 else ''}",
                               f"Choose a plan under Settings > Billing to keep {o.name}'s data and models running.\n{st.base_url}/app/settings/billing")
                    sent.add(str(mark))
            o.settings = {**(o.settings or {}), "trial_reminders": sorted(sent)}


def _leader() -> bool:
    if get_settings().is_sqlite:
        return True
    try:
        conn = engine().connect()
        got = conn.execute(text("select pg_try_advisory_lock(80431)")).scalar()
        if got:
            globals()["_lock_conn"] = conn      # hold the session-level lock for the life of the process
        else:
            conn.close()
        return bool(got)
    except Exception as e:
        log.warning("leader lock failed: %s", e)
        return False


def run():
    logging.basicConfig(level=get_settings().log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    init_db()
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    while not _stop.is_set() and not _leader():
        log.info("another worker holds the scheduler lock; standing by")
        _stop.wait(60)
    st = get_settings()
    last = {"hourly": utcnow() - timedelta(hours=1), "daily": None, "billing": utcnow() - timedelta(hours=1), "fast": utcnow() - timedelta(minutes=2)}
    log.info("worker started")
    while not _stop.is_set():
        now = utcnow()
        if now - last["fast"] >= timedelta(minutes=2):
            _safe("fast", tick_fast)
            last["fast"] = now
        if now - last["hourly"] >= timedelta(hours=1):
            _safe("hourly", tick_hourly)
            last["hourly"] = now
        if now.hour == 2 and last["daily"] != now.date():
            tick_daily()
            last["daily"] = now.date()
        if now - last["billing"] >= timedelta(minutes=15):
            _safe("billing", tick_billing)
            _safe("frequent", tick_frequent)
            last["billing"] = now
        _stop.wait(15)
    log.info("worker stopped")
