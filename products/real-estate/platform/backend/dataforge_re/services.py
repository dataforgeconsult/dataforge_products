"""Cross-cutting services: tamper-evident audit log, usage metering, events (Kafka), email, background jobs."""
from __future__ import annotations

import hashlib
import json
import logging
import smtplib
import threading
import traceback
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Callable, Optional

from sqlalchemy import select

from .db import AuditLog, Job, UsageCounter, session_scope, to_dict, utcnow
from .settings import get_settings

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ audit
def audit(s, org_id: Optional[str], actor: str, action: str, target: str = "", detail: Optional[dict] = None, ip: str = ""):
    prev = s.execute(select(AuditLog.hash).where(AuditLog.org_id == org_id).order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(1)).scalar()
    prev = prev or ""
    at = utcnow()
    body = json.dumps({"org": org_id, "actor": actor, "action": action, "target": target, "detail": detail or {}, "at": at.isoformat(), "prev": prev},
                      sort_keys=True, default=str)
    h = hashlib.sha256(body.encode()).hexdigest()
    s.add(AuditLog(org_id=org_id, actor=actor, action=action, target=target, detail=detail or {}, ip=ip, prev_hash=prev, hash=h, at=at))
    emit("audit." + action, {"org_id": org_id, "actor": actor, "target": target})


def verify_audit_chain(s, org_id: str) -> dict[str, Any]:
    rows = s.execute(select(AuditLog).where(AuditLog.org_id == org_id).order_by(AuditLog.at, AuditLog.id)).scalars().all()
    prev = ""
    for r in rows:
        at = r.at if r.at.tzinfo else r.at.replace(tzinfo=timezone.utc)
        body = json.dumps({"org": r.org_id, "actor": r.actor, "action": r.action, "target": r.target, "detail": r.detail or {}, "at": at.isoformat(), "prev": prev},
                          sort_keys=True, default=str)
        if r.prev_hash != prev or hashlib.sha256(body.encode()).hexdigest() != r.hash:
            return {"valid": False, "broken_at": r.id, "entries": len(rows)}
        prev = r.hash
    return {"valid": True, "entries": len(rows)}


# ------------------------------------------------------------------ usage metering
def meter(s, org_id: str, metric: str, qty: int = 1):
    period = utcnow().strftime("%Y-%m")
    row = s.execute(select(UsageCounter).where(UsageCounter.org_id == org_id, UsageCounter.metric == metric, UsageCounter.period == period)).scalar_one_or_none()
    if row is None:
        s.add(UsageCounter(org_id=org_id, metric=metric, period=period, count=qty))
    else:
        row.count += qty


def usage(s, org_id: str, period: Optional[str] = None) -> dict[str, int]:
    period = period or utcnow().strftime("%Y-%m")
    rows = s.execute(select(UsageCounter).where(UsageCounter.org_id == org_id, UsageCounter.period == period)).scalars().all()
    return {r.metric: r.count for r in rows}


# ------------------------------------------------------------------ events
_producer = None
_producer_failed = False


def emit(event_type: str, payload: dict[str, Any]):
    global _producer, _producer_failed
    s = get_settings()
    if not s.kafka_bootstrap_servers or _producer_failed:
        return
    try:
        if _producer is None:
            from kafka import KafkaProducer

            _producer = KafkaProducer(bootstrap_servers=s.kafka_bootstrap_servers.split(","), acks=1, linger_ms=50,
                                      value_serializer=lambda v: json.dumps(v, default=str).encode(),
                                      key_serializer=lambda k: (k or "").encode())
        _producer.send(s.kafka_topic, key=payload.get("org_id") or "", value={"type": event_type, "at": utcnow().isoformat(), **payload})
    except Exception as e:  # events must never break requests
        log.warning("Kafka unavailable (%s); events disabled for this process", e)
        _producer_failed = True


# ------------------------------------------------------------------ email
OUTBOX: list[dict[str, Any]] = []   # dev/test capture when SMTP is not configured


def send_email(to: str | list[str], subject: str, text: str, html: Optional[str] = None) -> bool:
    s = get_settings()
    tos = [to] if isinstance(to, str) else list(to)
    if not s.smtp_host:
        OUTBOX.append({"to": tos, "subject": subject, "text": text})
        del OUTBOX[:-200]
        log.info("email (not sent, SMTP unset) to=%s subject=%s", tos, subject)
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, ", ".join(tos), subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password)
            smtp.send_message(msg)
        return True
    except Exception as e:
        log.error("email failed: %s", e)
        return False


# ------------------------------------------------------------------ background jobs (thread pool; swap for a queue worker at scale)
JOB_HANDLERS: dict[str, Callable[[str, dict[str, Any]], dict[str, Any]]] = {}
_sem = threading.Semaphore(4)


def job_handler(kind: str):
    def deco(fn):
        JOB_HANDLERS[kind] = fn
        return fn
    return deco


def submit_job(org_id: Optional[str], kind: str, params: dict[str, Any], actor: str = "system", wait: bool = False) -> dict[str, Any]:
    if kind not in JOB_HANDLERS:
        raise ValueError(f"unknown job kind {kind}")
    with session_scope() as s:
        j = Job(org_id=org_id, kind=kind, params=params, created_by=actor)
        s.add(j)
        s.flush()
        jid = j.id
    if wait:
        _run(jid)
    else:
        threading.Thread(target=_run, args=(jid,), daemon=True).start()
    with session_scope() as s:
        return to_dict(s.get(Job, jid))


def _run(jid: str):
    with _sem:
        with session_scope() as s:
            j = s.get(Job, jid)
            j.status, j.started_at = "running", utcnow()
            kind, org, params = j.kind, j.org_id, dict(j.params)
        try:
            result = JOB_HANDLERS[kind](org, params) or {}
            status, err = "succeeded", None
        except Exception as e:
            log.exception("job %s failed", jid)
            result, status, err = {}, "failed", f"{e}\n{traceback.format_exc(limit=3)}"
        with session_scope() as s:
            j = s.get(Job, jid)
            j.status, j.result, j.error, j.finished_at = status, result, err, utcnow()
        emit("job." + status, {"org_id": org, "job_id": jid, "kind": kind})


def now() -> datetime:
    return datetime.now(timezone.utc)
