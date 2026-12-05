"""Background worker: scheduled work for every active organisation.

Run exactly one replica (`dfre worker`).  It also takes an advisory lock in PostgreSQL so an accidental second replica idles.
  * every DFRE_LEDGER_ANCHOR_HOURS - seal pending land-registry entries into a signed block
  * daily 02:00 UTC - re-score rent risk, re-assess vacancy, retrain maintenance classifier
  * monthly (1st, 03:00 UTC) - recompute price indices, retrain AVM
  * every 15 min - trial expiry reminders and past-due handling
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

log = logging.getLogger("dfre.worker")
_stop = threading.Event()


def _active_orgs() -> list[tuple[str, list[str]]]:
    with session_scope() as s:
        return [(o.id, list(o.modules or [])) for o in s.execute(select(Org).where(Org.status.in_(["trialing", "active"]))).scalars()]


def _safe(name, fn, *a):
    try:
        fn(*a)
    except Exception as e:
        log.warning("%s failed: %s", name, e)


def tick_ledger():
    from .engines import ledger

    for oid, mods in _active_orgs():
        if "registry" in mods:
            _safe("ledger.seal", ledger.seal_block, oid, "scheduler")


def tick_daily():
    from .engines import maintenance, rentrisk, vacancy

    for oid, mods in _active_orgs():
        if "rentrisk" in mods:
            _safe("rentrisk.score_all", rentrisk.score_all, oid)
        if "vacancy" in mods:
            _safe("vacancy.assess", vacancy.assess, oid, "scheduler")
        if "maintenance" in mods:
            _safe("maintenance.train", maintenance.train, oid)


def tick_monthly():
    from .engines import avm, priceindex

    for oid, mods in _active_orgs():
        if "index" in mods:
            _safe("index.compute", priceindex.compute, oid, "sale", "scheduler")
        if "avm" in mods:
            _safe("avm.train", avm.train, oid, "scheduler")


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
    from .engines import vacancy

    vacancy.start_mqtt()
    while not _stop.is_set() and not _leader():
        log.info("another worker holds the scheduler lock; standing by")
        _stop.wait(60)
    st = get_settings()
    last = {"ledger": utcnow(), "daily": None, "monthly": None, "billing": utcnow() - timedelta(hours=1)}
    log.info("worker started")
    while not _stop.is_set():
        now = utcnow()
        if now - last["ledger"] >= timedelta(hours=st.ledger_anchor_hours):
            tick_ledger()
            last["ledger"] = now
        if now.hour == 2 and last["daily"] != now.date():
            tick_daily()
            last["daily"] = now.date()
        if now.day == 1 and now.hour == 3 and last["monthly"] != (now.year, now.month):
            tick_monthly()
            last["monthly"] = (now.year, now.month)
        if now - last["billing"] >= timedelta(minutes=15):
            _safe("billing", tick_billing)
            last["billing"] = now
        _stop.wait(30)
    log.info("worker stopped")
