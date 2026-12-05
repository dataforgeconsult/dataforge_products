"""Worker: claims QUEUED runs and executes each in its own process (one Spark driver per run).

Launch modes (RECONIX_SPARK_LAUNCH_MODE, or per recon `execution.launch_mode`)
  python        python -m reconix.cli execute --run-id X   (driver = this pod/host, client mode)
  ssh           ssh <user>@<spark master/edge> 'reconix execute --run-id X'  (driver on the remote node)
  spark-submit  $SPARK_HOME/bin/spark-submit --master <url> --deploy-mode client reconix_entry.py --run-id X
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from .settings import Settings, get_settings
from .store import repository as repo
from .store.db import init_db, utcnow

log = logging.getLogger(__name__)


def launch_command(run_id: str, s: Settings) -> list[str]:
    if s.spark_launch_mode == "spark-submit":
        entry = str(Path(__file__).parent / "entry.py")
        cmd = [f"{s.spark_home}/bin/spark-submit", "--master", s.spark_master_url, "--deploy-mode", "client",
               "--name", f"{s.spark_app_prefix}-{run_id[-8:]}"]
        if s.spark_packages:
            cmd += ["--packages", s.spark_packages]
        if s.spark_jars:
            cmd += ["--jars", s.spark_jars]
        return cmd + [entry, "--run-id", run_id]
    return [sys.executable, "-m", "reconix.cli", "execute", "--run-id", run_id]


class Worker:
    def __init__(self, settings: Optional[Settings] = None):
        self.s = settings or get_settings()
        self.name = f"{socket.gethostname()}:{os.getpid()}"
        self.procs: dict[str, subprocess.Popen] = {}
        self.remote: dict[str, tuple[Any, Any]] = {}  # run_id -> (SSHLauncher, SSHTarget) for ssh runs
        self.detached: set[str] = set()  # ssh-detached runs followed through the DB
        self._stop = False

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _log_tail(run_id: str, n: int = 15) -> str:
        p = Path(os.environ.get("RECONIX_LOG_DIR", "/tmp/reconix-logs")) / f"{run_id}.log"
        try:
            lines = [l for l in p.read_text(errors="replace").splitlines() if l.strip()]
            return " | ".join(lines[-n:])[-1500:]
        except OSError:
            return ""

    def _escalate_cancel(self, run_id: str, p: Optional[subprocess.Popen]) -> None:
        """Cooperative cancel happens in the executor (heartbeat -> cancelAllJobs); escalate after 60s / 180s."""
        holder = p if p is not None else self
        key = f"_cancel_ts_{run_id}"
        ts = getattr(holder, key, None)
        if ts is None:
            setattr(holder, key, time.time())
            return
        age = time.time() - ts
        if age <= 60 or getattr(holder, f"{key}_done", 0) >= (2 if age > 180 else 1):
            return
        sig = "KILL" if age > 180 else "TERM"
        setattr(holder, f"{key}_done", 2 if sig == "KILL" else 1)
        if run_id in self.remote:
            launcher, target = self.remote[run_id]
            log.warning("cancel: sending SIG%s to remote executor of %s on %s", sig, run_id, target.label)
            try:
                launcher.kill(run_id, target, sig)
            except Exception as e:
                log.error("remote kill failed: %s", e)
        if p is not None:
            p.kill() if sig == "KILL" else p.send_signal(signal.SIGTERM)

    def _reap(self) -> None:
        for run_id, p in list(self.procs.items()):
            rc = p.poll()
            if rc is None:
                try:
                    if repo.get_run(run_id)["status"] == "CANCEL_REQUESTED":
                        self._escalate_cancel(run_id, p)
                except Exception:
                    pass
                continue
            self.procs.pop(run_id)
            if run_id in self.remote and self.remote[run_id][0].detach and rc == 0:
                self.detached.add(run_id)  # remote process keeps running; follow it via DB/heartbeat
                log.info("run %s detached on %s", run_id, self.remote[run_id][1].label)
                continue
            self._finish(run_id, rc)
        for run_id in list(self.detached):
            try:
                status = repo.get_run(run_id)["status"]
            except Exception:
                continue
            if status == "CANCEL_REQUESTED":
                self._escalate_cancel(run_id, None)
            elif status not in ("RUNNING", "QUEUED"):
                self.detached.discard(run_id)
                self.remote.pop(run_id, None)
                log.info("detached run %s finished (%s)", run_id, status)

    def _finish(self, run_id: str, rc: Optional[int]) -> None:
        self.remote.pop(run_id, None)
        run = repo.get_run(run_id)
        if run["status"] in ("RUNNING", "CANCEL_REQUESTED"):  # executor died without recording a final state
            tail = self._log_tail(run_id)
            err = run.get("error") or f"executor exited with code {rc}" + (f": {tail}" if tail else "")
            repo.update_run(run_id, status="CANCELLED" if run["status"] == "CANCEL_REQUESTED" else "FAILED",
                            error=err, ended_at=utcnow())
        log.info("run %s finished (exit %s)", run_id, rc)

    def _launch(self, run_id: str) -> None:
        from .remote import SSHError, SSHLauncher, effective_execution

        logdir = Path(os.environ.get("RECONIX_LOG_DIR", "/tmp/reconix-logs"))
        logdir.mkdir(parents=True, exist_ok=True)
        out = open(logdir / f"{run_id}.log", "ab")
        run = repo.get_run(run_id)
        ex = effective_execution(run, self.s)
        if ex.get("launch_mode") == "ssh":
            from . import licensing

            if not licensing.current().has("ssh_launch"):
                msg = f"SSH launch is not included in the {licensing.current().name} edition; set the launch mode to python or spark-submit, or upgrade"
                out.write(f"reconix: {msg}\n".encode())
                out.close()
                repo.update_run(run_id, status="FAILED", ended_at=utcnow(), error=msg)
                log.error("run %s: %s", run_id, msg)
                return
            try:
                launcher = SSHLauncher(self.s, ex)
                target = launcher.pick_host()
            except (SSHError, OSError, subprocess.SubprocessError) as e:
                out.write(f"reconix: ssh launch failed: {e}\n".encode())
                out.close()
                repo.update_run(run_id, status="FAILED", ended_at=utcnow(), error=f"SSH launch failed (resumable): {e}"[:4000])
                log.error("run %s: %s", run_id, e)
                return
            repo.update_run(run_id, worker=f"{self.name} -> ssh:{target.label}")
            proc, _ = launcher.launch(run_id, out, target)
            self.remote[run_id] = (launcher, target)
            self.procs[run_id] = proc
            return
        local = self.s.model_copy(update={"spark_launch_mode": ex["launch_mode"]})
        cmd = launch_command(run_id, local)
        log.info("launching run %s: %s", run_id, " ".join(cmd))
        self.procs[run_id] = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=os.environ.copy())

    # ---------------------------------------------------------------- main loop
    def loop(self) -> None:
        init_db()
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "_stop", True))
        log.info("worker %s started (concurrency=%s, mode=%s, master=%s)", self.name, self.s.worker_concurrency,
                 self.s.spark_launch_mode, self.s.spark_master_url)
        from .events.publisher import EventPublisher
        from .scheduler import Scheduler

        scheduler = Scheduler(self.s, EventPublisher(self.s))
        last_stale_check = 0.0
        while not self._stop or self.procs:
            self._reap()
            if not self._stop:
                scheduler.maybe_tick()  # fires due schedules (claimed atomically across workers)
            if time.time() - last_stale_check > 60:
                for rid in repo.fail_stale_runs(self.s.stale_run_seconds):
                    log.warning("marked orphaned run %s as FAILED", rid)
                    self.detached.discard(rid)
                last_stale_check = time.time()
            if not self._stop and len(self.procs) + len(self.detached) < self.s.worker_concurrency:
                run_id = repo.claim_next_run(self.name)
                if run_id:
                    self._launch(run_id)
                    continue
            time.sleep(self.s.worker_poll_seconds)
        log.info("worker stopped")
