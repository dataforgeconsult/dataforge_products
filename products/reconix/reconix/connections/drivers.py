"""Discovery drivers: test a connection, browse databases/schemas/tables or buckets/folders/files, read columns
and preview rows. Runs on the API server with native Python clients (fast; no Spark job needed).

ref (what to inspect):
  SQL     {"database"?, "schema"?, "table"?, "query"?}
  object  {"bucket"?, "path"?, "format"?, "options"?}   path may be a file, a folder (Spark output) or a glob
  kafka   {"topic"}            mongodb {"database", "collection"}            http {"path", "records_path"}
"""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import logging
import os
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Optional

from .catalog import BY_TYPE, JDBC_TYPES, OBJECT_TYPES

log = logging.getLogger(__name__)
SYSTEM_SCHEMAS = {
    "postgres": {"pg_catalog", "information_schema", "pg_toast"},
    "mysql": {"information_schema", "mysql", "performance_schema", "sys"},
    "sqlserver": {"sys", "INFORMATION_SCHEMA", "guest", "db_owner", "db_accessadmin", "db_securityadmin", "db_ddladmin",
                  "db_backupoperator", "db_datareader", "db_datawriter", "db_denydatareader", "db_denydatawriter"},
    "oracle": {"SYS", "SYSTEM", "XDB", "OUTLN", "DBSNMP", "APPQOSSYS", "AUDSYS", "CTXSYS", "DVSYS", "GSMADMIN_INTERNAL",
               "LBACSYS", "MDSYS", "OJVMSYS", "OLAPSYS", "ORDDATA", "ORDSYS", "WMSYS", "GSMCATUSER", "DBSFWUSER",
               "REMOTE_SCHEDULER_AGENT", "SYSBACKUP", "SYSDG", "SYSKM", "SYSRAC", "SYS$UMF", "ANONYMOUS", "GGSYS",
               "DIP", "GSMUSER", "XS$NULL", "MDDATA", "ORACLE_OCM", "SPATIAL_CSW_ADMIN_USR", "PDBADMIN"},
}
SKIP_FILES = ("_SUCCESS", "_committed", "_started", ".crc", "_delta_log/", "_spark_metadata")


class DiscoveryError(RuntimeError):
    pass


def _jsonable(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray)):
        return v[:64].hex()
    if isinstance(v, (dict, list, str, int, float, bool)) or v is None:
        return v
    return str(v)


# ====================================================================== SQL
def sqlalchemy_url(t: str, v: dict[str, Any], database: Optional[str] = None):
    from sqlalchemy.engine import URL

    db = database or v.get("database") or None
    if t == "postgres":
        return URL.create("postgresql+psycopg2", v.get("user"), v.get("password"), v["host"], int(v.get("port") or 5432),
                          db or "postgres", query={"sslmode": v.get("sslmode") or "prefer"})
    if t == "mysql":
        return URL.create("mysql+pymysql", v.get("user"), v.get("password"), v["host"], int(v.get("port") or 3306), db)
    if t == "sqlserver":
        return URL.create("mssql+pytds", v.get("user"), v.get("password"), v["host"], int(v.get("port") or 1433), db)
    if t == "oracle":
        return URL.create("oracle+oracledb", v.get("user"), v.get("password"), v["host"], int(v.get("port") or 1521),
                          query={"service_name": v["service_name"]})
    if t == "db2":
        return URL.create("db2+ibm_db", v.get("user"), v.get("password"), v["host"], int(v.get("port") or 50000), db)
    if t == "sqlite":
        return URL.create("sqlite", database=v["path"])
    if t == "jdbc":
        if not v.get("sqlalchemy_url"):
            raise DiscoveryError("browsing needs 'SQLAlchemy URL' for generic JDBC connections")
        from sqlalchemy.engine import make_url

        u = make_url(v["sqlalchemy_url"])
        return u.set(username=u.username or v.get("user"), password=u.password or v.get("password"))
    raise DiscoveryError(f"no SQL driver for type {t}")


def _engine(spec: dict[str, Any], database: Optional[str] = None, timeout: int = 15):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    t, v = spec["type"], spec["values"]
    ca: dict[str, Any] = {}
    if t == "postgres":
        ca["connect_timeout"] = timeout
    elif t == "mysql":
        ca.update(connect_timeout=timeout, read_timeout=timeout * 3)
    elif t == "sqlserver":
        ca.update(login_timeout=timeout, timeout=timeout * 3)
    elif t == "oracle":
        ca["tcp_connect_timeout"] = timeout
    try:
        return create_engine(sqlalchemy_url(t, v, database), poolclass=NullPool, connect_args=ca)
    except ModuleNotFoundError as e:
        raise DiscoveryError(f"Python driver for {BY_TYPE[t]['label']} is not installed on the API server: {e.name}")


def _sql_test(spec, timeout):
    from sqlalchemy import text

    eng = _engine(spec, timeout=timeout)
    with eng.connect() as c:
        c.execute(text("SELECT 1 FROM DUAL" if spec["type"] == "oracle" else "SELECT 1"))
        ver = ".".join(str(x) for x in (eng.dialect.server_version_info or ()) if isinstance(x, int))
    return f"Connected to {BY_TYPE[spec['type']]['label']}" + (f" {ver}" if ver else "")


def _sql_databases(spec, timeout) -> list[dict]:
    from sqlalchemy import inspect, text

    t = spec["type"]
    eng = _engine(spec, timeout=timeout)
    with eng.connect() as c:
        if t == "postgres":
            names = [r[0] for r in c.execute(text("SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY 1"))]
        elif t == "sqlserver":
            names = [r[0] for r in c.execute(text("SELECT name FROM sys.databases WHERE database_id > 4 ORDER BY name"))]
        elif t == "mysql":
            names = [n for n in inspect(c).get_schema_names() if n not in SYSTEM_SCHEMAS["mysql"]]
        else:
            names = []
    return [{"name": n, "kind": "database"} for n in names]


def _sql_schemas(spec, ref, timeout) -> list[dict]:
    from sqlalchemy import inspect

    t = spec["type"]
    if t == "mysql":  # schema == database
        return [dict(d, kind="schema") for d in _sql_databases(spec, timeout)]
    eng = _engine(spec, ref.get("database"), timeout)
    with eng.connect() as c:
        names = inspect(c).get_schema_names()
    sysset = SYSTEM_SCHEMAS.get(t, set())
    if not ref.get("include_system"):
        names = [n for n in names if n not in sysset and not n.startswith(("pg_temp", "pg_toast"))]
    return [{"name": n, "kind": "schema"} for n in names]


def _schema_of(spec, ref):
    return ref.get("schema") or (ref.get("database") if spec["type"] == "mysql" else None)


def _sql_tables(spec, ref, timeout) -> list[dict]:
    from sqlalchemy import inspect

    eng = _engine(spec, ref.get("database") if spec["type"] != "mysql" else None, timeout)
    schema = _schema_of(spec, ref)
    with eng.connect() as c:
        ins = inspect(c)
        tables = [{"name": n, "kind": "table"} for n in ins.get_table_names(schema=schema)]
        try:
            tables += [{"name": n, "kind": "view"} for n in ins.get_view_names(schema=schema)]
        except NotImplementedError:
            pass
    return sorted(tables, key=lambda x: x["name"].lower())


def _qualified(spec, ref) -> str:
    schema = _schema_of(spec, ref)
    return f"{schema}.{ref['table']}" if schema else ref["table"]


def _sql_columns(spec, ref, timeout) -> list[dict]:
    from sqlalchemy import inspect, text

    eng = _engine(spec, ref.get("database") if spec["type"] != "mysql" else None, timeout)
    with eng.connect() as c:
        if ref.get("query"):
            res = c.execute(text(f"SELECT * FROM ({ref['query']}) reconix_q WHERE 1=0"))
            return [{"name": k, "type": ""} for k in res.keys()]
        cols = inspect(c).get_columns(ref["table"], schema=_schema_of(spec, ref))
    return [{"name": col["name"], "type": str(col["type"]), "nullable": col.get("nullable", True)} for col in cols]


def _sql_preview(spec, ref, limit, timeout) -> dict:
    from sqlalchemy import MetaData, Table, literal_column, select, text

    eng = _engine(spec, ref.get("database") if spec["type"] != "mysql" else None, timeout)
    with eng.connect() as c:
        if ref.get("query"):
            stmt = select(literal_column("*")).select_from(text(f"({ref['query']}) reconix_q")).limit(limit)
        else:
            tbl = Table(ref["table"], MetaData(), schema=_schema_of(spec, ref), autoload_with=c)
            stmt = select(tbl).limit(limit)
        res = c.execute(stmt)
        cols = list(res.keys())
        rows = [[_jsonable(x) for x in r] for r in res.fetchmany(limit)]
    return {"columns": cols, "rows": rows}


# ====================================================================== object stores
class RangeFile(io.RawIOBase):
    """Seekable read-only file over ranged GETs (pyarrow reads only parquet/orc footers + needed pages)."""

    def __init__(self, size: int, fetch: Callable[[int, int], bytes]):
        self._size, self._fetch, self._pos = size, fetch, 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self._pos
    def size(self): return self._size

    def seek(self, off, whence=0):
        self._pos = off if whence == 0 else (self._pos + off if whence == 1 else self._size + off)
        return self._pos

    def read(self, n=-1):
        if self._pos >= self._size:
            return b""
        end = self._size if n is None or n < 0 else min(self._size, self._pos + n)
        data = self._fetch(self._pos, end - 1)
        self._pos += len(data)
        return data

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


class ObjectStore:
    scheme = "s3a"

    def buckets(self) -> list[str]: raise NotImplementedError
    def list(self, bucket: str, prefix: str) -> tuple[list[str], list[dict]]: raise NotImplementedError
    def size(self, bucket: str, key: str) -> int: raise NotImplementedError
    def read(self, bucket: str, key: str, start: int, end: int) -> bytes: raise NotImplementedError
    def write(self, bucket: str, key: str, fileobj, size: int) -> None: raise NotImplementedError

    def all_objects(self, bucket: str, prefix: str, limit: int = 2000) -> list[dict]:
        out, stack = [], [prefix]
        while stack and len(out) < limit:
            p = stack.pop()
            dirs, files = self.list(bucket, p)
            out += files
            stack += dirs
        return out


class S3Store(ObjectStore):
    def __init__(self, v: dict[str, Any], timeout: int):
        import boto3
        from botocore.config import Config

        kw: dict[str, Any] = {"region_name": v.get("region") or "us-east-1"}
        if v.get("endpoint"):
            kw["endpoint_url"] = v["endpoint"]
        if v.get("auth", "keys") == "keys" and v.get("access_key"):
            kw.update(aws_access_key_id=v["access_key"], aws_secret_access_key=v.get("secret_key"),
                      aws_session_token=v.get("session_token") or None)
        if v.get("verify_ssl") is False:
            kw["verify"] = False
        elif v.get("ca_bundle"):
            kw["verify"] = v["ca_bundle"]
        style = "path" if v.get("path_style", bool(v.get("endpoint"))) else "auto"
        kw["config"] = Config(s3={"addressing_style": style}, connect_timeout=timeout, read_timeout=timeout * 2,
                              retries={"max_attempts": 2})
        self.c = boto3.client("s3", **kw)

    def buckets(self):
        return [b["Name"] for b in self.c.list_buckets().get("Buckets", [])]

    def list(self, bucket, prefix):
        dirs, files, token = [], [], None
        while True:
            kw = {"Bucket": bucket, "Prefix": prefix, "Delimiter": "/", "MaxKeys": 1000}
            if token:
                kw["ContinuationToken"] = token
            r = self.c.list_objects_v2(**kw)
            dirs += [p["Prefix"] for p in r.get("CommonPrefixes", [])]
            files += [{"key": o["Key"], "size": o["Size"], "modified": o["LastModified"].isoformat()} for o in r.get("Contents", [])]
            token = r.get("NextContinuationToken")
            if not token or len(files) > 5000:
                return dirs, files

    def size(self, bucket, key):
        return self.c.head_object(Bucket=bucket, Key=key)["ContentLength"]

    def read(self, bucket, key, start, end):
        return self.c.get_object(Bucket=bucket, Key=key, Range=f"bytes={start}-{end}")["Body"].read()

    def write(self, bucket, key, fileobj, size):
        self.c.upload_fileobj(fileobj, bucket, key)  # multipart above 8 MB


class AzureStore(ObjectStore):
    scheme = "abfss"

    def __init__(self, v: dict[str, Any], timeout: int):
        from azure.storage.blob import BlobServiceClient

        acct = v["account_name"]
        url = v.get("endpoint") or f"https://{acct}.blob.core.windows.net"
        auth = v.get("auth", "account_key")
        kw = {"connection_timeout": timeout, "read_timeout": timeout * 2}
        if auth == "connection_string":
            self.c = BlobServiceClient.from_connection_string(v["connection_string"], **kw)
        elif auth == "sas":
            self.c = BlobServiceClient(account_url=url, credential=v["sas_token"].lstrip("?"), **kw)
        elif auth == "service_principal":
            from azure.identity import ClientSecretCredential

            self.c = BlobServiceClient(account_url=url, credential=ClientSecretCredential(
                v["tenant_id"], v["client_id"], v["client_secret"]), **kw)
        else:
            self.c = BlobServiceClient(account_url=url, credential={"account_name": acct, "account_key": v["account_key"]}, **kw)

    def buckets(self):
        return [c["name"] for c in self.c.list_containers()]

    def list(self, bucket, prefix):
        dirs, files = [], []
        cc = self.c.get_container_client(bucket)
        from azure.storage.blob import BlobPrefix

        for it in cc.walk_blobs(name_starts_with=prefix or None, delimiter="/"):
            if isinstance(it, BlobPrefix):
                dirs.append(it.name)
            else:
                files.append({"key": it.name, "size": it.size, "modified": it.last_modified.isoformat() if it.last_modified else None})
        return dirs, files

    def size(self, bucket, key):
        return self.c.get_blob_client(bucket, key).get_blob_properties().size

    def read(self, bucket, key, start, end):
        return self.c.get_blob_client(bucket, key).download_blob(offset=start, length=end - start + 1).readall()

    def write(self, bucket, key, fileobj, size):
        self.c.get_blob_client(bucket, key).upload_blob(fileobj, length=size, overwrite=True, max_concurrency=4)


class GCSStore(ObjectStore):
    scheme = "gs"

    def __init__(self, v: dict[str, Any], timeout: int):
        from google.cloud import storage

        kw: dict[str, Any] = {}
        if v.get("endpoint"):
            from google.auth.credentials import AnonymousCredentials

            kw.update(client_options={"api_endpoint": v["endpoint"]}, credentials=AnonymousCredentials())
        elif v.get("service_account_json"):
            from google.oauth2 import service_account

            info = json.loads(v["service_account_json"])
            kw["credentials"] = service_account.Credentials.from_service_account_info(info)
            kw.setdefault("project", info.get("project_id"))
        self.c = storage.Client(project=v.get("project") or kw.pop("project", None) or "reconix", **kw)
        self.timeout = timeout

    def buckets(self):
        return [b.name for b in self.c.list_buckets(timeout=self.timeout)]

    def list(self, bucket, prefix):
        it = self.c.list_blobs(bucket, prefix=prefix or None, delimiter="/", timeout=self.timeout)
        files = [{"key": b.name, "size": b.size, "modified": b.updated.isoformat() if b.updated else None} for b in it]
        return sorted(it.prefixes), files

    def size(self, bucket, key):
        b = self.c.bucket(bucket).get_blob(key)
        if b is None:
            raise FileNotFoundError(key)
        return b.size

    def read(self, bucket, key, start, end):
        return self.c.bucket(bucket).blob(key).download_as_bytes(start=start, end=end)

    def write(self, bucket, key, fileobj, size):
        self.c.bucket(bucket).blob(key).upload_from_file(fileobj, size=size, timeout=max(self.timeout, 300))


class LocalStore(ObjectStore):
    scheme = "file"

    def __init__(self, v: dict[str, Any], timeout: int):
        self.base = os.path.realpath(v["base_path"])

    def _p(self, key: str) -> str:
        p = os.path.realpath(os.path.join(self.base, key.lstrip("/")))
        if not (p == self.base or p.startswith(self.base + os.sep)):
            raise DiscoveryError("path escapes the connection base directory")
        return p

    def buckets(self):
        return []

    def list(self, bucket, prefix):
        d = self._p(prefix)
        if not os.path.isdir(d):
            d, prefix = os.path.dirname(d), os.path.dirname(prefix.rstrip("/"))
            prefix = prefix + "/" if prefix else ""
        dirs, files = [], []
        for e in sorted(os.scandir(d), key=lambda e: e.name):
            rel = (prefix + e.name)
            if e.is_dir():
                dirs.append(rel + "/")
            else:
                st = e.stat()
                files.append({"key": rel, "size": st.st_size, "modified": datetime.fromtimestamp(st.st_mtime).isoformat()})
        return dirs, files

    def size(self, bucket, key):
        return os.path.getsize(self._p(key))

    def read(self, bucket, key, start, end):
        with open(self._p(key), "rb") as f:
            f.seek(start)
            return f.read(end - start + 1)

    def write(self, bucket, key, fileobj, size):
        import shutil

        p = self._p(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".part", "wb") as out:
            shutil.copyfileobj(fileobj, out, 1024 * 1024)
        os.replace(p + ".part", p)


class HDFSStore(ObjectStore):
    scheme = "hdfs"

    def __init__(self, v: dict[str, Any], timeout: int):
        import httpx

        if not v.get("webhdfs"):
            raise DiscoveryError("set the WebHDFS URL to browse HDFS")
        self.base, self.user = v["webhdfs"].rstrip("/") + "/webhdfs/v1", v.get("user") or "reconix"
        self.h = httpx.Client(timeout=timeout, follow_redirects=True)

    def _op(self, path, op, **kw):
        r = self.h.get(f"{self.base}/{path.lstrip('/')}", params={"op": op, "user.name": self.user, **kw})
        r.raise_for_status()
        return r

    def buckets(self):
        return []

    def list(self, bucket, prefix):
        st = self._op(prefix or "/", "LISTSTATUS").json()["FileStatuses"]["FileStatus"]
        p = prefix.rstrip("/") + "/" if prefix else ""
        dirs = [p + s["pathSuffix"] + "/" for s in st if s["type"] == "DIRECTORY"]
        files = [{"key": p + s["pathSuffix"], "size": s["length"],
                  "modified": datetime.fromtimestamp(s["modificationTime"] / 1000).isoformat()} for s in st if s["type"] == "FILE"]
        return dirs, files

    def size(self, bucket, key):
        return self._op(key, "GETFILESTATUS").json()["FileStatus"]["length"]

    def read(self, bucket, key, start, end):
        return self._op(key, "OPEN", offset=start, length=end - start + 1).content

    def write(self, bucket, key, fileobj, size):
        url = f"{self.base}/{key.lstrip('/')}"
        r = self.h.put(url, params={"op": "CREATE", "overwrite": "true", "user.name": self.user}, follow_redirects=False)
        target = r.headers.get("location") or url
        r2 = self.h.put(target, content=fileobj.read(), headers={"Content-Type": "application/octet-stream"})
        r2.raise_for_status()


def object_store(spec: dict[str, Any], timeout: int) -> ObjectStore:
    t, v = spec["type"], spec["values"]
    try:
        if t in ("s3", "storagegrid", "minio"):
            return S3Store(v, timeout)
        if t == "azure":
            return AzureStore(v, timeout)
        if t == "gcs":
            return GCSStore(v, timeout)
        if t == "local":
            return LocalStore(v, timeout)
        if t == "hdfs":
            return HDFSStore(v, timeout)
    except ModuleNotFoundError as e:
        raise DiscoveryError(f"Python client for {BY_TYPE[t]['label']} is not installed on the API server: {e.name}")
    raise DiscoveryError(f"{t} is not an object store")


def default_bucket(spec) -> Optional[str]:
    v = spec["values"]
    return v.get("bucket") or v.get("container")


def _is_data_file(key: str) -> bool:
    base = key.rsplit("/", 1)[-1]
    return bool(base) and not base.startswith((".", "_")) and not any(s in key for s in SKIP_FILES)


def resolve_object(store: ObjectStore, bucket: str, path: str) -> dict:
    """File, folder (pick first data file) or glob -> one concrete object."""
    path = (path or "").lstrip("/")
    if any(ch in path for ch in "*?["):
        fixed = path.split("*")[0].split("?")[0].split("[")[0]
        prefix = fixed[: fixed.rfind("/") + 1]
        cands = [o for o in store.all_objects(bucket, prefix) if fnmatch.fnmatch(o["key"], path) and _is_data_file(o["key"])]
        if not cands:
            raise DiscoveryError(f"no file matches {path}")
        return sorted(cands, key=lambda o: o["key"])[-1]
    if path and not path.endswith("/"):
        try:
            return {"key": path, "size": store.size(bucket, path)}
        except Exception:
            pass
    cands = [o for o in store.all_objects(bucket, path.rstrip("/") + "/" if path else "") if _is_data_file(o["key"])]
    if not cands:
        raise DiscoveryError(f"no data files under {path or '/'}")
    return sorted(cands, key=lambda o: o["key"])[0]


def guess_format(key: str, fmt: Optional[str]) -> str:
    if fmt:
        return fmt.lower()
    k = key.lower().removesuffix(".gz").removesuffix(".snappy")
    for ext, f in ((".parquet", "parquet"), (".orc", "orc"), (".csv", "csv"), (".tsv", "csv"), (".txt", "csv"),
                   (".jsonl", "json"), (".ndjson", "json"), (".json", "json"), (".avro", "avro")):
        if k.endswith(ext):
            return f
    return "parquet" if "part-" in k else "csv"


def _infer_type(vals: list[str]) -> str:
    vals = [x for x in vals if x not in ("", None)]
    if not vals:
        return "string"
    def all_(fn):
        try:
            return all(fn(x) for x in vals)
        except Exception:
            return False
    if all_(lambda x: str(int(x)) == x.lstrip("+").lstrip("0") or x == "0"):
        return "bigint"
    if all_(lambda x: float(x.replace(",", "")) is not None):
        return "decimal"
    for fmtx in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        if all_(lambda x: datetime.strptime(x, fmtx)):
            return "timestamp" if "%H" in fmtx else "date"
    return "string"


def _read_text_head(store, bucket, obj, n=65536) -> str:
    data = store.read(bucket, obj["key"], 0, min(obj["size"], n) - 1) if obj["size"] else b""
    if obj["key"].endswith(".gz"):
        import gzip

        try:
            data = gzip.decompress(data)
        except Exception:
            import zlib

            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data)
    return data.decode("utf-8-sig", errors="replace")


def _csv_rows(text: str, options: dict) -> tuple[list[str], list[list[str]]]:
    lines = text.splitlines()
    if len(lines) > 1 and not text.endswith("\n"):
        lines = lines[:-1]  # drop partial last line
    sample = "\n".join(lines)
    delim = options.get("delimiter") or options.get("sep")
    if not delim:
        try:
            delim = csv.Sniffer().sniff(sample[:20000], delimiters=",|;\t~").delimiter
        except csv.Error:
            delim = ","
    rows = list(csv.reader(io.StringIO(sample), delimiter=delim))
    header = str(options.get("header", "true")).lower() != "false"
    if not rows:
        return [], []
    cols = rows[0] if header else [f"_c{i}" for i in range(len(rows[0]))]
    return [c.strip() for c in cols], rows[1:] if header else rows


def _file_columns(store, bucket, obj, fmt, options) -> list[dict]:
    if fmt == "csv":
        cols, rows = _csv_rows(_read_text_head(store, bucket, obj), options)
        return [{"name": c, "type": _infer_type([r[i] for r in rows[:200] if i < len(r)])} for i, c in enumerate(cols)]
    if fmt == "json":
        keys: dict[str, str] = {}
        text = _read_text_head(store, bucket, obj)
        recs = []
        if text.lstrip().startswith("["):
            try:
                recs = json.loads(text)[:50]
            except json.JSONDecodeError:
                recs = []
        else:
            for line in text.splitlines()[:50]:
                try:
                    recs.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        for r in recs:
            if isinstance(r, dict):
                for k, val in r.items():
                    keys.setdefault(k, type(val).__name__ if val is not None else "string")
        return [{"name": k, "type": t} for k, t in keys.items()]
    rf = RangeFile(obj["size"], lambda s, e: store.read(bucket, obj["key"], s, e))
    if fmt == "parquet":
        import pyarrow.parquet as pq

        return [{"name": f.name, "type": str(f.type)} for f in pq.read_schema(rf)]
    if fmt == "orc":
        import pyarrow.orc as po

        return [{"name": f.name, "type": str(f.type)} for f in po.ORCFile(rf).schema]
    raise DiscoveryError(f"column discovery for {fmt} files is not supported; type columns manually")


def _delta_columns(store, bucket, path) -> Optional[list[dict]]:
    log_prefix = path.rstrip("/") + "/_delta_log/"
    try:
        _, files = store.list(bucket, log_prefix)
    except Exception:
        return None
    commits = sorted(f["key"] for f in files if f["key"].endswith(".json"))
    for key in reversed(commits):
        size = store.size(bucket, key)
        for line in store.read(bucket, key, 0, size - 1).decode().splitlines():
            meta = json.loads(line).get("metaData")
            if meta:
                return [{"name": f["name"], "type": str(f["type"])} for f in json.loads(meta["schemaString"])["fields"]]
    return None


def _file_preview(store, bucket, obj, fmt, options, limit) -> dict:
    if fmt == "csv":
        cols, rows = _csv_rows(_read_text_head(store, bucket, obj, 262144), options)
        return {"columns": cols, "rows": rows[:limit]}
    if fmt == "json":
        text = _read_text_head(store, bucket, obj, 262144)
        recs = json.loads(text)[:limit] if text.lstrip().startswith("[") else [json.loads(l) for l in text.splitlines()[:limit] if l.strip()]
        cols = list(dict.fromkeys(k for r in recs for k in r))
        return {"columns": cols, "rows": [[_jsonable(r.get(c)) for c in cols] for r in recs]}
    rf = RangeFile(obj["size"], lambda s, e: store.read(bucket, obj["key"], s, e))
    if fmt == "parquet":
        import pyarrow.parquet as pq

        batch = next(pq.ParquetFile(rf).iter_batches(batch_size=limit), None)
    elif fmt == "orc":
        import pyarrow.orc as po

        batch = po.ORCFile(rf).read_stripe(0) if po.ORCFile(rf).nstripes else None
    else:
        raise DiscoveryError(f"preview for {fmt} is not supported")
    if batch is None:
        return {"columns": [], "rows": []}
    d = batch.to_pylist()[:limit]
    cols = batch.schema.names
    return {"columns": cols, "rows": [[_jsonable(r.get(c)) for c in cols] for r in d]}


# ====================================================================== kafka / mongo / http
def _kafka_kw(v: dict[str, Any], timeout: int) -> dict:
    kw = dict(bootstrap_servers=[x.strip() for x in v["bootstrap_servers"].split(",")],
              security_protocol=v.get("security_protocol") or "PLAINTEXT", request_timeout_ms=timeout * 1000,
              api_version_auto_timeout_ms=timeout * 1000)
    if "SASL" in kw["security_protocol"]:
        kw.update(sasl_mechanism=v.get("sasl_mechanism") or "PLAIN", sasl_plain_username=v.get("username"),
                  sasl_plain_password=v.get("password"))
    if v.get("ssl_cafile"):
        kw["ssl_cafile"] = v["ssl_cafile"]
    return kw


def _kafka_topics(spec, timeout) -> list[dict]:
    from kafka import KafkaConsumer

    c = KafkaConsumer(**_kafka_kw(spec["values"], timeout))
    try:
        return [{"name": t, "kind": "topic"} for t in sorted(c.topics()) if not t.startswith("__")]
    finally:
        c.close()


def _kafka_columns(spec, ref, timeout) -> list[dict]:
    from kafka import KafkaConsumer, TopicPartition

    c = KafkaConsumer(**_kafka_kw(spec["values"], timeout), enable_auto_commit=False, consumer_timeout_ms=timeout * 1000)
    try:
        parts = [TopicPartition(ref["topic"], p) for p in (c.partitions_for_topic(ref["topic"]) or [])]
        c.assign(parts)
        ends = c.end_offsets(parts)
        for tp in parts:
            c.seek(tp, max(0, ends[tp] - 5))
        keys: dict[str, str] = {}
        for msgs in c.poll(timeout_ms=timeout * 1000).values():
            for m in msgs:
                try:
                    for k, val in json.loads(m.value).items():
                        keys.setdefault(k, type(val).__name__)
                except Exception:
                    keys.setdefault("value", "string")
        return [{"name": k, "type": t} for k, t in keys.items()] or [{"name": "key", "type": "binary"}, {"name": "value", "type": "binary"}]
    finally:
        c.close()


def _mongo(spec, timeout):
    from pymongo import MongoClient

    return MongoClient(spec["values"]["uri"], serverSelectionTimeoutMS=timeout * 1000)


def _http(spec, ref, timeout):
    import httpx

    v = spec["values"]
    headers = {}
    auth = None
    if v.get("auth") == "bearer":
        headers["Authorization"] = f"Bearer {v.get('token')}"
    elif v.get("auth") == "header":
        headers[v.get("header_name") or "X-API-Key"] = v.get("header_value") or ""
    elif v.get("auth") == "basic":
        auth = (v.get("username") or "", v.get("password") or "")
    url = v["base_url"].rstrip("/") + ("/" + ref.get("path", "").lstrip("/") if ref.get("path") else "")
    r = httpx.get(url, headers=headers, auth=auth, timeout=timeout, verify=v.get("verify_ssl", True))
    r.raise_for_status()
    return r


def _records(data, path):
    for p in [x for x in (path or "").split(".") if x]:
        data = data[p]
    return data if isinstance(data, list) else [data]


# ====================================================================== public API
def run(spec: dict[str, Any], action: str, ref: Optional[dict[str, Any]] = None, limit: int = 20,
        timeout: int = 20) -> dict[str, Any]:
    """Dispatch a discovery action. Returns {"ok", "action", ...payload, "elapsed_ms"}."""
    ref = ref or {}
    t = spec["type"]
    if t not in BY_TYPE:
        raise DiscoveryError(f"unknown connection type {t}")
    t0 = time.time()
    out: dict[str, Any] = {"ok": True, "action": action}
    try:
        if t in JDBC_TYPES:
            if action == "test":
                if t == "db2" and not _has("ibm_db_sa"):
                    raise DiscoveryError("Db2 browsing needs the ibm_db_sa package; Spark JDBC still works")
                out["message"] = _sql_test(spec, timeout)
            elif action == "databases":
                out["items"] = _sql_databases(spec, timeout)
            elif action == "schemas":
                out["items"] = _sql_schemas(spec, ref, timeout)
            elif action == "tables":
                out["items"] = _sql_tables(spec, ref, timeout)
            elif action == "columns":
                out["columns"] = _sql_columns(spec, ref, timeout)
            elif action == "preview":
                out.update(_sql_preview(spec, ref, limit, timeout))
            else:
                raise DiscoveryError(f"unsupported action {action}")
        elif t in OBJECT_TYPES:
            store = object_store(spec, timeout)
            bucket = ref.get("bucket") or default_bucket(spec) or ""
            if action == "test":
                if t == "local":
                    if not os.path.isdir(store.base):
                        raise DiscoveryError(f"{store.base} is not a readable directory")
                    out["message"] = f"Directory {store.base} is readable ({len(os.listdir(store.base))} entries)"
                elif bucket:
                    dirs, files = store.list(bucket, "")
                    out["message"] = f"Connected; {'container' if t == 'azure' else 'bucket'} '{bucket}' has {len(dirs)} folders and {len(files)} files at root"
                else:
                    bs = store.buckets() if t != "hdfs" else []
                    if t == "hdfs":
                        store.list("", "/")
                    out["message"] = f"Connected; {len(bs)} buckets/containers visible" if t != "hdfs" else "Connected to HDFS"
            elif action == "buckets":
                out["items"] = [{"name": b, "kind": "bucket"} for b in store.buckets()]
            elif action == "list":
                prefix = (ref.get("path") or "").lstrip("/")
                if prefix and not prefix.endswith("/"):
                    prefix += "/"
                dirs, files = store.list(bucket, prefix)
                out["items"] = [{"name": d.rstrip("/").rsplit("/", 1)[-1] + "/", "path": d, "kind": "folder"} for d in dirs] + \
                    [{"name": f["key"].rsplit("/", 1)[-1], "path": f["key"], "kind": "file", "size": f["size"],
                      "modified": f.get("modified")} for f in files]
                out["bucket"], out["prefix"] = bucket, prefix
            elif action in ("columns", "preview"):
                path = ref.get("path") or ""
                fmt0 = (ref.get("format") or "").lower()
                if fmt0 == "delta" and action == "columns":
                    cols = _delta_columns(store, bucket, path)
                    if cols is None:
                        raise DiscoveryError("no delta log found")
                    out["columns"] = cols
                else:
                    obj = resolve_object(store, bucket, path)
                    fmt = guess_format(obj["key"], fmt0 if fmt0 != "delta" else "parquet")
                    out["resolved_file"] = obj["key"]
                    out["format"] = fmt
                    if action == "columns":
                        out["columns"] = _file_columns(store, bucket, obj, fmt, ref.get("options") or {})
                    else:
                        out.update(_file_preview(store, bucket, obj, fmt, ref.get("options") or {}, limit))
            else:
                raise DiscoveryError(f"unsupported action {action}")
        elif t == "kafka":
            if action in ("test", "topics", "tables"):
                items = _kafka_topics(spec, timeout)
                out["items"] = items
                out["message"] = f"Connected; {len(items)} topics"
            elif action == "columns":
                out["columns"] = _kafka_columns(spec, ref, timeout)
            else:
                raise DiscoveryError(f"unsupported action {action}")
        elif t == "mongodb":
            cl = _mongo(spec, timeout)
            try:
                if action == "test":
                    info = cl.server_info()
                    out["message"] = f"Connected to MongoDB {info.get('version')}"
                elif action == "databases":
                    out["items"] = [{"name": d, "kind": "database"} for d in cl.list_database_names() if d not in ("admin", "local", "config")]
                elif action == "tables":
                    db = ref.get("database") or spec["values"].get("database")
                    out["items"] = [{"name": c, "kind": "collection"} for c in sorted(cl[db].list_collection_names())]
                elif action in ("columns", "preview"):
                    db = ref.get("database") or spec["values"].get("database")
                    docs = list(cl[db][ref.get("collection") or ref.get("table")].find({}, limit=max(limit, 50)))
                    cols = list(dict.fromkeys(k for d in docs for k in d))
                    if action == "columns":
                        out["columns"] = [{"name": c, "type": type(next((d[c] for d in docs if c in d), None)).__name__} for c in cols]
                    else:
                        out.update(columns=cols, rows=[[_jsonable(d.get(c)) for c in cols] for d in docs[:limit]])
                else:
                    raise DiscoveryError(f"unsupported action {action}")
            finally:
                cl.close()
        elif t == "http":
            r = _http(spec, ref, timeout)
            if action == "test":
                out["message"] = f"HTTP {r.status_code} from {r.url}"
            else:
                recs = _records(r.json(), ref.get("records_path"))
                cols = list(dict.fromkeys(k for x in recs[:100] if isinstance(x, dict) for k in x))
                if action == "columns":
                    out["columns"] = [{"name": c, "type": type(recs[0].get(c)).__name__ if recs else ""} for c in cols]
                else:
                    out.update(columns=cols, rows=[[_jsonable(x.get(c)) for c in cols] for x in recs[:limit]])
    except DiscoveryError:
        raise
    except Exception as e:  # driver errors -> readable, short message for the UI
        msg = str(e).strip()
        if not msg or isinstance(e, TimeoutError):
            v = spec["values"]
            where = v.get("host") or v.get("endpoint") or v.get("bootstrap_servers") or v.get("uri", "").split("@")[-1] or ""
            msg = (f"no response from {where}:{v.get('port', '')} within {timeout}s - check host, port, firewall and VPN"
                   if where else f"no response within {timeout}s")
        elif "ServerSelectionTimeoutError" in type(e).__name__:
            msg = msg.split(" (configured timeouts")[0]
        raise DiscoveryError(f"{type(e).__name__}: {msg[:400]}") from e
    out["elapsed_ms"] = int((time.time() - t0) * 1000)
    return out


def _has(mod: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(mod) is not None
