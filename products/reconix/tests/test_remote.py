"""SSH launch mode: command construction, host parsing/failover, per-recon override, worker launch (fake ssh)."""
import os
import stat
import time

import pytest

from reconix.remote import SSHLauncher, parse_hosts
from reconix.settings import Settings


def _s(**kw):
    base = dict(ssh_hosts="m1,ops@m2:2222", ssh_user="spark", ssh_key_file="/keys/id", ssh_known_hosts_file="/keys/kh",
                ssh_remote_env_file="/etc/reconix/reconix.env", spark_master_url="spark://m1:7077,m2:7077")
    base.update(kw)
    return Settings(**base)


def test_parse_hosts():
    t = parse_hosts("m1, ops@m2:2222 ,m3:22", "spark", 22)
    assert [(x.user, x.host, x.port) for x in t] == [("spark", "m1", 22), ("ops", "m2", 2222), ("spark", "m3", 22)]


def test_base_command_is_hardened():
    l = SSHLauncher(_s(ssh_jump_host="ops@bastion"))
    cmd = l.base(l.targets[1])
    assert cmd[0] == "ssh" and "BatchMode=yes" in cmd and "StrictHostKeyChecking=yes" in cmd
    assert cmd[cmd.index("-i") + 1] == "/keys/id" and "UserKnownHostsFile=/keys/kh" in cmd
    assert cmd[cmd.index("-J") + 1] == "ops@bastion" and cmd[cmd.index("-p") + 1] == "2222"
    assert cmd[-1] == "ops@m2"


def test_remote_command_sources_env_and_has_no_secrets(monkeypatch):
    monkeypatch.setenv("CORE_DB_PASSWORD", "super-secret")
    l = SSHLauncher(_s(ai_gateway_api_key="ai-secret", database_url="postgresql://u:dbpass@h/db"))
    c = l.executor_command("r-1")
    assert c.startswith("sh -c ") and "/etc/reconix/reconix.env" in c and "execute --run-id r-1" in c
    for secret in ("super-secret", "ai-secret", "dbpass"):
        assert secret not in c


def test_spark_submit_and_detached_modes():
    l = SSHLauncher(_s(ssh_remote_mode="spark-submit", spark_jars="/opt/j/ojdbc11.jar", ssh_detach=True))
    c = l.executor_command("run-xyz")
    assert "/opt/spark/bin/spark-submit" in c and "--deploy-mode client" in c and "ojdbc11.jar" in c
    assert "nohup setsid" in c and "/var/log/reconix/run-xyz.log" in c


def test_custom_template_and_recon_override():
    l = SSHLauncher(_s(ssh_remote_command="/usr/local/bin/run-recon.sh {run_id}"), {"ssh_hosts": ["edge9"], "ssh_user": "svc"})
    assert [t.label for t in l.targets] == ["svc@edge9:22"]
    assert "/usr/local/bin/run-recon.sh r1" in l.executor_command("r1")


def test_requires_hosts():
    with pytest.raises(Exception, match="RECONIX_SSH_HOSTS"):
        SSHLauncher(_s(ssh_hosts=""))


@pytest.fixture
def fake_ssh(tmp_path):
    """An 'ssh' that fails for host 'down' and otherwise runs the remote command locally."""
    p = tmp_path / "ssh"
    p.write_text('#!/bin/sh\nfor a; do last="$a"; prev2="$prev"; prev="$a"; done\n'
                 'case "$prev2" in *down*) echo "ssh: connect to host down: Connection refused" >&2; exit 255;; esac\n'
                 'exec sh -c "$last"\n')
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def test_worker_launches_over_ssh_with_failover(workdir, example_config, fake_ssh, tmp_path, monkeypatch):
    from reconix.config.loader import load_config
    from reconix.store import repository as repo
    from reconix.worker import Worker

    cfg = dict(example_config, recon_id="ssh_recon", execution={"launch_mode": "ssh", "ssh_hosts": ["down", "master1"]})
    repo.save_recon(load_config(cfg))
    run = repo.create_run("ssh_recon", {})
    repo.update_run(run["run_id"], status="RUNNING")
    monkeypatch.setenv("RECONIX_LOG_DIR", str(tmp_path))
    marker = tmp_path / "ran.txt"
    s = Settings(ssh_binary=fake_ssh, ssh_remote_env_file="", ssh_remote_workdir="",
                 ssh_remote_command=f"echo launched {{run_id}} > {marker}")
    w = Worker(s)
    w._launch(run["run_id"])
    w.procs[run["run_id"]].wait(10)
    assert marker.read_text().strip() == f"launched {run['run_id']}"
    assert repo.get_run(run["run_id"])["worker"].endswith("-> ssh:master1:22")
    w._reap()  # remote command exited without recording a final state -> FAILED with log tail, resumable
    assert repo.get_run(run["run_id"])["status"] == "FAILED"


def test_worker_marks_failed_when_no_host_reachable(workdir, example_config, fake_ssh, tmp_path, monkeypatch):
    from reconix.config.loader import load_config
    from reconix.store import repository as repo
    from reconix.worker import Worker

    repo.save_recon(load_config(dict(example_config, recon_id="ssh_down", execution={"launch_mode": "ssh", "ssh_hosts": ["down"]})))
    run = repo.create_run("ssh_down", {})
    repo.update_run(run["run_id"], status="RUNNING")
    monkeypatch.setenv("RECONIX_LOG_DIR", str(tmp_path))
    Worker(Settings(ssh_binary=fake_ssh))._launch(run["run_id"])
    r = repo.get_run(run["run_id"])
    assert r["status"] == "FAILED" and "no SSH host reachable" in r["error"]
    assert repo.request_resume(run["run_id"])["status"] == "QUEUED"  # resumable once the host is back
