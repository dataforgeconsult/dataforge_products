"""Dataset stage: read -> format columns -> derive -> filter -> select -> SQL transforms -> repartition -> persist -> view."""
from __future__ import annotations

import logging
from typing import Any

from ..config.models import ColumnFormat, DatasetConfig
from ..connectors.readers import read_dataset
from ..spark_session import storage_level

log = logging.getLogger(__name__)


def apply_column_format(df, cf: ColumnFormat):
    from pyspark.sql import functions as F

    if cf.column not in df.columns:
        raise ValueError(f"column_formats: column '{cf.column}' not found (have {df.columns})")
    c = F.col(f"`{cf.column}`")
    if cf.trim:
        c = F.trim(c.cast("string"))
    if cf.regex_replace:
        c = F.regexp_replace(c.cast("string"), cf.regex_replace[0], cf.regex_replace[1] if len(cf.regex_replace) > 1 else "")
    if cf.type == "date":
        c = F.to_date(c.cast("string"), cf.input_format) if cf.input_format else F.to_date(c)
    elif cf.type == "timestamp":
        c = F.to_timestamp(c.cast("string"), cf.input_format) if cf.input_format else F.to_timestamp(c)
    elif cf.type == "decimal":
        c = c.cast(f"decimal({cf.precision},{cf.scale})")
    elif cf.type == "int":
        c = c.cast("int")
    elif cf.type == "long":
        c = c.cast("bigint")
    elif cf.type == "double":
        c = c.cast("double")
    elif cf.type == "boolean":
        c = c.cast("boolean")
    elif cf.type == "string":
        c = c.cast("string")
    if cf.output_format:
        c = F.date_format(c, cf.output_format)
    if cf.upper:
        c = F.upper(c)
    if cf.lower:
        c = F.lower(c)
    if cf.lpad:
        c = F.lpad(c.cast("string"), cf.lpad, cf.pad_char)
    if cf.default is not None:
        c = F.coalesce(c, F.lit(cf.default))
    target = cf.rename_to or cf.column
    df = df.withColumn(target, c)
    if cf.rename_to and cf.rename_to != cf.column:
        df = df.drop(cf.column)
    return df


def build_dataset(spark, ds: DatasetConfig, ctx: dict[str, Any]):
    from pyspark.sql import functions as F

    df = read_dataset(spark, ds, ctx)
    for cf in ds.column_formats:
        df = apply_column_format(df, cf)
    for name, expr in ds.derived_columns.items():
        df = df.withColumn(name, F.expr(expr))
    if ds.filter:
        df = df.filter(F.expr(ds.filter))
    if ds.select:
        df = df.selectExpr(*ds.select)
    for i, sql in enumerate(ds.transforms):
        tmp = f"__{ds.name}_t{i}"
        df.createOrReplaceTempView(tmp)
        df = spark.sql(sql.replace("__THIS__", tmp))
    if ds.repartition:
        r = ds.repartition
        if r.num and r.columns:
            df = df.repartition(r.num, *r.columns)
        elif r.columns:
            df = df.repartition(*r.columns)
        elif r.num:
            df = df.repartition(r.num)
        if r.coalesce:
            df = df.coalesce(r.coalesce)
    return df


def finalize_dataset(df, ds: DatasetConfig):
    lvl = storage_level(ds.persist)
    if lvl is not None:
        df = df.persist(lvl)
    df.createOrReplaceTempView(ds.view_name)
    if ds.view_name != ds.name:
        df.createOrReplaceTempView(ds.name)
    return df
