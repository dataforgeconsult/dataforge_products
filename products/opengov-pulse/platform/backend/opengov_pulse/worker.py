"""Background worker: scheduled work for every active organisation.

Run exactly one replica (`ogp worker`).  It also takes an advisory lock in PostgreSQL so an accidental second replica idles.
  * daily 02:00 UTC - re-run anomaly detection, publish changed datasets onto the integrity chain
  * hourly - escalate overdue grievances
  * every 15 min - trial expiry reminders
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

log = logging.getLogger("ogp.worker")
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
    from .engines import executive, opendata

    for oid, mods in _active_orgs():
        if "executive" in mods:
            _safe("executive.detect", executive.detect, oid, "scheduler")
        for slug in opendata.available(oid, mods):
            _safe("opendata.publish", opendata.publish, oid, slug, "scheduler")


def tick_hourly():
    """Grievance SLA escalation: overdue complaints are recorded once in the history (visible to the public)."""
    from sqlalchemy import select as _select

    from .db import Grievance, aware

    now = utcnow()
    with session_scope() as s:
        for g in s.execute(_select(Grievance).where(Grievance.status.notin_(["resolved", "closed", "rejected"]), Grievance.due_at < now)).scalars():
            if not any(h.get("status") == "overdue" for h in g.history):
                g.history = [*g.history, {"at": now.isoformat(), "status": "overdue", "note": "Response deadline passed - escalated to agency head",
                                          "public_note": "Escalated: response deadline passed"}]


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
            last["billing"] = now
        _stop.wait(30)
    log.info("worker stopped")
