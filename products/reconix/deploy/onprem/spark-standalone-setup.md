# Spark standalone cluster (on-prem) - quick setup used by Reconix

Run on every Spark node (masters + workers). Versions must match the `pyspark` installed with Reconix.

```bash
SPARK_VERSION=3.5.3
sudo dnf install -y java-17-openjdk-headless python3.11       # SAME python minor as Reconix (executors run PySpark)
curl -fsSL https://archive.apache.org/dist/spark/spark-$SPARK_VERSION/spark-$SPARK_VERSION-bin-hadoop3.tgz | sudo tar -xz -C /opt
sudo ln -sfn /opt/spark-$SPARK_VERSION-bin-hadoop3 /opt/spark
```

`/opt/spark/conf/spark-env.sh`:
```bash
export JAVA_HOME=/usr/lib/jvm/jre-17
export PYSPARK_PYTHON=/usr/bin/python3.11
export SPARK_WORKER_CORES=16            # per node
export SPARK_WORKER_MEMORY=110g         # leave ~10% for OS
export SPARK_LOCAL_DIRS=/data1/spark,/data2/spark   # fast local disks for shuffle / DISK persistence
export SPARK_WORKER_OPTS="-Dspark.worker.cleanup.enabled=true -Dspark.worker.cleanup.appDataTtl=86400"
# HA masters with ZooKeeper (optional)
# export SPARK_DAEMON_JAVA_OPTS="-Dspark.deploy.recoveryMode=ZOOKEEPER -Dspark.deploy.zookeeper.url=zk1:2181,zk2:2181,zk3:2181"
```

Start: `sbin/start-master.sh` on the master(s), `sbin/start-worker.sh spark://master1:7077,master2:7077` on workers.

Requirements specific to Reconix:
* **Shared checkpoint storage**: mount the same NFS export at `/data/reconix` on every Spark worker AND the
  Reconix worker node(s), or use HDFS/S3 (`RECONIX_CHECKPOINT_DIR=hdfs://nn:8020/reconix/checkpoints`).
* **Driver reachability**: executors connect back to the Reconix worker host. Open
  `RECONIX_SPARK_DRIVER_PORT`/`BLOCK_MANAGER_PORT` (or the ephemeral range) from Spark workers to the
  Reconix worker node, and set `RECONIX_SPARK_DRIVER_HOST` to its IP.
* JDBC drivers are shipped from the driver (`RECONIX_SPARK_JARS`) - no need to install them on workers.
* Firewall (master): 7077 (from Reconix + workers), 8080 UI. Workers: 7078-7079 range, 8081 UI.
