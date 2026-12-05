"""Seed every sandbox source with the card-settlement sample data, so connections, discovery dropdowns and
end-to-end recons can be tested locally.

    python examples/sandbox/seed_sources.py            # defaults match docker-compose.sandbox.yml
    SANDBOX_HOST=127.0.0.1 PG_PORT=55432 ... python examples/sandbox/seed_sources.py

Sources and what they get:
  PostgreSQL  switchdb.switch.transactions (+ switch.terminals)        <- "Postilion switch"
  MySQL/MariaDB  cbs.postings (+ cbs.accounts)                         <- "core banking"
  S3 (MinIO, stand-in for StorageGRID)  s3://settlement/scheme/2026/11/05/scheme_20261105.{json,csv}
  Azure (Azurite)  container recon-archive: cbs/dt=2026-11-05/part-00000.parquet
  GCS (emulator)   bucket recon-gcs: switch/switch_20261105.parquet
  Local folder     $SANDBOX_LOCAL_DIR/*.csv
Each section is skipped (with a message) if that source is not reachable.
"""
from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from pathlib import Path

H = os.environ.get("SANDBOX_HOST", "127.0.0.1")
DATE = os.environ.get("SANDBOX_DATE", "2026-11-05")
TAG = DATE.replace("-", "")
ROOT = Path(__file__).resolve().parents[2]
WORK = Path(os.environ.get("SANDBOX_WORK_DIR", "/tmp/reconix-sandbox-data"))


def env(k, d):
    return os.environ.get(k, d)


def load():
    WORK.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / "examples/data/generate.py"), "--out", str(WORK), "--date", DATE],
                   check=True, capture_output=True)
    sw = list(csv.DictReader(open(WORK / f"switch_{TAG}.csv")))
    cbs = list(csv.DictReader(open(WORK / f"cbs_{TAG}.csv"), delimiter="|"))
    scheme = [json.loads(l) for l in open(WORK / f"scheme_{TAG}.json")]
    return sw, cbs, scheme


def step(name):
    def deco(fn):
        def run(*a):
            try:
                fn(*a)
                print(f"  ✔ {name}")
            except Exception as e:  # keep going with other sources
                print(f"  ✘ {name}: {type(e).__name__}: {str(e)[:200]}")
        return run
    return deco


@step("PostgreSQL switchdb.switch.transactions")
def seed_postgres(sw, cbs, scheme):
    import psycopg2

    c = psycopg2.connect(host=env("PG_HOST", H), port=int(env("PG_PORT", 5432)), user=env("PG_USER", "recon"),
                         password=env("PG_PASSWORD", "recon123"), dbname=env("PG_DB", "switchdb"))
    c.autocommit = True
    cur = c.cursor()
    cur.execute("CREATE SCHEMA IF NOT EXISTS switch")
    cur.execute("DROP TABLE IF EXISTS switch.transactions; DROP TABLE IF EXISTS switch.terminals")
    cur.execute("""CREATE TABLE switch.transactions (tran_id serial PRIMARY KEY, rrn varchar(12), stan varchar(6),
                   terminal_id varchar(8), pan_masked varchar(19), amount numeric(18,2), currency char(3),
                   txn_time timestamp, response_code varchar(2), channel varchar(8))""")
    rows = [(r["rrn"], r["stan"], r["terminal_id"], r["pan_masked"], r["amount"], r["currency"], r["txn_time"],
             r["response_code"], r["channel"]) for r in sw]
    cur.executemany("INSERT INTO switch.transactions (rrn,stan,terminal_id,pan_masked,amount,currency,txn_time,"
                    "response_code,channel) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", rows)
    cur.execute("CREATE TABLE switch.terminals AS SELECT DISTINCT terminal_id, 'Lagos' AS region FROM switch.transactions")
    c.close()


@step("MySQL/MariaDB cbs.postings")
def seed_mysql(sw, cbs, scheme):
    import pymysql

    c = pymysql.connect(host=env("MYSQL_HOST", H), port=int(env("MYSQL_PORT", 3306)), user=env("MYSQL_USER", "recon"),
                        password=env("MYSQL_PASSWORD", "recon123"), database="cbs", autocommit=True)
    cur = c.cursor()
    cur.execute("DROP TABLE IF EXISTS postings")
    cur.execute("DROP TABLE IF EXISTS accounts")
    cur.execute("""CREATE TABLE postings (id int auto_increment primary key, ref_no varchar(20), acct_no varchar(12),
                   txn_amount decimal(18,2), value_date date, status varchar(10), narration varchar(64))""")
    from datetime import datetime

    rows = [(r["ref_no"], r["acct_no"], r["txn_amount"].replace(",", ""),
             datetime.strptime(r["value_date"], "%d/%m/%Y").date(), r["status"], r["narration"]) for r in cbs]
    cur.executemany("INSERT INTO postings (ref_no,acct_no,txn_amount,value_date,status,narration) VALUES (%s,%s,%s,%s,%s,%s)", rows)
    cur.execute("CREATE TABLE accounts AS SELECT DISTINCT acct_no, 'SAVINGS' AS product FROM postings")
    c.close()


def _parquet_bytes(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows), buf)
    return buf.getvalue()


@step("S3 / StorageGRID stand-in: s3://settlement/scheme/...")
def seed_s3(sw, cbs, scheme):
    import boto3

    s3 = boto3.client("s3", endpoint_url=env("S3_ENDPOINT", f"http://{H}:9000"), region_name="us-east-1",
                      aws_access_key_id=env("S3_ACCESS_KEY", "minioadmin"), aws_secret_access_key=env("S3_SECRET_KEY", "minioadmin"))
    try:
        s3.create_bucket(Bucket="settlement")
    except Exception:
        pass
    base = f"scheme/{DATE.replace('-', '/')}/"
    s3.put_object(Bucket="settlement", Key=base + f"scheme_{TAG}.json", Body="\n".join(json.dumps(r) for r in scheme).encode())
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(scheme[0].keys()))
    w.writeheader()
    w.writerows(scheme)
    s3.put_object(Bucket="settlement", Key=base + f"scheme_{TAG}.csv", Body=out.getvalue().encode())
    s3.put_object(Bucket="settlement", Key=f"cbs/dt={DATE}/part-00000.parquet", Body=_parquet_bytes(
        [{**r, "txn_amount": float(r["txn_amount"].replace(",", ""))} for r in cbs]))


@step("Azure (Azurite) container recon-archive")
def seed_azure(sw, cbs, scheme):
    from azure.storage.blob import BlobServiceClient

    conn = env("AZURE_CONNECTION_STRING",
               "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsu"
               f"Fq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://{H}:10000/devstoreaccount1;")
    svc = BlobServiceClient.from_connection_string(conn)
    try:
        svc.create_container("recon-archive")
    except Exception:
        pass
    cc = svc.get_container_client("recon-archive")
    cc.upload_blob(f"cbs/dt={DATE}/part-00000.parquet",
                   _parquet_bytes([{**r, "txn_amount": float(r["txn_amount"].replace(",", ""))} for r in cbs]), overwrite=True)
    cc.upload_blob(f"switch/switch_{TAG}.csv", open(WORK / f"switch_{TAG}.csv", "rb").read(), overwrite=True)


@step("GCS (emulator) bucket recon-gcs")
def seed_gcs(sw, cbs, scheme):
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import storage

    cl = storage.Client(project="reconix", credentials=AnonymousCredentials(),
                        client_options={"api_endpoint": env("GCS_ENDPOINT", f"http://{H}:9023")})
    try:
        cl.create_bucket("recon-gcs")
    except Exception:
        pass
    b = cl.bucket("recon-gcs")
    b.blob(f"switch/switch_{TAG}.parquet").upload_from_string(_parquet_bytes(
        [{**r, "amount": float(r["amount"])} for r in sw]))
    b.blob(f"scheme/scheme_{TAG}.json").upload_from_string("\n".join(json.dumps(r) for r in scheme))


@step("MongoDB recon.scheme_settlements")
def seed_mongo(sw, cbs, scheme):
    from pymongo import MongoClient

    cl = MongoClient(env("MONGO_URI", f"mongodb://{H}:27017"), serverSelectionTimeoutMS=5000)
    col = cl["recon"]["scheme_settlements"]
    col.delete_many({})
    col.insert_many([dict(r) for r in scheme])


@step("Local folder")
def seed_local(sw, cbs, scheme):
    d = Path(env("SANDBOX_LOCAL_DIR", "/tmp/reconix-sandbox-local"))
    d.mkdir(parents=True, exist_ok=True)
    for f in WORK.glob(f"*_{TAG}.*"):
        (d / f.name).write_bytes(f.read_bytes())


if __name__ == "__main__":
    print(f"Seeding sandbox sources on {H} for business date {DATE}")
    data = load()
    for fn in (seed_postgres, seed_mysql, seed_s3, seed_azure, seed_gcs, seed_mongo, seed_local):
        fn(*data)
