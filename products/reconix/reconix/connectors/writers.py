"""Sinks: write exceptions / matched / metrics to any environment."""
from __future__ import annotations

import logging
from typing import Any

from ..config.models import SinkConfig, SinkType
from .readers import _str_opts, load_plugin

log = logging.getLogger(__name__)


def jdbc_execute(spark, options: dict[str, Any], statements: list[str]) -> None:
    """Run DDL/DML on a JDBC target through the driver JVM (used for idempotent pre/post actions)."""
    if not statements:
        return
    jvm = spark.sparkContext._jvm
    driver = options.get("driver")
    if driver:
        jvm.java.lang.Class.forName(driver, True, jvm.java.lang.Thread.currentThread().getContextClassLoader())
    props = jvm.java.util.Properties()
    for k in ("user", "password"):
        if options.get(k):
            props.setProperty(k, str(options[k]))
    conn = jvm.java.sql.DriverManager.getConnection(options["url"], props)
    try:
        conn.setAutoCommit(False)
        stmt = conn.createStatement()
        for sql in statements:
            log.info("jdbc action: %s", sql[:200])
            stmt.execute(sql)
        conn.commit()
        stmt.close()
    finally:
        conn.close()


FLAT_FORMATS = {"csv", "text", "jdbc"}


def flatten_complex(df):
    """Arrays -> 'a;b;c', structs/maps -> JSON: needed for CSV files and JDBC tables."""
    from pyspark.sql import functions as F
    from pyspark.sql.types import ArrayType, MapType, StructType

    cols = []
    for f in df.schema.fields:
        c = F.col(f"`{f.name}`")
        if isinstance(f.dataType, ArrayType):
            c = F.concat_ws(";", c.cast("array<string>"))
        elif isinstance(f.dataType, (MapType, StructType)):
            c = F.to_json(c)
        cols.append(c.alias(f.name))
    return df.select(*cols)


def write_sink(spark, df, sink: SinkConfig) -> None:
    if sink.columns:
        df = df.select(*[c for c in sink.columns])
    fmt = "jdbc" if sink.connector == SinkType.jdbc else (sink.format or "").lower()
    if fmt in FLAT_FORMATS or sink.options.get("flatten") in (True, "true"):
        df = flatten_complex(df)
    if sink.coalesce:
        df = df.coalesce(sink.coalesce)
    t = sink.connector
    opts = _str_opts(sink.options)

    if t == SinkType.jdbc:
        jdbc_execute(spark, sink.options, sink.pre_actions)
        opts.setdefault("batchsize", "10000")
        (df.write.format("jdbc").options(**opts).option("dbtable", sink.table or sink.options.get("dbtable"))
         .mode(sink.mode).save())
        jdbc_execute(spark, sink.options, sink.post_actions)
    elif t == SinkType.file:
        w = df.write.format(sink.format or "parquet").options(**opts).mode(sink.mode)
        if sink.format == "csv":
            w = w.option("header", opts.get("header", "true"))
        if sink.partition_by:
            w = w.partitionBy(*sink.partition_by)
        w.save(sink.path)
    elif t == SinkType.table:
        if sink.pre_actions:
            for sql in sink.pre_actions:
                spark.sql(sql)
        w = df.write.format(sink.format or "parquet").options(**opts).mode(sink.mode)
        if sink.partition_by:
            w = w.partitionBy(*sink.partition_by)
        w.saveAsTable(sink.table)
    elif t == SinkType.kafka:
        from pyspark.sql import functions as F

        key_col = sink.options.get("key_column")
        out = df.select(
            (F.col(key_col).cast("string") if key_col else F.lit(None).cast("string")).alias("key"),
            F.to_json(F.struct(*df.columns)).alias("value"),
        )
        kopts = {k: v for k, v in opts.items() if k != "key_column"}
        out.write.format("kafka").options(**kopts).option("topic", sink.topic or sink.options.get("topic")).save()
    elif t == SinkType.tempview:
        df.createOrReplaceTempView(sink.tempview)
    elif t == SinkType.console:
        df.show(int(sink.options.get("rows", 20)), truncate=False)
    elif t == SinkType.spark_format:
        w = df.write.format(sink.format).options(**opts).mode(sink.mode)
        if sink.partition_by:
            w = w.partitionBy(*sink.partition_by)
        w.save(sink.path) if sink.path else w.save()
    elif t == SinkType.custom:
        load_plugin(sink.plugin)(spark=spark, df=df, config=sink)
    else:  # pragma: no cover
        raise ValueError(f"unsupported sink {t}")
