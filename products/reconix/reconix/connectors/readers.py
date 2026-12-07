"""Source readers. One function per connector type; all return a Spark DataFrame.

"Any kind of source" is covered by:
  * jdbc          - Oracle, PostgreSQL, MySQL, SQL Server, DB2, Teradata, Sybase, Hive JDBC, Snowflake JDBC ...
  * file          - csv, parquet, json, orc, avro, delta, text, xml/excel (with packages) on local/NFS/HDFS/S3/ADLS/GCS
  * table         - Hive metastore / Unity / Glue catalog tables or SQL over them
  * tempview/sql  - SQL over temp views registered earlier in the same run
  * kafka         - bounded batch read of a topic
  * spark_format  - any Spark datasource: mongodb, cassandra, elasticsearch, snowflake, bigquery, redshift ...
  * http          - small REST/JSON endpoints (fetched on driver)
  * custom        - python plugin returning a DataFrame
  * bank_statement- PDF / Word / CSV / Excel / MT940 / CAMT.053 / OFX statements, parsed into transaction rows
"""
from __future__ import annotations

import importlib
import json
import logging
from typing import Any, Callable

from ..config.models import ConnectorType, DatasetConfig

log = logging.getLogger(__name__)


def load_plugin(ref: str) -> Callable[..., Any]:
    mod, _, fn = ref.partition(":")
    if not fn:
        raise ValueError(f"plugin reference must be 'module:function', got '{ref}'")
    return getattr(importlib.import_module(mod), fn)


def _str_opts(opts: dict[str, Any]) -> dict[str, str]:
    return {k: (json.dumps(v) if isinstance(v, (dict, list)) else str(v)) for k, v in opts.items() if v is not None}


def _bound(v: Any, floor: bool) -> str:
    """Spark needs integral bounds for numeric partition columns; dates/timestamps as ISO strings."""
    import math
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (Decimal, float)):
        return str(math.floor(v) if floor else math.ceil(v))
    s = str(v)
    try:
        f = float(s)
        return str(math.floor(f) if floor else math.ceil(f)) if "." in s else s
    except ValueError:
        return s


def read_jdbc(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    opts = dict(ds.options)
    opts.setdefault("fetchsize", 10000)
    source = ds.query or ds.table or opts.pop("dbtable")
    is_query = bool(ds.query)
    p = ds.partitioning
    if p and p.predicates:
        url = opts.pop("url")
        table = f"({source}) reconix_src" if is_query else source
        props = _str_opts(opts)
        return spark.read.jdbc(url=url, table=table, predicates=p.predicates, properties=props)

    if p and p.column:
        table = f"({source}) reconix_src" if is_query else source
        lower, upper = p.lower_bound, p.upper_bound
        if (lower is None or upper is None) and p.auto_bounds:
            bounds = (
                spark.read.format("jdbc").options(**_str_opts(opts))
                .option("query", f"SELECT MIN({p.column}) AS lo, MAX({p.column}) AS hi FROM {table}")
                .load().collect()[0]
            )
            lower, upper = bounds["lo"], bounds["hi"]
            log.info("dataset %s auto bounds %s..%s", ds.name, lower, upper)
        if lower is None:  # empty source
            return spark.read.format("jdbc").options(**_str_opts(opts)).option("dbtable", table).load()
        lower, upper = _bound(lower, floor=True), _bound(upper, floor=False)
        return (
            spark.read.format("jdbc").options(**_str_opts(opts))
            .option("dbtable", table).option("partitionColumn", p.column)
            .option("lowerBound", str(lower)).option("upperBound", str(upper))
            .option("numPartitions", str(p.num_partitions)).load()
        )
    reader = spark.read.format("jdbc").options(**_str_opts(opts))
    return reader.option("query", source).load() if is_query else reader.option("dbtable", source).load()


def read_file(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    fmt = ds.format.lower()
    opts = dict(ds.options)
    if fmt == "csv":
        opts.setdefault("header", "true")
        opts.setdefault("inferSchema", "false" if ds.schema_ddl else "true")
    reader = spark.read.format(fmt).options(**_str_opts(opts))
    if ds.schema_ddl:
        reader = reader.schema(ds.schema_ddl)
    paths = ds.path if isinstance(ds.path, list) else [ds.path]
    return reader.load(paths if len(paths) > 1 else paths[0])


def read_table(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    return spark.sql(ds.query) if ds.query else spark.table(ds.table)


def read_sql(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    return spark.sql(ds.query)


def read_kafka(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    from pyspark.sql import functions as F

    opts = dict(ds.options)
    opts.setdefault("startingOffsets", "earliest")
    opts.setdefault("endingOffsets", "latest")
    value_format = opts.pop("value_format", "json")
    df = spark.read.format("kafka").options(**_str_opts(opts)).load()
    if value_format == "json" and ds.schema_ddl:
        df = df.select(F.from_json(F.col("value").cast("string"), ds.schema_ddl).alias("v"),
                       "topic", "partition", "offset", "timestamp").select("v.*", "topic", "partition", "offset", "timestamp")
    else:
        df = df.withColumn("value", F.col("value").cast("string")).withColumn("key", F.col("key").cast("string"))
    return df


def read_spark_format(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    reader = spark.read.format(ds.format).options(**_str_opts(ds.options))
    if ds.schema_ddl:
        reader = reader.schema(ds.schema_ddl)
    if ds.path:
        return reader.load(ds.path)
    if ds.table:
        return reader.option("dbtable", ds.table).load()
    return reader.load()


def read_http(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    """Small reference data from REST APIs. Options: url, method, headers, params, body, records_path."""
    import httpx

    o = ds.options
    resp = httpx.request(o.get("method", "GET"), o["url"], headers=o.get("headers"), params=o.get("params"),
                         json=o.get("body"), timeout=float(o.get("timeout", 60)))
    resp.raise_for_status()
    data = resp.json()
    for part in [p for p in str(o.get("records_path", "")).split(".") if p]:
        data = data[part]
    if isinstance(data, dict):
        data = [data]
    rdd = spark.sparkContext.parallelize([json.dumps(r) for r in data])
    reader = spark.read
    if ds.schema_ddl:
        reader = reader.schema(ds.schema_ddl)
    return reader.json(rdd)


def read_bank_statement(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    """Statements are small: the files are fetched through Spark (any filesystem it can reach: local/NFS, S3,
    StorageGRID, ADLS, GCS, HDFS), parsed on the driver and returned as one row per transaction."""
    from decimal import Decimal

    from .. import statements
    from ..config.models import StatementOptions

    opts = ds.statement or StatementOptions()
    paths = ds.path if isinstance(ds.path, list) else [ds.path]
    files = []
    for p in paths:
        reader = spark.read.format("binaryFile").option("recursiveFileLookup", "true")
        for r in reader.load(p).select("path", "content").collect():
            name = r["path"].rsplit("/", 1)[-1]
            if name.startswith((".", "_")):
                continue
            files.append((name, bytes(r["content"])))
    if not files:
        raise ValueError(f"dataset '{ds.name}': no statement files found at {paths}")
    rows, summary = statements.read_statements(files, opts)
    log.info("dataset %s: statements %s", ds.name, summary)
    cols = statements.COLUMNS
    data = [tuple((Decimal(str(r[c])) if isinstance(r[c], Decimal) else r[c]) for c in cols) for r in rows]
    return spark.createDataFrame(data, statements.SPARK_SCHEMA)


def read_custom(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    return load_plugin(ds.plugin)(spark=spark, config=ds, context=ctx)


READERS: dict[ConnectorType, Callable] = {
    ConnectorType.jdbc: read_jdbc,
    ConnectorType.file: read_file,
    ConnectorType.table: read_table,
    ConnectorType.tempview: read_sql,
    ConnectorType.sql: read_sql,
    ConnectorType.kafka: read_kafka,
    ConnectorType.spark_format: read_spark_format,
    ConnectorType.http: read_http,
    ConnectorType.custom: read_custom,
    ConnectorType.bank_statement: read_bank_statement,
}


def read_dataset(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    return READERS[ds.connector](spark, ds, ctx)
