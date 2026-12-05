"""Connections: encrypted store, catalog, Spark bindings, discovery API.

Live-source tests (PostgreSQL / MySQL / S3 / Azure / GCS / local) run when RECONIX_SANDBOX=1 and the sandbox
sources are up (deploy/docker/docker-compose.sandbox.yml or examples/sandbox), otherwise they are skipped.
"""
import os

import pytest
from fastapi.testclient import TestClient

SANDBOX = os.environ.get("RECONIX_SANDBOX") == "1"
H = os.environ.get("SANDBOX_HOST", "127.0.0.1")


@pytest.fixture
def client(workdir):
    from reconix.api.app import app

    with TestClient(app) as c:
        yield c


def test_catalog_has_storage_connectors(client):
    cat = client.get("/api/v1/connectors/catalog").json()
    types = {t["type"] for t in cat["connection_types"]}
    assert {"postgres", "mysql", "sqlserver", "oracle", "s3", "storagegrid", "minio", "azure", "gcs", "hdfs", "local",
            "kafka", "mongodb", "http"} <= types
    dsc = {d["connector"] for d in cat["dataset_connectors"]}
    assert {"s3", "storagegrid", "azure", "gcs", "hdfs", "jdbc", "tempview"} <= dsc
    sg = next(t for t in cat["connection_types"] if t["type"] == "storagegrid")
    assert [f["name"] for f in sg["fields"] if f["required"]] == ["endpoint", "access_key", "secret_key"]


def test_secrets_encrypted_masked_and_kept(client, workdir):
    from reconix.store.db import Connection, session_scope

    r = client.post("/api/v1/connections", json={"name": "pg_secret", "type": "postgres", "values": {
        "host": "db", "database": "x", "user": "u", "password": "S3cret!"}})
    assert r.status_code == 201 and r.json()["values"]["password"] == "••••••••"
    with session_scope() as s:
        raw = s.get(Connection, "pg_secret")
        assert "S3cret" not in (raw.secrets_enc or "") and "password" not in raw.config
    # update without password keeps the stored one
    client.put("/api/v1/connections/pg_secret", json={"values": {"host": "db2", "database": "x", "user": "u", "password": "••••••••"}})
    from reconix.connections.store import resolve

    v = resolve("pg_secret")["values"]
    assert v["password"] == "S3cret!" and v["host"] == "db2"
    assert client.post("/api/v1/connections", json={"name": "bad", "type": "storagegrid", "values": {}}).status_code == 422
    assert client.delete("/api/v1/connections/pg_secret").status_code == 204


def test_failed_test_is_reported_not_raised(client):
    r = client.post("/api/v1/connections/test", json={"type": "postgres", "values": {
        "host": "127.0.0.1", "port": 1, "database": "x", "user": "u", "password": "p"}}).json()
    assert r["ok"] is False and "Connection refused" in r["message"] or "connect" in r["message"].lower()


def test_spark_bindings():
    from reconix.connections.spark_bind import hadoop_conf, jdbc_options, kafka_options, object_uri

    sg = {"type": "storagegrid", "values": {"endpoint": "https://sg.bank.local:10443", "access_key": "AK", "secret_key": "SK",
                                            "path_style": True, "region": "us-east-1"}}
    c = hadoop_conf(sg, "settlement")
    assert c["fs.s3a.bucket.settlement.endpoint"] == "https://sg.bank.local:10443"
    assert c["fs.s3a.bucket.settlement.access.key"] == "AK" and c["fs.s3a.bucket.settlement.path.style.access"] == "true"
    assert object_uri(sg, "settlement", "/scheme/x.csv") == "s3a://settlement/scheme/x.csv"
    az = {"type": "azure", "values": {"account_name": "acct", "auth": "service_principal", "tenant_id": "t", "client_id": "c",
                                      "client_secret": "s", "protocol": "abfss"}}
    assert hadoop_conf(az, "cont")["fs.azure.account.auth.type.acct.dfs.core.windows.net"] == "OAuth"
    assert object_uri(az, "cont", "a/b") == "abfss://cont@acct.dfs.core.windows.net/a/b"
    assert object_uri({"type": "gcs", "values": {}}, "bk", "p") == "gs://bk/p"
    o = jdbc_options({"type": "sqlserver", "values": {"host": "h", "port": 1433, "database": "db", "user": "u", "password": "p",
                                                      "properties": "loginTimeout=30"}})
    assert o["url"].startswith("jdbc:sqlserver://h:1433;databaseName=db") and o["loginTimeout"] == "30"
    assert jdbc_options({"type": "oracle", "values": {"host": "h", "port": 1521, "service_name": "PDB"}})["url"] == "jdbc:oracle:thin:@//h:1521/PDB"
    k = kafka_options({"type": "kafka", "values": {"bootstrap_servers": "k:9092", "security_protocol": "SASL_SSL",
                                                   "sasl_mechanism": "SCRAM-SHA-512", "username": "u", "password": "p"}})
    assert "ScramLoginModule" in k["kafka.sasl.jaas.config"]


def test_dataset_with_connection_validates_and_binds(workdir, tmp_path):
    from reconix.config.models import DatasetConfig
    from reconix.connections import store
    from reconix.connections.spark_bind import bind_dataset

    store.create("lake_local", "local", {"base_path": str(tmp_path)})
    with pytest.raises(Exception, match="needs a connection"):
        DatasetConfig(name="x", connector="storagegrid", path="a.csv", format="csv")
    ds = DatasetConfig(name="x", connector="file", connection="lake_local", path="in/a.csv", format="csv")
    b = bind_dataset(None, ds)
    assert b.path == f"file://{tmp_path}/in/a.csv"
    store.create("pgc", "postgres", {"host": "h", "database": "d", "user": "u", "password": "p"})
    b = bind_dataset(None, DatasetConfig(name="y", connector="jdbc", connection="pgc", table="s.t"))
    assert b.options["url"].startswith("jdbc:postgresql://h:5432/d") and b.options["password"] == "p"
    with pytest.raises(ValueError, match="cannot be used"):
        bind_dataset(None, DatasetConfig(name="z", connector="s3", connection="pgc", path="a", format="csv"))


def test_local_discovery_and_dataset_columns(client, tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "cbs_20261105.csv").write_text("ref_no|txn_amount|value_date\nA1|1,000.50|05/11/2026\nA2|20.00|05/11/2026\n")
    client.post("/api/v1/connections", json={"name": "loc2", "type": "local", "values": {"base_path": str(tmp_path)}})
    lst = client.post("/api/v1/connections/loc2/discover", json={"action": "list", "ref": {"path": "in"}}).json()
    assert [i["name"] for i in lst["items"]] == ["cbs_20261105.csv"]
    draft = {"recon_id": "d", "parameters": {"run_date": "2026-11-05"},
             "variables": {"business_date": {"value": "{{ run_date }}", "type": "date"}, "tag": "{{ business_date | date_format('yyyyMMdd') }}"},
             "datasets": [{"name": "cbs", "connector": "file", "connection": "loc2", "path": "in/cbs_{{ tag }}.csv", "format": "csv",
                           "options": {"delimiter": "|"}, "column_formats": [{"column": "txn_amount", "type": "decimal"}],
                           "derived_columns": {"k": "upper(ref_no)"}}]}
    r = client.post("/api/v1/discovery/dataset-columns", json={"config": draft, "dataset": "cbs"}).json()
    assert [(c["name"], c["type"]) for c in r["columns"]] == [("ref_no", "string"), ("txn_amount", "decimal"),
                                                              ("value_date", "date"), ("k", "derived")]
    p = client.post("/api/v1/connections/loc2/discover", json={"action": "preview", "ref": {"path": "in/cbs_20261105.csv"}}).json()
    assert p["rows"][0] == ["A1", "1,000.50", "05/11/2026"]
    ctx = client.post("/api/v1/discovery/context", json={"config": draft}).json()
    assert ctx["ok"] and ctx["values"]["tag"] == "20261105"


def test_ui_config_and_spa(client):
    c = client.get("/api/v1/ui/config").json()
    assert c["brand_name"] and "auth_required" in c
    assert client.get("/api/v1/does-not-exist").status_code == 404


# ------------------------------------------------------------------ live sandbox sources
live = pytest.mark.skipif(not SANDBOX, reason="set RECONIX_SANDBOX=1 with sandbox sources running")
AZ_KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="


@live
@pytest.mark.parametrize("ctype,values,browse_action,ref,expect_col", [
    ("postgres", {"host": H, "port": int(os.environ.get("PG_PORT", 5432)), "database": "switchdb", "user": "recon",
                  "password": "recon123", "sslmode": "disable"}, "tables", {"schema": "switch"}, "rrn"),
    ("mysql", {"host": H, "port": int(os.environ.get("MYSQL_PORT", 3306)), "database": "cbs", "user": "recon",
               "password": "recon123"}, "tables", {"database": "cbs"}, "ref_no"),
    ("storagegrid", {"endpoint": os.environ.get("S3_ENDPOINT", f"http://{H}:9000"), "access_key": "minioadmin",
                     "secret_key": "minioadmin", "bucket": "settlement"}, "list", {"path": "scheme/2026/11/05"}, "retrieval_ref"),
    ("azure", {"account_name": "devstoreaccount1", "account_key": AZ_KEY, "container": "recon-archive",
               "endpoint": f"http://{H}:10000/devstoreaccount1"}, "list", {"path": "cbs/dt=2026-11-05"}, "ref_no"),
    ("gcs", {"project": "reconix", "bucket": "recon-gcs", "endpoint": os.environ.get("GCS_ENDPOINT", f"http://{H}:9023")},
     "list", {"path": "switch"}, "rrn"),
])
def test_live_sources(client, ctype, values, browse_action, ref, expect_col):
    r = client.post("/api/v1/connections/test", json={"type": ctype, "values": values}).json()
    assert r["ok"], r
    items = client.post("/api/v1/connections/discover", json={"connection": {"type": ctype, "values": values},
                                                                "action": browse_action, "ref": ref}).json()["items"]
    assert items
    first = items[0]
    col_ref = ({**ref, "table": "transactions" if ctype == "postgres" else "postings"}
               if ctype in ("postgres", "mysql") else {"path": first["path"]})
    cols = client.post("/api/v1/connections/discover", json={"connection": {"type": ctype, "values": values},
                                                               "action": "columns", "ref": col_ref}).json()["columns"]
    assert expect_col in [c["name"] for c in cols]
