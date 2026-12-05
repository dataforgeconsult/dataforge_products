"""Export a tenant's curated tables to the lakehouse (Parquet, or Delta when the delta-spark package is on the classpath).

Tables: golden_properties, source_records, transactions, valuations, index_points, tickets, units.  Partitioned by org_id
(and by period/zone where useful) so BI tools (Superset, Power BI, Dremio) and the Spark jobs read them directly.

  spark-submit -m dataforge_re.spark.lakehouse_export --org <id> --jdbc-url ... --out s3a://lake/realestate [--format delta]
"""
from __future__ import annotations

import argparse
import json

TABLES = {"golden_properties": ["zone"], "source_records": ["source"], "transactions": ["kind"], "valuations": [], "index_points": ["method"],
          "tickets": ["status"], "units": []}


def main(argv=None):
    from pyspark.sql import SparkSession

    p = argparse.ArgumentParser()
    p.add_argument("--org", required=True)
    p.add_argument("--jdbc-url", required=True)
    p.add_argument("--jdbc-user", default="")
    p.add_argument("--jdbc-password", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--format", default="parquet", choices=["parquet", "delta"])
    p.add_argument("--master", default=None)
    a = p.parse_args(argv)
    b = SparkSession.builder.appName(f"dfre-lakehouse-export-{a.org[:8]}")
    if a.master:
        b = b.master(a.master)
    spark = b.getOrCreate()
    counts = {}
    for t, parts in TABLES.items():
        df = (spark.read.format("jdbc").option("url", a.jdbc_url).option("user", a.jdbc_user).option("password", a.jdbc_password)
              .option("dbtable", f"(select * from {t} where org_id = '{a.org}') x").option("fetchsize", 10000).load())
        w = df.write.mode("overwrite").format(a.format)
        if parts:
            w = w.partitionBy(*parts)
        w.save(f"{a.out}/{t}/org_id={a.org}")
        counts[t] = df.count()
    print(json.dumps(counts))
    spark.stop()


if __name__ == "__main__":
    main()
