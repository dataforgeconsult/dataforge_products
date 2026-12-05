"""SSH launch mode: start each run's Spark driver ON the Spark master (or an edge) node over SSH.

Used when the standalone cluster can only be reached by remoting into its master node (firewalled
cluster, driver must run inside the cluster network, ops policy, ...). Flow per run:

    worker ──ssh user@master──► sh -c 'cd <workdir>; . <remote env file>; exec reconix execute --run-id X'
                                       └─ Spark driver on the master node ─► spark://<master>:7077

* The remote executor writes run state / heartbeats / events to the same metadata DB, so status,
  resume, cancel, schedules and the API work exactly as in the other modes.
* Secrets never travel on the SSH command line: the remote side sources its own env file
  (RECONIX_SSH_REMOTE_ENV_FILE, e.g. /etc/reconix/reconix.env, mode 0640).
* Hosts: RECONIX_SSH_HOSTS="master1,master2:2222,ops@master3" - the first reachable host is used
  (failover for HA masters). A recon can override hosts/user/mode in its `execution:` block.
* attached (default): remote stdout/stderr stream into the worker's per-run log; connection loss
  stops the run (it is then FAILED and resumable).
  detached (RECONIX_SSH_DETACH=true): the remote process is started with nohup/setsid and survives
  SSH disconnects; the worker follows it through the DB heartbeat. Remote log: RECONIX_SSH_REMOTE_LOG_DIR.
"""
from __future__ import annotations

import json
import logging
import shlex
import subprocess
from dataclasses import dataclass
from typing import Any, Optional

from .settings import Settings, get_settings

log = logging.getLogger(__name__)


class SSHError(RuntimeError):
    pass


@dataclass
class SSHTarget:
    host: str
    port: int
    user: Optional[str]

    @property
    def label(self) -> str:
        return f"{self.user + '@' if self.user else ''}{self.host}:{self.port}"


def parse_hosts(spec: Any, default_user: Optional[str], default_port: int) -> list[SSHTarget]:
    items = spec if isinstance(spec, list) else [x for x in str(spec or "").split(",")]
    out = []
    for raw in (x.strip() for x in items):
        if not raw:
            continue
        user = default_user
        if "@" in raw:
            user, raw = raw.split("@", 1)
        host, port = raw, default_port
        if raw.count(":") == 1:
            host, p = raw.split(":")
            port = int(p)
        out.append(SSHTarget(host, port, user or None))
    return out


class SSHLauncher:
    def __init__(self, settings: Optional[Settings] = None, overrides: Optional[dict[str, Any]] = None):
        self.s = settings or get_settings()
        o = {k: v for k, v in (overrides or {}).items() if v is not None}
        self.user = o.get("ssh_user", self.s.ssh_user) or None
        self.targets = parse_hosts(o.get("ssh_hosts", self.s.ssh_hosts), self.user, self.s.ssh_port)
        self.env_file = o.get("remote_env_file", self.s.ssh_remote_env_file)
        self.remote_mode = o.get("remote_mode", self.s.ssh_remote_mode)
        self.detach = bool(o.get("detach", self.s.ssh_detach))
        if not self.targets:
            raise SSHError("SSH launch mode needs RECONIX_SSH_HOSTS (or execution.ssh_hosts in the recon)")

    # ---------------------------------------------------------------- commands
    def base(self, t: SSHTarget, connect_timeout: Optional[int] = None) -> list[str]:
        s = self.s
        cmd = [s.ssh_binary, "-o", "BatchMode=yes",
               "-o", f"ConnectTimeout={connect_timeout or s.ssh_connect_timeout}",
               "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6",
               "-o", f"StrictHostKeyChecking={'yes' if s.ssh_strict_host_key_checking else 'accept-new'}",
               "-p", str(t.port)]
        if s.ssh_known_hosts_file:
            cmd += ["-o", f"UserKnownHostsFile={s.ssh_known_hosts_file}"]
        if s.ssh_key_file:
            cmd += ["-i", s.ssh_key_file, "-o", "IdentitiesOnly=yes"]
        if s.ssh_jump_host:
            cmd += ["-J", s.ssh_jump_host]
        cmd += shlex.split(s.ssh_extra_options or "")
        cmd.append(f"{t.user}@{t.host}" if t.user else t.host)
        return cmd

    def _prelude(self) -> str:
        q = shlex.quote
        parts = []
        if self.s.ssh_remote_workdir:
            parts.append(f"cd {q(self.s.ssh_remote_workdir)} 2>/dev/null || true")
        if self.env_file:
            parts.append(f"if [ -f {q(self.env_file)} ]; then set -a; . {q(self.env_file)}; set +a; "
                         f"else echo 'reconix: remote env file {self.env_file} not found' >&2; fi")
        return "; ".join(parts)

    def executor_command(self, run_id: str) -> str:
        """The shell command executed on the remote host (no secrets inside)."""
        s, q = self.s, shlex.quote
        if s.ssh_remote_command:  # full override template
            body = s.ssh_remote_command.format(run_id=q(run_id), master=q(s.spark_master_url),
                                               reconix_bin=s.ssh_remote_reconix_bin, spark_home=s.ssh_remote_spark_home,
                                               entry=s.ssh_remote_entry)
        elif self.remote_mode == "spark-submit":
            extra = ""
            if s.spark_packages:
                extra += f" --packages {q(s.spark_packages)}"
            if s.spark_jars:
                extra += f" --jars {q(s.spark_jars)}"
            body = (f"export RECONIX_SPARK_LAUNCH_MODE=spark-submit; exec {s.ssh_remote_spark_home}/bin/spark-submit "
                    f"--master \"${{RECONIX_SPARK_MASTER_URL:-{s.spark_master_url}}}\" --deploy-mode client "
                    f"--name {q(s.spark_app_prefix + '-' + run_id[-8:])}{extra} {s.ssh_remote_entry} --run-id {q(run_id)}")
        else:
            body = f"export RECONIX_SPARK_LAUNCH_MODE=python; exec {s.ssh_remote_reconix_bin} execute --run-id {q(run_id)}"
        script = "; ".join(x for x in (self._prelude(), body) if x)
        if self.detach:
            logf = f"{s.ssh_remote_log_dir.rstrip('/')}/{run_id}.log"
            script = (f"mkdir -p {q(s.ssh_remote_log_dir)}; nohup setsid sh -c {q(script)} > {q(logf)} 2>&1 < /dev/null & "
                      f"echo \"reconix: detached remote pid $! log {logf}\"")
        return f"sh -c {q(script)}"

    # ---------------------------------------------------------------- operations
    def pick_host(self) -> SSHTarget:
        errors = []
        for t in self.targets:
            r = subprocess.run(self.base(t) + ["true"], capture_output=True, text=True, timeout=self.s.ssh_connect_timeout + 15)
            if r.returncode == 0:
                return t
            errors.append(f"{t.label}: {r.stderr.strip()[-200:] or 'exit ' + str(r.returncode)}")
            log.warning("ssh host %s unreachable: %s", t.label, errors[-1])
        raise SSHError("no SSH host reachable: " + " | ".join(errors))

    def launch(self, run_id: str, stdout, target: Optional[SSHTarget] = None) -> tuple[subprocess.Popen, SSHTarget]:
        t = target or self.pick_host()
        cmd = self.base(t) + [self.executor_command(run_id)]
        log.info("ssh launch run %s on %s", run_id, t.label)
        return subprocess.Popen(cmd, stdout=stdout, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL), t

    def kill(self, run_id: str, target: SSHTarget, sig: str = "TERM") -> bool:
        """Signal the remote executor (and its JVM children) for this run."""
        pat = shlex.quote(f"--run-id {run_id}")
        r = subprocess.run(self.base(target) + [f"pkill -{sig} -f -- {pat}"], capture_output=True, text=True, timeout=60)
        return r.returncode == 0

    def check(self) -> list[dict[str, Any]]:
        """Connectivity + remote installation check for every configured host."""
        out = []
        local = local_versions()
        for t in self.targets:
            item: dict[str, Any] = {"host": t.label}
            try:
                probe = (f"{self._prelude()}; {self.s.ssh_remote_reconix_bin} version" if self._prelude()
                         else f"{self.s.ssh_remote_reconix_bin} version")
                r = subprocess.run(self.base(t) + [f"sh -c {shlex.quote(probe)}"], capture_output=True, text=True,
                                   timeout=self.s.ssh_connect_timeout + 60)
                item["reachable"] = r.returncode != 255
                if r.returncode == 0:
                    remote = json.loads(r.stdout.strip().splitlines()[-1])
                    item["remote"] = remote
                    item["warnings"] = [f"{k} differs: local {local.get(k)} vs remote {remote.get(k)}"
                                        for k in ("reconix", "pyspark") if local.get(k) != remote.get(k)]
                    item["ok"] = not item["warnings"]
                else:
                    item["ok"] = False
                    item["error"] = (r.stderr or r.stdout).strip()[-500:]
            except Exception as e:
                item.update(ok=False, reachable=False, error=str(e))
            out.append(item)
        return out


def local_versions() -> dict[str, Any]:
    import platform

    from . import __version__

    try:
        import pyspark

        ps = pyspark.__version__
    except ImportError:
        ps = None
    return {"reconix": __version__, "pyspark": ps, "python": platform.python_version()}


def effective_execution(run: dict[str, Any], settings: Optional[Settings] = None) -> dict[str, Any]:
    """Launch settings for a run: platform settings overridden by the recon's `execution` block."""
    from .store import repository as repo

    s = settings or get_settings()
    ex: dict[str, Any] = {}
    try:
        cfg, _ = repo.get_config(run["recon_id"], run["version"])
        if cfg.execution is not None:
            ex = cfg.execution.model_dump(exclude_none=True)
    except Exception as e:  # config problems surface in the executor itself
        log.warning("could not read execution block for %s: %s", run.get("run_id"), e)
    ex.setdefault("launch_mode", s.spark_launch_mode)
    return ex
