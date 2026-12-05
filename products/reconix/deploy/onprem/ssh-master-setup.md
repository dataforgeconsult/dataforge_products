# Preparing the Spark master (or edge) node for SSH launch mode

With `RECONIX_SPARK_LAUNCH_MODE=ssh`, the Reconix worker SSHes into this node for every run, manual or
scheduled, and starts the run's Spark driver here with `reconix execute --run-id <id>`.
Executors therefore connect back to a host *inside* the cluster network.

## 1. Service account on the master
```bash
sudo useradd -r -m -d /var/lib/sparkops -s /bin/bash sparkops
sudo usermod -p '*' sparkops            # key-only login (a locked "!" password is refused by sshd)
sudo install -d -m 700 -o sparkops -g sparkops /var/lib/sparkops/.ssh
```

## 2. Install Reconix on the master (same version as the workers)
```bash
sudo SPARK_VERSION=3.5.3 ./deploy/onprem/install.sh reconix-1.0.0.tar.gz   # do NOT enable the api/worker services here
sudo chown -R sparkops:sparkops /var/log/reconix
```
`/opt/reconix/venv/bin/reconix` must exist, with `pyspark` equal to the cluster version.

## 3. Remote env file: secrets stay on the master
`/etc/reconix/reconix.env` (owner root, group sparkops, mode 0640) holds the same values as the worker:
`RECONIX_DATABASE_URL`, `RECONIX_SPARK_MASTER_URL`, `RECONIX_CHECKPOINT_DIR`, Kafka/SMTP/AI settings,
`RECONIX_SPARK_JARS`, and source credentials (`CORE_DB_PASSWORD=...`). Set
`RECONIX_SPARK_DRIVER_HOST=<this node's cluster IP>`. Nothing secret is sent over the SSH command line.

The master must reach: PostgreSQL (metadata), the Spark master port, the sources/sinks, Kafka, SMTP and
`mfm.ai-gateway.com:443`. The executor writes run state, heartbeats and events directly to the DB.

## 4. Authorise the worker's key (restricted)
On the worker: `ssh-keygen -t ed25519 -N '' -f /etc/reconix/ssh/id_ed25519` (owner reconix, 0600).
On the master, add to `/var/lib/sparkops/.ssh/authorized_keys` (0600):
```
restrict,from="10.0.0.11,10.0.0.12" ssh-ed25519 AAAA... reconix-worker
```
`restrict` disables port forwarding, agent forwarding, X11 and PTY. `from=` limits the key to the worker IPs.

## 5. Pin the host key on the worker
```bash
ssh-keyscan -p 22 spark-master-1 spark-master-2 > /etc/reconix/ssh/known_hosts
ssh-keygen -lf /etc/reconix/ssh/known_hosts    # compare fingerprints with the master's /etc/ssh/ssh_host_*_key.pub
```

## 6. Verify from the worker
```bash
reconix ssh-check            # or GET /api/v1/tools/ssh-check
```
Each host should report `"ok": true`, and the remote reconix/pyspark versions should match the worker's.

## Options
* **HA masters**: list several hosts, `RECONIX_SSH_HOSTS=m1,m2`. The first reachable host is used.
* **Bastion**: `RECONIX_SSH_JUMP_HOST=ops@bastion`.
* **Run via spark-submit on the master**: `RECONIX_SSH_REMOTE_MODE=spark-submit` (uses `$RECONIX_SSH_REMOTE_SPARK_HOME/bin/spark-submit`).
* **Site wrapper script**: `RECONIX_SSH_REMOTE_COMMAND="/usr/local/bin/run-recon.sh {run_id}"`.
* **Survive network blips**: `RECONIX_SSH_DETACH=true`. The remote process runs under nohup/setsid and logs to `RECONIX_SSH_REMOTE_LOG_DIR/<run_id>.log`.
* **Per recon**: add an `execution:` block to the recon config (see CONFIGURATION.md §12).
