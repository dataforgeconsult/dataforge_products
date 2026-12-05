"""Background worker: scheduled work for every active organisation.

Run exactly one replica (`tih worker`).  It also takes an advisory lock in PostgreSQL so an accidental second replica idles.
  * daily 02:00 UTC - re-cluster retailers, re-score captures, retrain promotion and stockout models
  * hourly - stockout predictions and outcome scoring, promotion status and actuals
  * every 15 min - cash reconciliation, trial expiry reminders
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

log = logging.getLogger("tih.worker")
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
    """Nightly: re-cluster retailers, retrain models, close finished promotions, re-score yesterday's captures."""
    from .engines import field, promotions, retailers, stockout

    for oid, mods in _active_orgs():
        if "retailers" in mods:
            _safe("retailers.resolve", retailers.resolve, oid, "scheduler")
        if "field" in mods:
            _safe("field.rescore", field.rescore, oid)
        if "promotions" in mods:
            _safe("promotions.fit", promotions.fit, oid, "scheduler")
        if "stockout" in mods:
            _safe("stockout.train", stockout.train, oid, "scheduler")


def tick_hourly():
    from .engines import promotions, stockout

    for oid, mods in _active_orgs():
        if "stockout" in mods:
            _safe("stockout.outcomes", stockout.score_outcomes, oid)
            _safe("stockout.predict", stockout.predict, oid, "scheduler")
        if "promotions" in mods:
            _safe("promotions.evaluate", promotions.evaluate, oid)


def tick_frequent():
    """Every 15 minutes: reconcile cash so exceptions surface well inside the 4-hour window."""
    from .engines import cash

    for oid, mods in _active_orgs():
        if "cash" in mods:
            _safe("cash.reconcile", cash.reconcile, oid, "scheduler")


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
    last = {"hourly": utcnow() - timedelta(hours=1), "daily": None, "billing": utcnow() - timedelta(hours=1)}
    log.info("worker started")
    while not _stop.is_set():
        now = utcnow()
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
        _stop.wait(30)
    log.info("worker stopped")
