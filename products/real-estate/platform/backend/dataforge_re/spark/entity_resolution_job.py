"""Spark entity resolution for large tenants (millions of records).

Same scoring as the online engine (engines/entity.compare), distributed:
  1. read source records (PostgreSQL via JDBC, or a Parquet/Delta path in the lakehouse)
  2. block on geohash-6 cells and their 8 neighbours (explode), plus a zone + first-name-token key
  3. score candidate pairs with a pandas UDF that calls entity.compare
  4. connected components over matched pairs by iterative min-label propagation
  5. write cluster assignments (and review-queue pairs) to the lakehouse; optionally back to PostgreSQL

  spark-submit --master spark://host:7077 -m dataforge_re.spark.entity_resolution_job \
      --org <org_id> --jdbc-url jdbc:postgresql://db:5432/dfre --jdbc-user u --jdbc-password p --out s3a://lake/realestate
"""
from __future__ import annotations

import argparse
import json

import pandas as pd


def build(spark, df, max_iter: int = 20):
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    from dataforge_re.engines.entity import compare
    from dataforge_re.engines.geo import geohash_neighbors
    from dataforge_re.engines.text import normalize

    @F.udf(T.ArrayType(T.StringType()))
    def neigh(gh):
        return geohash_neighbors(gh) if gh else []

    @F.udf(T.StringType())
    def name_key(zone, name):
        toks = sorted(t for t in normalize(name or "").split() if len(t) > 2)
        return f"{zone or ''}|{toks[0] if toks else ''}"

    cols = ["id", "source", "name", "address", "zone", "property_type", "lat", "lon", "geohash5", "size_m2", "units", "bedrooms", "price"]
    df = df.select(*cols).withColumn("nkey", name_key("zone", "name")).cache()
    a = df.alias("a")
    b = df.withColumn("cell", F.explode(neigh("geohash5"))).alias("b")
    geo_pairs = a.where(F.col("geohash5") != "").join(b, F.col("a.geohash5") == F.col("b.cell")).where(F.col("a.id") < F.col("b.id"))
    key_pairs = df.alias("a").join(df.alias("b"), F.col("a.nkey") == F.col("b.nkey")).where(F.col("a.id") < F.col("b.id"))
    sel = [F.struct(*[F.col(f"a.{c}").alias(c) for c in cols]).alias("ra"), F.struct(*[F.col(f"b.{c}").alias(c) for c in cols]).alias("rb")]
    pairs = geo_pairs.select(*sel).unionByName(key_pairs.select(*sel))
    pairs = pairs.withColumn("pk", F.concat_ws(":", "ra.id", "rb.id")).dropDuplicates(["pk"])

    schema = "a_id string, b_id string, score double, decision string, breakdown string"

    def clean(row):
        import math

        d = dict(row)
        return {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in d.items()}

    def score(batches):
        for pdf in batches:
            out = []
            for ra, rb in zip(pdf["ra"], pdf["rb"]):
                r = compare(clean(ra), clean(rb))
                out.append((ra["id"], rb["id"], r["score"], r["decision"], json.dumps(r)))
            yield pd.DataFrame(out, columns=["a_id", "b_id", "score", "decision", "breakdown"])

    scored = pairs.select("ra", "rb").mapInPandas(score, schema).cache()
    edges = scored.where(F.col("decision") == "match").select("a_id", "b_id")
    # connected components: label = min id reachable
    labels = df.select(F.col("id"), F.col("id").alias("label"))
    und = edges.unionByName(edges.select(F.col("b_id").alias("a_id"), F.col("a_id").alias("b_id"))).cache()
    for _ in range(max_iter):
        prop = und.join(labels, und.a_id == labels.id).select(F.col("b_id").alias("id"), F.col("label").alias("cand"))
        new = labels.join(prop, "id", "left").groupBy("id").agg(F.least(F.min("label"), F.min(F.coalesce("cand", "label"))).alias("label")).cache()
        changed = new.join(labels.withColumnRenamed("label", "old"), "id").where(F.col("label") != F.col("old")).limit(1).count()
        labels = new
        if changed == 0:
            break
    review = scored.where(F.col("decision") == "review")
    return labels, review, scored


def main(argv=None):
    from pyspark.sql import SparkSession

    p = argparse.ArgumentParser()
    p.add_argument("--org", required=True)
    p.add_argument("--input", help="parquet/delta path of source records (instead of JDBC)")
    p.add_argument("--jdbc-url")
    p.add_argument("--jdbc-user")
    p.add_argument("--jdbc-password")
    p.add_argument("--out", required=True, help="lakehouse root, e.g. s3a://lake/realestate")
    p.add_argument("--master", default=None)
    a = p.parse_args(argv)
    b = SparkSession.builder.appName(f"dfre-entity-resolution-{a.org[:8]}").config("spark.sql.adaptive.enabled", "true")
    if a.master:
        b = b.master(a.master)
    spark = b.getOrCreate()
    if a.input:
        df = spark.read.parquet(a.input).where(f"org_id = '{a.org}'")
    else:
        df = (spark.read.format("jdbc").option("url", a.jdbc_url).option("user", a.jdbc_user).option("password", a.jdbc_password)
              .option("dbtable", f"(select * from source_records where org_id = '{a.org}') t").option("fetchsize", 10000).load())
    labels, review, scored = build(spark, df)
    labels.write.mode("overwrite").parquet(f"{a.out}/entity/clusters/org_id={a.org}")
    review.write.mode("overwrite").parquet(f"{a.out}/entity/review/org_id={a.org}")
    stats = {"records": df.count(), "clusters": labels.select("label").distinct().count(), "pairs": scored.count(), "review": review.count()}
    print(json.dumps(stats))
    spark.stop()


if __name__ == "__main__":
    main()
