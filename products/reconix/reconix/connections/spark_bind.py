"""Bind saved connections into Spark at run time.

* JDBC  -> url / driver / user / password (+ extra properties) merged into dataset/sink options
* S3 / StorageGRID / MinIO -> per-bucket fs.s3a.bucket.<b>.* settings (several endpoints can coexist in one run)
* Azure -> fs.azure.account.* (key, SAS or service principal); abfss:// or wasbs:// URIs
* GCS   -> fs.gs.* service-account settings; gs:// URIs
* HDFS / local -> hdfs:// and file:// URIs
* Kafka / MongoDB / REST -> connector options
Hadoop settings travel with every Spark job, so executors get them automatically. Nothing is written to logs.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from .catalog import JDBC_TYPES, OBJECT_TYPES
from .store import resolve

JDBC_DRIVERS = {
    "postgres": "org.postgresql.Driver", "mysql": "com.mysql.cj.jdbc.Driver",
    "sqlserver": "com.microsoft.sqlserver.jdbc.SQLServerDriver", "oracle": "oracle.jdbc.OracleDriver",
    "db2": "com.ibm.db2.jcc.DB2Driver", "sqlite": "org.sqlite.JDBC",
}
OBJECT_CONNECTORS = {"s3": ("s3", "storagegrid", "minio"), "storagegrid": ("storagegrid", "s3", "minio"),
                     "minio": ("minio", "s3", "storagegrid"), "azure": ("azure",), "gcs": ("gcs",),
                     "hdfs": ("hdfs",), "file": ("local",),
                     "bank_statement": ("s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "local")}


def _props(text: Optional[str]) -> dict[str, str]:
    out = {}
    for line in (text or "").replace(";", "\n").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def jdbc_options(conn: dict[str, Any], database: Optional[str] = None) -> dict[str, Any]:
    t, v = conn["type"], conn["values"]
    db = database or v.get("database") or ""
    if t == "postgres":
        url = f"jdbc:postgresql://{v['host']}:{v.get('port') or 5432}/{db}?sslmode={v.get('sslmode') or 'prefer'}"
    elif t == "mysql":
        url = f"jdbc:mysql://{v['host']}:{v.get('port') or 3306}/{db}"
    elif t == "sqlserver":
        url = (f"jdbc:sqlserver://{v['host']}:{v.get('port') or 1433};databaseName={db};"
               f"encrypt={'true' if v.get('encrypt', True) else 'false'};"
               f"trustServerCertificate={'true' if v.get('trust_server_certificate', True) else 'false'}")
    elif t == "oracle":
        url = f"jdbc:oracle:thin:@//{v['host']}:{v.get('port') or 1521}/{v['service_name']}"
    elif t == "db2":
        url = f"jdbc:db2://{v['host']}:{v.get('port') or 50000}/{db}"
    elif t == "sqlite":
        url = f"jdbc:sqlite:{v['path']}"
    else:
        url = v["url"]
    opts = {"url": url, "driver": v.get("driver") or JDBC_DRIVERS.get(t)}
    if v.get("user"):
        opts["user"] = v["user"]
    if v.get("password"):
        opts["password"] = v["password"]
    opts.update(_props(v.get("properties")))
    return opts


def hadoop_conf(conn: dict[str, Any], bucket: str) -> dict[str, str]:
    t, v = conn["type"], conn["values"]
    c: dict[str, str] = {}
    if t in ("s3", "storagegrid", "minio"):
        p = f"fs.s3a.bucket.{bucket}."
        c["fs.s3a.impl"] = "org.apache.hadoop.fs.s3a.S3AFileSystem"
        if v.get("endpoint"):
            c[p + "endpoint"] = v["endpoint"]
            c[p + "connection.ssl.enabled"] = "false" if v["endpoint"].startswith("http://") else "true"
        if v.get("region"):
            c[p + "endpoint.region"] = v["region"]
        c[p + "path.style.access"] = "true" if v.get("path_style", bool(v.get("endpoint"))) else "false"
        if v.get("auth", "keys") == "keys" and v.get("access_key"):
            c[p + "access.key"] = v["access_key"]
            c[p + "secret.key"] = v.get("secret_key") or ""
            if v.get("session_token"):
                c[p + "session.token"] = v["session_token"]
                c[p + "aws.credentials.provider"] = "org.apache.hadoop.fs.s3a.TemporaryAWSCredentialsProvider"
            else:
                c[p + "aws.credentials.provider"] = "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider"
    elif t == "azure":
        acct = v["account_name"]
        key, sas = v.get("account_key"), v.get("sas_token")
        if v.get("auth") == "connection_string":
            parts = dict(x.split("=", 1) for x in v["connection_string"].split(";") if "=" in x)
            key = parts.get("AccountKey")
        if v.get("protocol", "abfss") == "wasbs":
            host = f"{acct}.blob.core.windows.net"
            if key:
                c[f"fs.azure.account.key.{host}"] = key
            elif sas:
                c[f"fs.azure.sas.{bucket}.{host}"] = sas.lstrip("?")
        else:
            host = f"{acct}.dfs.core.windows.net"
            auth = v.get("auth", "account_key")
            if auth in ("account_key", "connection_string") and key:
                c[f"fs.azure.account.auth.type.{host}"] = "SharedKey"
                c[f"fs.azure.account.key.{host}"] = key
            elif auth == "sas":
                c[f"fs.azure.account.auth.type.{host}"] = "SAS"
                c[f"fs.azure.sas.token.provider.type.{host}"] = "org.apache.hadoop.fs.azurebfs.sas.FixedSASTokenProvider"
                c[f"fs.azure.sas.fixed.token.{host}"] = (sas or "").lstrip("?")
            elif auth == "service_principal":
                c[f"fs.azure.account.auth.type.{host}"] = "OAuth"
                c[f"fs.azure.account.oauth.provider.type.{host}"] = "org.apache.hadoop.fs.azurebfs.oauth2.ClientCredsTokenProvider"
                c[f"fs.azure.account.oauth2.client.id.{host}"] = v["client_id"]
                c[f"fs.azure.account.oauth2.client.secret.{host}"] = v["client_secret"]
                c[f"fs.azure.account.oauth2.client.endpoint.{host}"] = f"https://login.microsoftonline.com/{v['tenant_id']}/oauth2/token"
    elif t == "gcs":
        c["fs.gs.impl"] = "com.google.cloud.hadoop.fs.gcs.GoogleHadoopFileSystem"
        c["fs.AbstractFileSystem.gs.impl"] = "com.google.cloud.hadoop.fs.gcs.GoogleHadoopFS"
        if v.get("project"):
            c["fs.gs.project.id"] = v["project"]
        if v.get("endpoint"):
            c["fs.gs.storage.root.url"] = v["endpoint"]
        if v.get("service_account_json"):
            info = json.loads(v["service_account_json"])
            c.update({"google.cloud.auth.service.account.enable": "true",
                      "fs.gs.auth.service.account.email": info["client_email"],
                      "fs.gs.auth.service.account.private.key.id": info["private_key_id"],
                      "fs.gs.auth.service.account.private.key": info["private_key"]})
    return c


def object_uri(conn: dict[str, Any], bucket: str, path: str) -> str:
    t, v = conn["type"], conn["values"]
    path = (path or "").lstrip("/")
    if t in ("s3", "storagegrid", "minio"):
        return f"s3a://{bucket}/{path}"
    if t == "azure":
        acct = v["account_name"]
        if v.get("protocol", "abfss") == "wasbs":
            return f"wasbs://{bucket}@{acct}.blob.core.windows.net/{path}"
        return f"abfss://{bucket}@{acct}.dfs.core.windows.net/{path}"
    if t == "gcs":
        return f"gs://{bucket}/{path}"
    if t == "hdfs":
        return f"{v['namenode'].rstrip('/')}/{path}"
    if t == "local":
        return "file://" + (v["base_path"].rstrip("/") + "/" + path)
    raise ValueError(f"{t} is not an object store")


def kafka_options(conn: dict[str, Any]) -> dict[str, str]:
    v = conn["values"]
    o = {"kafka.bootstrap.servers": v["bootstrap_servers"], "kafka.security.protocol": v.get("security_protocol") or "PLAINTEXT"}
    if "SASL" in o["kafka.security.protocol"]:
        mech = v.get("sasl_mechanism") or "PLAIN"
        module = ("org.apache.kafka.common.security.plain.PlainLoginModule" if mech == "PLAIN"
                  else "org.apache.kafka.common.security.scram.ScramLoginModule")
        o["kafka.sasl.mechanism"] = mech
        o["kafka.sasl.jaas.config"] = f'{module} required username="{v.get("username", "")}" password="{v.get("password", "")}";'
    if v.get("ssl_cafile"):
        o["kafka.ssl.truststore.type"] = "PEM"
        o["kafka.ssl.truststore.location"] = v["ssl_cafile"]
    return o


def _apply_hadoop(spark, conf: dict[str, str]) -> None:
    if spark is None or not conf:
        return
    hc = spark.sparkContext._jsc.hadoopConfiguration()
    for k, v in conf.items():
        hc.set(k, v)


def _check(connector: str, conn_type: str, what: str) -> None:
    allowed = OBJECT_CONNECTORS.get(connector)
    if connector == "jdbc" and conn_type not in JDBC_TYPES:
        raise ValueError(f"{what}: connection type '{conn_type}' cannot be used with connector jdbc")
    if allowed and conn_type not in allowed:
        raise ValueError(f"{what}: connection type '{conn_type}' cannot be used with connector {connector}")


def bind_dataset(spark, ds):
    """Return a DatasetConfig whose connector/options/path are ready for the Spark readers."""
    if not ds.connection:
        return ds
    conn = resolve(ds.connection)
    t = conn["type"]
    c = ds.connector.value
    _check(c, t, f"dataset '{ds.name}'")
    upd: dict[str, Any] = {}
    if t in JDBC_TYPES:
        upd["options"] = {**jdbc_options(conn, ds.database), **ds.options}
        upd["connector"] = "jdbc"
    elif t in OBJECT_TYPES:
        bucket = ds.bucket or conn["values"].get("bucket") or conn["values"].get("container") or ""
        if t not in ("hdfs", "local") and not bucket:
            raise ValueError(f"dataset '{ds.name}': bucket/container is required")
        _apply_hadoop(spark, hadoop_conf(conn, bucket))
        paths = ds.path if isinstance(ds.path, list) else [ds.path]
        uris = [object_uri(conn, bucket, p) for p in paths]
        upd.update(connector="bank_statement" if c == "bank_statement" else "file", path=uris if len(uris) > 1 else uris[0])
    elif t == "kafka":
        opts = {**kafka_options(conn), **ds.options}
        if ds.topic:
            opts.setdefault("subscribe", ds.topic)
        upd.update(connector="kafka", options=opts)
    elif t == "mongodb":
        v = conn["values"]
        upd.update(connector="spark_format", format="mongodb",
                   options={"connection.uri": v["uri"], "database": ds.database or v.get("database"),
                            "collection": ds.table, **ds.options})
    elif t == "http":
        v = conn["values"]
        headers = dict(ds.options.get("headers") or {})
        if v.get("auth") == "bearer":
            headers.setdefault("Authorization", f"Bearer {v.get('token')}")
        elif v.get("auth") == "header":
            headers.setdefault(v.get("header_name") or "X-API-Key", v.get("header_value") or "")
        url = v["base_url"].rstrip("/") + "/" + (ds.path if isinstance(ds.path, str) else "").lstrip("/")
        upd.update(connector="http", options={**ds.options, "url": ds.options.get("url") or url, "headers": headers})
    return ds.model_copy(update=upd)


def bind_sink(spark, sink):
    if not sink.connection:
        return sink
    conn = resolve(sink.connection)
    t = conn["type"]
    c = sink.connector.value
    _check(c, t, "sink")
    upd: dict[str, Any] = {}
    if t in JDBC_TYPES:
        upd.update(connector="jdbc", options={**jdbc_options(conn, sink.database), **sink.options})
    elif t in OBJECT_TYPES:
        bucket = sink.bucket or conn["values"].get("bucket") or conn["values"].get("container") or ""
        _apply_hadoop(spark, hadoop_conf(conn, bucket))
        upd.update(connector="file", path=object_uri(conn, bucket, sink.path or ""))
    elif t == "kafka":
        upd.update(connector="kafka", options={**kafka_options(conn), **sink.options})
    elif t == "mongodb":
        v = conn["values"]
        upd.update(connector="spark_format", format="mongodb",
                   options={"connection.uri": v["uri"], "database": sink.database or v.get("database"),
                            "collection": sink.table, **sink.options})
    return sink.model_copy(update=upd)
