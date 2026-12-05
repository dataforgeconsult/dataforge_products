"""reconix command line.

  reconix db init                                   create metadata tables
  reconix api                                       start REST API (uvicorn)
  reconix worker                                    start run worker
  reconix validate <config.yaml>                    validate a recon definition
  reconix render <config.yaml> [-p k=v ...]         preview resolved variables / rendered queries
  reconix register <config.yaml> [--comment ..]     create recon / new version
  reconix run <recon_id|config.yaml> [-p k=v] [--wait|--inline]   queue (or run inline) a recon
  reconix execute --run-id <id>                     execute a claimed run (used by worker / spark-submit)
  reconix resume <run_id> [--from-stage S] [--inline]
  reconix status <run_id>
  reconix ssh-check [--hosts h1,h2] [--user u]        verify SSH launch mode (connectivity + remote versions)
  reconix version
  reconix schedule add <recon_id> --cron "0 6 * * 1-5" [--tz Africa/Lagos] [-p k=v] [--skip-date 2026-12-25]
  reconix schedule list|enable|disable|delete|trigger|next <schedule_id>
  reconix scheduler                                 run the scheduler alone (it also runs inside every worker)
  reconix ai-generate <frd.pdf|docx|md|txt>         AI: generate config draft from FRD/PRD
  reconix ai-report <run_id>                        AI: run report
  reconix ai-insights <recon_id> [--days 30]        AI: historical insights
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Optional


def _params(items: Optional[list[str]]) -> dict[str, str]:
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        out[k.strip()] = v
    return out


def _setup_logging() -> None:
    from .settings import get_settings

    logging.basicConfig(level=get_settings().log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    logging.getLogger("py4j").setLevel(logging.WARNING)
    logging.getLogger("kafka").setLevel(logging.WARNING)


def _license(a: argparse.Namespace) -> int:
    from datetime import date
    from pathlib import Path

    from . import licensing

    if a.action == "show":
        print(json.dumps(licensing.summary(licensing.load_license()), indent=2))
        return 0
    if a.action == "verify":
        tok = a.token_or_file
        if len(tok) < 255 and Path(tok).is_file():
            tok = Path(tok).read_text().strip()
        try:
            print(json.dumps(licensing.verify(tok), indent=2))
        except ValueError as e:
            print(f"invalid: {e}")
            return 1
        return 0
    limits = {}
    for item in a.limit or []:
        k, _, v = item.partition("=")
        limits[k.strip()] = None if v.strip().lower() in ("none", "unlimited") else int(v)
    token = licensing.issue(Path(a.key).read_bytes(), a.customer, a.edition, date.fromisoformat(a.expires),
                            a.licence_id, limits, a.feature or [], a.notes)
    print(token)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="reconix")
    sub = ap.add_subparsers(dest="cmd", required=True)
    db = sub.add_parser("db"); db.add_argument("action", choices=["init"])
    sub.add_parser("api")
    sub.add_parser("worker")
    v = sub.add_parser("validate"); v.add_argument("config")
    r = sub.add_parser("render"); r.add_argument("config"); r.add_argument("-p", "--param", action="append")
    g = sub.add_parser("register"); g.add_argument("config"); g.add_argument("--comment"); g.add_argument("--by")
    rn = sub.add_parser("run"); rn.add_argument("target"); rn.add_argument("-p", "--param", action="append")
    rn.add_argument("--wait", action="store_true"); rn.add_argument("--inline", action="store_true")
    ex = sub.add_parser("execute"); ex.add_argument("--run-id", required=True)
    rs = sub.add_parser("resume"); rs.add_argument("run_id"); rs.add_argument("--from-stage")
    rs.add_argument("--inline", action="store_true")
    st = sub.add_parser("status"); st.add_argument("run_id")
    ag = sub.add_parser("ai-generate"); ag.add_argument("file"); ag.add_argument("--model"); ag.add_argument("--hint")
    ar = sub.add_parser("ai-report"); ar.add_argument("run_id"); ar.add_argument("--model")
    sc = sub.add_parser("schedule", help="manage schedules")
    scs = sc.add_subparsers(dest="action", required=True)
    sa = scs.add_parser("add"); sa.add_argument("recon_id"); sa.add_argument("--cron", required=True)
    sa.add_argument("--tz"); sa.add_argument("--name"); sa.add_argument("-p", "--param", action="append")
    sa.add_argument("--overlap", default="skip", choices=["skip", "queue"]); sa.add_argument("--catchup", action="store_true")
    sa.add_argument("--skip-date", action="append")
    sl = scs.add_parser("list"); sl.add_argument("--recon-id")
    for nm in ("enable", "disable", "delete", "trigger", "next"):
        x = scs.add_parser(nm); x.add_argument("schedule_id")
    sub.add_parser("scheduler", help="run the scheduler loop standalone")
    ai = sub.add_parser("ai-insights"); ai.add_argument("recon_id"); ai.add_argument("--days", type=int, default=30)
    ai.add_argument("--model")
    sub.add_parser("version")
    sk = sub.add_parser("ssh-check", help="test SSH launch mode against the configured hosts")
    sk.add_argument("--hosts"); sk.add_argument("--user")
    lc = sub.add_parser("license", help="show the installed licence, or issue one (DataForge only)")
    lcs = lc.add_subparsers(dest="action", required=True)
    lcs.add_parser("show")
    li = lcs.add_parser("issue", help="sign a licence token with DataForge's private key")
    li.add_argument("--key", required=True, help="path to the Ed25519 private key (PEM)")
    li.add_argument("--customer", required=True)
    li.add_argument("--edition", required=True, choices=["essentials", "professional", "enterprise"])
    li.add_argument("--expires", required=True, help="YYYY-MM-DD")
    li.add_argument("--id", dest="licence_id")
    li.add_argument("--limit", action="append", help="override, e.g. active_recons=20 (use 'none' for unlimited)")
    li.add_argument("--feature", action="append", help="add a feature, e.g. ai_drafts")
    li.add_argument("--notes")
    lv = lcs.add_parser("verify", help="check a licence token or file without installing it")
    lv.add_argument("token_or_file")
    a = ap.parse_args(argv)
    if a.cmd == "license":
        return _license(a)
    if a.cmd == "version":  # used by `ssh-check` on remote hosts; no DB / logging needed
        from .remote import local_versions

        print(json.dumps(local_versions()))
        return 0
    _setup_logging()

    from .config.loader import load_config
    from .store import repository as repo
    from .store.db import init_db

    if a.cmd == "validate":
        cfg = load_config(a.config)
        print(json.dumps({"valid": True, "recon_id": cfg.recon_id, "stages": cfg.stage_order()}, indent=2))
        return 0
    if a.cmd == "render":
        from .api.routers.tools import render_preview

        print(json.dumps(render_preview(load_config(a.config), _params(a.param)), indent=2, default=str))
        return 0

    if a.cmd == "ssh-check":
        from .remote import SSHLauncher

        res = SSHLauncher(overrides={"ssh_hosts": a.hosts, "ssh_user": a.user}).check()
        print(json.dumps(res, indent=2))
        return 0 if all(r.get("ok") for r in res) else 1

    init_db()
    if a.cmd == "db":
        print("metadata tables ready")
        return 0
    if a.cmd == "api":
        import uvicorn

        from .settings import get_settings

        s = get_settings()
        uvicorn.run("reconix.api.app:app", host=s.api_host, port=s.api_port, proxy_headers=True)
        return 0
    if a.cmd == "worker":
        from .worker import Worker

        Worker().loop()
        return 0
    if a.cmd == "register":
        cfg = load_config(a.config)
        print(json.dumps(repo.save_recon(cfg, a.by, a.comment), indent=2, default=str))
        return 0
    if a.cmd in ("run", "resume"):
        if a.cmd == "run":
            target = a.target
            if Path(target).exists():
                cfg = load_config(target)
                repo.save_recon(cfg, "cli", "registered by reconix run")
                target = cfg.recon_id
            run = repo.create_run(target, _params(a.param), triggered_by="cli")
        else:
            run = repo.request_resume(a.run_id, a.from_stage)
        rid = run["run_id"]
        print(f"run {rid} queued (attempt {run['attempt']})")
        if a.inline:
            from .engine.runner import ReconRunner

            repo.update_run(rid, status="RUNNING", worker="cli-inline")
            summary = ReconRunner(rid).execute()
            print(json.dumps(summary, indent=2, default=str))
            return 0 if summary.get("status") == "COMPLETED" else 1
        if getattr(a, "wait", False):
            while repo.get_run(rid)["status"] in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
                time.sleep(5)
            print(json.dumps(repo.get_run(rid), indent=2, default=str))
        return 0
    if a.cmd == "execute":
        from .engine.runner import ReconRunner

        summary = ReconRunner(a.run_id).execute()
        return 0 if summary.get("status") == "COMPLETED" else 1
    if a.cmd == "status":
        print(json.dumps({"run": repo.get_run(a.run_id), "stages": repo.get_stages(a.run_id)}, indent=2, default=str))
        return 0
    if a.cmd == "scheduler":
        from .events.publisher import EventPublisher
        from .scheduler import Scheduler

        Scheduler(events=EventPublisher()).loop()
        return 0
    if a.cmd == "schedule":
        from . import scheduler as sch

        if a.action == "add":
            out = sch.create_schedule(a.recon_id, a.cron, a.tz, a.name, _params(a.param), overlap=a.overlap,
                                      catchup=a.catchup, skip_dates=a.skip_date or [], created_by="cli")
        elif a.action == "list":
            out = sch.list_schedules(a.recon_id)
        elif a.action in ("enable", "disable"):
            out = sch.update_schedule(a.schedule_id, enabled=a.action == "enable")
        elif a.action == "delete":
            sch.delete_schedule(a.schedule_id); out = {"deleted": a.schedule_id}
        elif a.action == "trigger":
            out = sch.trigger_now(a.schedule_id, "cli")
        else:
            out = sch.preview(a.schedule_id)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if a.cmd == "ai-generate":
        from .ai.config_gen import generate_config_draft

        p = Path(a.file)
        d = generate_config_draft(p.name, p.read_bytes(), model=a.model, hint=a.hint, created_by="cli")
        print(json.dumps(d, indent=2, default=str))
        return 0
    if a.cmd == "ai-report":
        from .ai.reports import generate_run_report

        print(generate_run_report(a.run_id, model=a.model)["content"])
        return 0
    if a.cmd == "ai-insights":
        from .ai.insights import recon_insights

        print(json.dumps(recon_insights(a.recon_id, a.days, model=a.model), indent=2, default=str))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
