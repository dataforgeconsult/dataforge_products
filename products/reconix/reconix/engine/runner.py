"""Run orchestrator - executes a recon as an ordered list of resumable stages.

Stages (in order):
    dataset:<name>   read + transform + persist + register temp view   (checkpointed)
    leg:<name>       match + metrics + register leg views              (checkpointed)
    sink:<leg>       write exceptions / matched to configured sinks    (recorded, skipped on resume)
    metrics          summary, metrics sink, alerts                     (recorded)
    notify           AI run report + email                             (recorded)

Resume: a COMPLETED stage with a checkpoint is restored from checkpoint storage (lazy parquet read + view
registration); a COMPLETED sink/metrics/notify stage is skipped; everything after the failure point re-runs.
Variables are frozen at the first attempt, so a resumed run renders identical queries.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import socket
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Optional

from ..config.models import DatasetConfig, LegConfig, OutputConfig, ReconConfig, SinkConfig
from ..connections.spark_bind import bind_dataset, bind_sink
from ..connectors.writers import write_sink
from ..events.publisher import EventPublisher
from ..settings import Settings, get_settings
from ..spark_session import build_spark
from ..store import repository as repo
from ..store.db import utcnow
from ..templating import decode_context, deep_render, encode_context, jsonable, resolve_variables
from .alerts import evaluate_alerts
from .datasets import build_dataset, finalize_dataset
from .legs import (CONSOLIDATED_STATUS, LegResult, build_outputs, compute_leg_metrics, consolidate,
                   consolidated_metrics, run_leg)

log = logging.getLogger(__name__)
SINK_CATEGORIES = ["exceptions", "forward_unmatched", "backward_unmatched", "mismatched", "duplicates", "matched"]


def _rebuild(original, bound):
    """Re-validate a model after connection binding (keeps enum types)."""
    if bound is original:
        return original
    return type(original).model_validate(bound.model_dump(by_alias=True))


class RunCancelled(RuntimeError):
    pass


class _AlreadyNotified(Exception):
    pass


class ReconRunner:
    def __init__(self, run_id: str, settings: Optional[Settings] = None, spark=None,
                 events: Optional[EventPublisher] = None):
        self.run_id = run_id
        self.s = settings or get_settings()
        self._external_spark = spark is not None
        self.spark = spark
        self.events = events or EventPublisher(self.s)
        self.leg_results: dict[str, LegResult] = {}
        self.pair_cfg: dict[str, LegConfig] = {}
        self.stage_metrics: dict[str, dict[str, Any]] = {}
        self.persisted: list[Any] = []
        self._cancel = threading.Event()
        self._stop_hb = threading.Event()

    # ------------------------------------------------------------------ helpers
    def _emit(self, event_type: str, stage: Optional[str] = None, status: Optional[str] = None, **payload: Any):
        return self.events.emit(event_type, self.cfg.recon_id, self.run_id, stage=stage, status=status,
                                attempt=self.run["attempt"], **payload)

    def _ckpt_path(self, stage: str, part: str = "") -> str:
        base = f"{self.s.checkpoint_dir.rstrip('/')}/{self.cfg.recon_id}/{self.run_id}/{stage.replace(':', '_')}"
        return f"{base}/{part}" if part else base

    def _build_context(self) -> dict[str, Any]:
        cfg, run = self.cfg, self.run
        if run.get("context"):
            frozen = decode_context(run["context"])
        else:
            rp = run.get("params") or {}
            builtins = {"recon_id": cfg.recon_id, "recon_name": cfg.name, "run_id": self.run_id,
                        "version": run["version"], "run_ts": datetime.utcnow(),
                        # set for scheduled runs (fire time in the schedule's time zone), else None
                        "scheduled_at": datetime.fromisoformat(rp["scheduled_at"]) if rp.get("scheduled_at") else None,
                        "schedule_id": rp.get("schedule_id")}
            # parameter defaults may themselves be templates (e.g. "{{ yesterday() }}"); runtime params win
            params = resolve_variables({**cfg.parameters, **{k: v for k, v in rp.items()
                                                             if k not in ("scheduled_at", "schedule_id")}}, builtins)
            base = {**builtins, **params}
            variables = resolve_variables(cfg.variables, base)
            frozen = {**base, **variables}
            frozen.setdefault("business_date", frozen.get("run_date"))
            repo.update_run(self.run_id, context=encode_context(frozen),
                            business_date=str(frozen.get("business_date") or "") or None)
        return {**frozen, "attempt": run["attempt"]}

    def _plan(self) -> list[tuple[str, str, Any]]:
        plan: list[tuple[str, str, Any]] = []
        for name in self.cfg.stage_order():
            ds = self.cfg.dataset(name)
            if ds is not None:
                plan.append((f"dataset:{name}", "dataset", ds))
            else:
                leg = self.cfg.leg(name)
                for pair in leg.pairs():  # anchor vs right, then anchor vs each additional source
                    self.pair_cfg[pair.name] = pair
                    plan.append((f"leg:{pair.name}", "leg", pair))
                    plan.append((f"sink:{pair.name}", "sink", pair))
                if leg.multi_source:
                    plan.append((f"consolidate:{name}", "consolidate", leg))
        plan.append(("metrics", "metrics", None))
        plan.append(("notify", "notify", None))
        return plan

    def _heartbeat_loop(self) -> None:
        while not self._stop_hb.wait(self.s.heartbeat_seconds):
            try:
                status = repo.heartbeat(self.run_id)
                if status == "CANCEL_REQUESTED" and not self._cancel.is_set():
                    log.warning("cancel requested for %s", self.run_id)
                    self._cancel.set()
                    if self.spark is not None:
                        self.spark.sparkContext.cancelAllJobs()
            except Exception as e:  # pragma: no cover
                log.warning("heartbeat failed: %s", e)

    def _persist(self, df):
        self.persisted.append(df)
        return df

    # ------------------------------------------------------------------ stage implementations
    def _dataset_stage(self, name: str, raw: DatasetConfig, restore_from: Optional[str]) -> dict[str, Any]:
        ds = DatasetConfig.model_validate(deep_render(raw.model_dump(by_alias=True), {**self.ctx, "this": "__THIS__"}))
        ds = _rebuild(ds, bind_dataset(self.spark, ds))
        if restore_from:
            df = self.spark.read.parquet(restore_from) if self.cfg.resume.checkpoint_format == "parquet" else \
                self.spark.read.orc(restore_from)
            self._persist(finalize_dataset(df, ds))
            return {"restored": True}
        df = build_dataset(self.spark, ds, self.ctx)
        df = self._persist(finalize_dataset(df, ds))
        rows = df.count() if ds.count_rows else None  # materialises the cache
        do_ckpt = ds.checkpoint if ds.checkpoint is not None else self.cfg.resume.checkpoint_datasets
        metrics: dict[str, Any] = {"rows": rows, "columns": len(df.columns),
                                   "partitions": df.rdd.getNumPartitions()}
        if do_ckpt:
            path = self._ckpt_path(name)
            df.write.mode("overwrite").format(self.cfg.resume.checkpoint_format).save(path)
            metrics["checkpoint_path"] = path
        return metrics

    def _register_leg_views(self, leg: LegConfig, res: LegResult) -> None:
        if not leg.register_views:
            return
        out = build_outputs(leg, res, self.ctx, "all")
        n = leg.name
        res.result.createOrReplaceTempView(f"{n}_result")
        for key, view in (("matched", "matched"), ("mismatched", "mismatched"), ("exceptions", "exceptions"),
                          ("duplicates", "duplicates")):
            if out.get(key) is not None:
                out[key].createOrReplaceTempView(f"{n}_{view}")
        for key, view in (("view_forward_unmatched", "forward_unmatched"), ("view_backward_unmatched", "backward_unmatched")):
            if out.get(key) is not None:
                out[key].createOrReplaceTempView(f"{n}_{view}")
        if out.get("duplicates") is None:  # keep the view contract stable for downstream SQL
            out["mismatched"].limit(0).createOrReplaceTempView(f"{n}_duplicates")

    def _leg_stage(self, name: str, raw: LegConfig, restore_from: Optional[str]) -> dict[str, Any]:
        leg = LegConfig.model_validate(deep_render(raw.model_dump(exclude={"output"}), {**self.ctx, "leg": raw.name}))
        leg = leg.model_copy(update={"output": raw.output})
        if restore_from:
            fmt = self.cfg.resume.checkpoint_format
            rd = (lambda p: self.spark.read.format(fmt).load(p))
            res = LegResult(result=rd(f"{restore_from}/result"))
            st = next(x for x in repo.get_stages(self.run_id) if x["name"] == name)
            m = st.get("metrics") or {}
            if m.get("has_dup_left"):
                res.dup_left = rd(f"{restore_from}/dup_left")
            if m.get("has_dup_right"):
                res.dup_right = rd(f"{restore_from}/dup_right")
            self.leg_results[raw.name] = res
            self._register_leg_views(leg, res)
            return {"restored": True}
        left, right = self.spark.table(leg.left), self.spark.table(leg.right)
        res = run_leg(self.spark, leg, left, right)
        for df in (res.result, res.dup_left, res.dup_right):
            if df is not None:
                self._persist(df)
        metrics = compute_leg_metrics(leg, res, left_count_fn=left.count, right_count_fn=right.count)
        metrics["has_dup_left"] = res.dup_left is not None
        metrics["has_dup_right"] = res.dup_right is not None
        self.leg_results[raw.name] = res
        self._register_leg_views(leg, res)
        do_ckpt = leg.checkpoint if leg.checkpoint is not None else self.cfg.resume.checkpoint_legs
        if do_ckpt:
            path = self._ckpt_path(name)
            fmt = self.cfg.resume.checkpoint_format
            res.result.write.mode("overwrite").format(fmt).save(f"{path}/result")
            if res.dup_left is not None:
                res.dup_left.write.mode("overwrite").format(fmt).save(f"{path}/dup_left")
            if res.dup_right is not None:
                res.dup_right.write.mode("overwrite").format(fmt).save(f"{path}/dup_right")
            metrics["checkpoint_path"] = path
        self._emit("LEG_METRICS", stage=name, status="COMPLETED", metrics=metrics)
        return metrics

    def _sink_stage(self, name: str, raw: LegConfig) -> dict[str, Any]:
        res = self.leg_results[raw.name]
        output: OutputConfig = raw.output if self._has_sink(raw.output) else self.cfg.default_output
        outs = build_outputs(raw, res, self.ctx, output.column_mode, output.include_record_json,
                             output.columns, output.include_meta)
        written: dict[str, str] = {}
        for cat in SINK_CATEGORIES:
            sink: Optional[SinkConfig] = getattr(output, cat)
            df = outs.get(cat)
            if sink is None or df is None:
                continue
            sink_r = SinkConfig.model_validate(deep_render(sink.model_dump(), {**self.ctx, "leg": raw.name, "category": cat}))
            sink_r = _rebuild(sink_r, bind_sink(self.spark, sink_r))
            write_sink(self.spark, df, sink_r)
            written[cat] = sink_r.path or sink_r.table or sink_r.topic or sink_r.tempview or sink_r.connector.value
        return {"written": written}

    def _consolidate_stage(self, name: str, leg: LegConfig, write: bool = True) -> dict[str, Any]:
        """Line up every comparison of a multi-source leg on the anchor records; register views, write sinks."""
        pairs = leg.pairs()
        req = [True] + [s.required for s in leg.additional_sources]
        inputs = [(src, r, self.leg_results[p.name]) for src, r, p in zip(leg.source_names(), req, pairs)]
        df = self._persist(consolidate(leg, inputs))
        from pyspark.sql import functions as F

        exc = df.filter(F.col(CONSOLIDATED_STATUS) != "ALL_MATCHED")
        if leg.register_views:
            df.createOrReplaceTempView(f"{leg.name}_consolidated")
            exc.createOrReplaceTempView(f"{leg.name}_consolidated_exceptions")
        m = consolidated_metrics(df, leg.source_names())
        if write:
            output: OutputConfig = leg.output if self._has_sink(leg.output) else self.cfg.default_output
            meta = [F.lit(self.ctx["recon_id"]).alias("recon_id"), F.lit(self.ctx["run_id"]).alias("run_id"),
                    F.lit(leg.name).alias("leg"), F.lit(str(self.ctx.get("business_date", ""))).alias("business_date")]
            written: dict[str, str] = {}
            for cat, frame in (("consolidated", df), ("consolidated_exceptions", exc)):
                sink: Optional[SinkConfig] = getattr(output, cat)
                if sink is None:
                    continue
                sink_r = SinkConfig.model_validate(deep_render(sink.model_dump(), {**self.ctx, "leg": leg.name, "category": cat}))
                sink_r = _rebuild(sink_r, bind_sink(self.spark, sink_r))
                write_sink(self.spark, frame.select(*meta, "*", F.current_timestamp().alias("recon_ts")), sink_r)
                written[cat] = sink_r.path or sink_r.table or sink_r.topic or sink_r.tempview or sink_r.connector.value
            m["written"] = written
            self._emit("LEG_METRICS", stage=name, status="COMPLETED", metrics=m)
        return m

    @staticmethod
    def _has_sink(o: OutputConfig) -> bool:
        return any(getattr(o, c) is not None for c in SINK_CATEGORIES)

    def _summary(self, status: str, error: Optional[str] = None, failed_stage: Optional[str] = None) -> dict[str, Any]:
        started = self.started_at
        dur = (utcnow() - started).total_seconds() if started else None
        datasets, legs, stages, consolidated = {}, {}, [], {}
        for st in repo.get_stages(self.run_id):
            m = st.get("metrics") or {}
            stages.append({"name": st["name"], "status": st["status"], "duration_seconds": st.get("duration_seconds")})
            if st["kind"] == "dataset":
                datasets[st["name"].split(":", 1)[1]] = {"rows": m.get("rows"), "duration_seconds": st.get("duration_seconds")}
            elif st["kind"] == "leg" and "matched" in m:
                legs[st["name"].split(":", 1)[1]] = {k: v for k, v in m.items() if k not in ("checkpoint_path",)}
            elif st["kind"] == "consolidate" and "anchor_records" in m:
                consolidated[st["name"].split(":", 1)[1]] = m
        totals = {k: sum(l.get(k, 0) or 0 for l in legs.values())
                  for k in ("matched", "mismatched", "forward_unmatched", "backward_unmatched", "exceptions")}
        return jsonable({
            "recon_id": self.cfg.recon_id, "recon_name": self.cfg.name, "version": self.run["version"],
            "run_id": self.run_id, "attempt": self.run["attempt"], "status": status,
            "business_date": str(self.ctx.get("business_date") or ""), "started_at": started,
            "ended_at": utcnow(), "duration_seconds": dur, "datasets": datasets, "legs": legs,
            "totals": totals, "stages": stages, "consolidated": consolidated, "error": error, "failed_stage": failed_stage,
            "spark_app_id": getattr(self, "spark_app_id", None),
        })

    def _metrics_stage(self) -> dict[str, Any]:
        summary = self._summary("COMPLETED")
        history = [h["summary"] for h in repo.run_history(self.cfg.recon_id, self.cfg.alerts.lookback_runs + 1)
                   if h["run_id"] != self.run_id and h["status"] == "COMPLETED" and h.get("summary")]
        alerts = evaluate_alerts(self.cfg.alerts, summary, history)
        if alerts:
            repo.add_alerts(alerts)
            for a in alerts:
                self._emit("ALERT_RAISED", status=a["severity"], alert=a)
        if self.cfg.metrics_sink is not None and summary["legs"]:
            rows = [{"recon_id": summary["recon_id"], "run_id": self.run_id, "business_date": summary["business_date"],
                     "leg": leg, "direction": m["direction"], "left_count": m["left_count"], "right_count": m["right_count"],
                     "matched": m["matched"], "mismatched": m["mismatched"], "forward_unmatched": m["forward_unmatched"],
                     "backward_unmatched": m["backward_unmatched"], "duplicates_left": m["duplicates_left"],
                     "duplicates_right": m["duplicates_right"], "exceptions": m["exceptions"],
                     "match_rate_forward": float(m["match_rate_forward"] or 0.0), "duration_seconds": float(summary["duration_seconds"] or 0),
                     "run_ts": str(utcnow())} for leg, m in summary["legs"].items()]
            sink = SinkConfig.model_validate(deep_render(self.cfg.metrics_sink.model_dump(), self.ctx))
            sink = _rebuild(sink, bind_sink(self.spark, sink))
            write_sink(self.spark, self.spark.createDataFrame(rows), sink)
        self.alerts = alerts
        return {"alerts": len(alerts)}

    def _exception_sample(self, limit: int) -> Optional[bytes]:
        buf, writer, header = io.StringIO(), None, None
        n = 0
        for leg_name, res in self.leg_results.items():
            leg = self.pair_cfg.get(leg_name) or self.cfg.leg(leg_name)
            exc = build_outputs(leg, res, self.ctx, "compact")["exceptions"]
            if exc is None:
                continue
            for row in exc.limit(max(limit - n, 0)).collect():
                d = row.asDict()
                d["mismatch_fields"] = ";".join(d.get("mismatch_fields") or [])
                if writer is None:
                    header = list(d.keys())
                    writer = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore")
                    writer.writeheader()
                writer.writerow({k: d.get(k) for k in header})
                n += 1
            if n >= limit:
                break
        return buf.getvalue().encode() if n else None

    def _notify(self, summary: dict[str, Any], alerts: list[dict[str, Any]]) -> dict[str, Any]:
        from ..notify.email import build_email, recipients_for, send_email

        n = self.cfg.notifications
        ai_text = None
        from .. import licensing

        if (self.s.ai_enabled and self.s.ai_auto_run_report and self.s.ai_gateway_api_key
                and licensing.current().has("ai_reports")):
            try:
                from ..ai.reports import generate_run_report

                ai_text = generate_run_report(self.run_id, summary_override=summary, alerts_override=alerts)["content"]
                self._emit("AI_REPORT_READY")
            except Exception as e:
                log.warning("AI run report failed: %s", e)
        to = recipients_for(n, summary["status"], bool(alerts))
        if not to:
            return {"email": "no recipients"}
        subject, html = build_email(summary, n, self.ctx, alerts, ai_text if n.include_ai_report else None, self.s)
        attachments = []
        if n.attach_exception_sample and summary["status"] == "COMPLETED" and self.leg_results:
            try:
                data = self._exception_sample(n.sample_rows)
                if data:
                    attachments.append((f"{self.cfg.recon_id}_{self.run_id}_exceptions_sample.csv", data, "text/csv"))
            except Exception as e:
                log.warning("exception sample failed: %s", e)
        import json

        attachments.append((f"{self.run_id}_summary.json", json.dumps(summary, indent=2, default=str).encode(), "application/json"))
        sent = send_email(to, subject, html, n.cc, attachments, self.s)
        if sent:
            self._emit("NOTIFICATION_SENT", recipients=to)
        return {"email": "sent" if sent else "skipped", "recipients": to}

    # ------------------------------------------------------------------ main
    def execute(self) -> dict[str, Any]:
        self.run = repo.get_run(self.run_id)
        self.cfg: ReconConfig = repo.get_config(self.run["recon_id"], self.run["version"])[0]
        resume = bool(self.run.get("resume"))
        self.alerts: list[dict[str, Any]] = []
        prev_start = self.run.get("started_at")
        self.started_at = datetime.fromisoformat(prev_start.rstrip("Z")) if (resume and prev_start) else utcnow()
        repo.update_run(self.run_id, status="RUNNING", started_at=self.started_at, ended_at=None, error=None,
                        pid=os.getpid(), worker=self.run.get("worker") or socket.gethostname(), heartbeat_at=utcnow())
        current: Optional[str] = None
        hb = threading.Thread(target=self._heartbeat_loop, daemon=True)
        try:
            self.ctx = self._build_context()
            plan = self._plan()
            stages = repo.ensure_stages(self.run_id, [(n, k) for n, k, _ in plan])
            self._emit("RUN_RESUMED" if resume else "RUN_STARTED", status="RUNNING",
                       stages=[n for n, _, _ in plan], business_date=str(self.ctx.get("business_date") or ""))
            if self.spark is None:
                self.spark = build_spark(f"{self.s.spark_app_prefix}-{self.cfg.recon_id}-{self.run_id[-8:]}", self.cfg.spark_conf, self.s)
            from ..fuzzy import register_spark

            register_spark(self.spark)  # fuzzy_score() for dataset filters, derived columns and leg conditions
            self.spark_app_id = self.spark.sparkContext.applicationId
            repo.update_run(self.run_id, spark_app_id=self.spark_app_id)
            hb.start()

            for name, kind, obj in plan:
                if self._cancel.is_set():
                    raise RunCancelled("cancelled by user")
                current = name
                st = stages[name]
                done = st["status"] == "COMPLETED"
                ckpt = (st.get("metrics") or {}).get("checkpoint_path") or st.get("checkpoint_path")
                if done and kind in ("sink", "metrics", "notify"):
                    self._emit("STAGE_SKIPPED", stage=name, status="SKIPPED", reason="completed in previous attempt")
                    continue
                if kind == "notify":
                    break  # handled after the loop so failures also notify
                t0 = time.time()
                repo.update_run(self.run_id, current_stage=name)
                if not done:
                    repo.update_stage(self.run_id, name, status="RUNNING", started_at=utcnow(), error=None,
                                      attempt=self.run["attempt"])
                    self._emit("STAGE_STARTED", stage=name, status="RUNNING", kind=kind)
                if self.s.debug_fail_stage and self.s.debug_fail_stage == name and not resume:
                    raise RuntimeError(f"debug failure injected at {name}")
                restore = ckpt if (done and ckpt) else None
                if kind == "consolidate":
                    m = self._consolidate_stage(name, obj, write=not done)
                    if done:
                        self._emit("STAGE_SKIPPED", stage=name, status="RESTORED", reason="views rebuilt from legs")
                        continue
                elif kind == "dataset":
                    m = self._dataset_stage(name, obj, restore)
                elif kind == "leg":
                    m = self._leg_stage(name, obj, restore)
                elif kind == "sink":
                    m = self._sink_stage(name, obj)
                else:
                    m = self._metrics_stage()
                if restore:
                    self._emit("STAGE_SKIPPED", stage=name, status="RESTORED", checkpoint=restore)
                    continue
                dur = time.time() - t0
                repo.update_stage(self.run_id, name, status="COMPLETED", ended_at=utcnow(), duration_seconds=dur,
                                  metrics=jsonable(m), checkpoint_path=m.get("checkpoint_path"))
                self._emit("STAGE_COMPLETED", stage=name, status="COMPLETED", duration_seconds=dur, metrics=jsonable(m))

            summary = self._summary("COMPLETED")
            summary["alerts"] = len(self.alerts)
            try:
                if stages["notify"]["status"] == "COMPLETED":
                    raise _AlreadyNotified()
                repo.update_stage(self.run_id, "notify", status="RUNNING", started_at=utcnow())
                nres = self._notify(summary, self.alerts)
                repo.update_stage(self.run_id, "notify", status="COMPLETED", ended_at=utcnow(), metrics=jsonable(nres))
            except _AlreadyNotified:
                pass
            except Exception as e:  # notification failure must not fail a completed recon
                log.error("notification failed: %s", e)
                repo.update_stage(self.run_id, "notify", status="FAILED", error=str(e)[:4000])
            summary = self._summary("COMPLETED")
            summary["alerts"] = len(self.alerts)
            repo.update_run(self.run_id, status="COMPLETED", ended_at=utcnow(), summary=summary,
                            duration_seconds=summary["duration_seconds"], current_stage=None)
            self._emit("RUN_COMPLETED", status="COMPLETED", summary=summary)
            return summary
        except Exception as e:
            cancelled = isinstance(e, RunCancelled) or self._cancel.is_set()
            status = "CANCELLED" if cancelled else "FAILED"
            err = f"{type(e).__name__}: {e}"
            log.error("run %s %s at %s: %s\n%s", self.run_id, status, current, err, traceback.format_exc())
            if current:
                repo.update_stage(self.run_id, current, status="FAILED", ended_at=utcnow(), error=traceback.format_exc()[-8000:])
                self._emit("STAGE_FAILED", stage=current, status="FAILED", error=err)
            summary = self._summary(status, err, current) if hasattr(self, "cfg") and hasattr(self, "ctx") else {
                "run_id": self.run_id, "status": status, "error": err}
            repo.update_run(self.run_id, status=status, ended_at=utcnow(), error=err[:8000], summary=summary)
            if hasattr(self, "cfg"):
                self._emit("RUN_CANCELLED" if cancelled else "RUN_FAILED", status=status, error=err, failed_stage=current,
                           resumable=True)
                if not cancelled and hasattr(self, "ctx"):
                    try:
                        alerts = evaluate_alerts(self.cfg.alerts, {**summary, "legs": {}}, [])
                        repo.add_alerts(alerts)
                        self._notify(summary, alerts)
                    except Exception as ne:
                        log.error("failure notification failed: %s", ne)
            return summary
        finally:
            self._stop_hb.set()
            for df in self.persisted:
                try:
                    df.unpersist()
                except Exception:
                    pass
            self.events.flush()
            if self.spark is not None and not self._external_spark:
                self.spark.stop()
