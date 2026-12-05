"""SparkSession factory - every run is a Spark application on the standalone cluster."""
from __future__ import annotations

import logging
import os
import socket
from typing import Any, Optional

from .settings import Settings, get_settings

log = logging.getLogger(__name__)

# Defaults tuned for large reconciliation joins.
PERFORMANCE_DEFAULTS: dict[str, Any] = {
    "spark.sql.adaptive.enabled": "true",
    "spark.sql.adaptive.coalescePartitions.enabled": "true",
    "spark.sql.adaptive.skewJoin.enabled": "true",
    "spark.sql.adaptive.localShuffleReader.enabled": "true",
    "spark.serializer": "org.apache.spark.serializer.KryoSerializer",
    "spark.kryoserializer.buffer.max": "512m",
    "spark.sql.autoBroadcastJoinThreshold": str(64 * 1024 * 1024),
    "spark.sql.files.maxPartitionBytes": str(128 * 1024 * 1024),
    "spark.sql.parquet.compression.codec": "snappy",
    "spark.sql.sources.partitionOverwriteMode": "dynamic",
    "spark.sql.session.timeZone": "UTC",
    "spark.network.timeout": "600s",
    "spark.sql.broadcastTimeout": "900",
    "spark.speculation": "false",
    "spark.cleaner.referenceTracking.cleanCheckpoints": "true",
    "spark.sql.legacy.timeParserPolicy": "CORRECTED",
}


def build_spark(app_name: str, extra_conf: Optional[dict[str, Any]] = None, settings: Optional[Settings] = None):
    from pyspark.sql import SparkSession

    s = settings or get_settings()
    builder = SparkSession.builder.appName(app_name)
    if s.spark_launch_mode != "spark-submit":  # spark-submit passes --master itself
        builder = builder.master(s.spark_master_url)

    conf: dict[str, Any] = dict(PERFORMANCE_DEFAULTS)
    conf["spark.sql.shuffle.partitions"] = str(s.spark_shuffle_partitions)
    if s.spark_packages:
        conf["spark.jars.packages"] = s.spark_packages
    if s.spark_jars:
        conf["spark.jars"] = s.spark_jars
    driver_host = s.spark_driver_host or os.environ.get("POD_IP") or ""
    if driver_host:
        conf["spark.driver.host"] = driver_host
        conf["spark.driver.bindAddress"] = "0.0.0.0"
    elif not s.spark_master_url.startswith("local"):
        conf["spark.driver.host"] = socket.gethostbyname(socket.gethostname())
    if s.spark_driver_port:
        conf["spark.driver.port"] = str(s.spark_driver_port)
    if s.spark_block_manager_port:
        conf["spark.blockManager.port"] = str(s.spark_block_manager_port)
    if s.spark_executor_memory:
        conf["spark.executor.memory"] = s.spark_executor_memory
    if s.spark_executor_cores:
        conf["spark.executor.cores"] = s.spark_executor_cores
    if s.spark_cores_max:
        conf["spark.cores.max"] = s.spark_cores_max
    conf.update(s.spark_conf)
    conf.update(extra_conf or {})
    for k, v in conf.items():
        builder = builder.config(k, str(v))
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel(os.environ.get("RECONIX_SPARK_LOG_LEVEL", "WARN"))
    log.info("Spark session %s on %s (spark %s)", app_name, spark.sparkContext.master, spark.version)
    return spark


def storage_level(name: Optional[str]):
    from pyspark import StorageLevel

    if not name or str(name).lower() in ("none", "false", "off"):
        return None
    level = getattr(StorageLevel, str(name).upper(), None)
    if level is None:
        raise ValueError(f"unknown storage level '{name}'")
    return level
