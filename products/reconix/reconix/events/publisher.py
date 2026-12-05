"""Run-flow events -> Kafka topic (for UI visibility) + run_events table (fallback / history).

Event envelope (JSON, key = run_id so all events of a run land in one partition, in order):
{
  "event_id": "...", "event_type": "STAGE_COMPLETED", "ts": "2026-11-06T20:00:00Z",
  "recon_id": "...", "run_id": "...", "attempt": 1, "stage": "leg:switch_vs_cbs",
  "status": "COMPLETED", "payload": {...}
}
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from ..settings import Settings, get_settings
from ..store import repository as repo

log = logging.getLogger(__name__)

EVENT_TYPES = [
    "RUN_QUEUED", "RUN_STARTED", "RUN_RESUMED", "STAGE_STARTED", "STAGE_COMPLETED", "STAGE_SKIPPED",
    "STAGE_FAILED", "LEG_METRICS", "ALERT_RAISED", "NOTIFICATION_SENT", "AI_REPORT_READY", "RUN_COMPLETED",
    "RUN_FAILED", "RUN_CANCELLED", "HEARTBEAT", "SCHEDULE_FIRED", "SCHEDULE_SKIPPED",
]


class EventPublisher:
    def __init__(self, settings: Optional[Settings] = None, persist: bool = True):
        self.s = settings or get_settings()
        self.persist = persist
        self._producer = None
        from .. import licensing

        if self.s.kafka_enabled and not licensing.current().has("kafka_events"):
            log.warning("Kafka events are not included in the %s edition; events go to the database only", licensing.current().name)
        elif self.s.kafka_enabled:
            try:
                from kafka import KafkaProducer

                kw: dict[str, Any] = dict(
                    bootstrap_servers=[x.strip() for x in self.s.kafka_bootstrap_servers.split(",")],
                    client_id=self.s.kafka_client_id,
                    security_protocol=self.s.kafka_security_protocol,
                    key_serializer=lambda k: (k or "").encode(),
                    value_serializer=lambda v: json.dumps(v, default=str).encode(),
                    acks="all", retries=5, linger_ms=50,
                )
                if self.s.kafka_sasl_mechanism:
                    kw.update(sasl_mechanism=self.s.kafka_sasl_mechanism,
                              sasl_plain_username=self.s.kafka_sasl_username,
                              sasl_plain_password=self.s.kafka_sasl_password)
                if self.s.kafka_ssl_cafile:
                    kw["ssl_cafile"] = self.s.kafka_ssl_cafile
                self._producer = KafkaProducer(**kw)
            except Exception as e:  # never fail a recon because the event bus is down
                log.error("Kafka producer unavailable (%s); events persisted to DB only", e)

    def emit(self, event_type: str, recon_id: str, run_id: Optional[str] = None, stage: Optional[str] = None,
             status: Optional[str] = None, attempt: Optional[int] = None, **payload: Any) -> dict[str, Any]:
        evt = {
            "event_id": uuid.uuid4().hex,
            "event_type": event_type,
            "ts": datetime.now(timezone.utc).isoformat(),
            "recon_id": recon_id,
            "run_id": run_id,
            "attempt": attempt,
            "stage": stage,
            "status": status,
            "payload": payload,
        }
        if self._producer is not None:
            try:
                self._producer.send(self.s.kafka_topic, key=run_id or recon_id, value=evt)
            except Exception as e:
                log.warning("kafka send failed: %s", e)
        if self.persist:
            try:
                repo.add_event(evt)
            except Exception as e:
                log.warning("event persist failed: %s", e)
        log.info("event %s %s %s", event_type, stage or "", status or "")
        return evt

    def flush(self) -> None:
        if self._producer is not None:
            try:
                self._producer.flush(timeout=30)
            except Exception as e:
                log.warning("kafka flush failed: %s", e)

    def close(self) -> None:
        if self._producer is not None:
            self.flush()
            self._producer.close(timeout=10)
