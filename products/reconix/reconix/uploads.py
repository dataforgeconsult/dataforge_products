"""Upload a data file from the console and use it as a reconciliation source.

Where the file goes (the user picks):
  server        kept on the Reconix server under RECONIX_UPLOAD_DIR, limited to RECONIX_UPLOAD_MAX_MB_LOCAL.
                Spark must see the same folder (shared NFS mount) when it runs on other machines.
  object store  any saved S3 / StorageGRID / MinIO / Azure / GCS / HDFS / local-folder connection, at the bucket
                and folder chosen; limited to RECONIX_UPLOAD_MAX_MB.
  database      any saved database connection: the rows are loaded into a table (create, replace or append);
                CSV, Excel and JSON files only.

Each upload returns a ready dataset definition (connector, connection, path or table, format and options) that the
console drops into the recon form, plus the detected columns and a few sample rows.
Bank statements (PDF, Word, MT940, CAMT.053, OFX, or CSV/Excel marked as a statement) become `bank_statement`
datasets; for those the preview is the parsed transactions.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from .connections import drivers, store
from .connections.catalog import JDBC_TYPES, OBJECT_TYPES
from .settings import get_settings

log = logging.getLogger(__name__)

SAFE = re.compile(r"[^A-Za-z0-9._-]+")
DATA_FORMATS = {".csv": "csv", ".txt": "csv", ".tsv": "csv", ".psv": "csv", ".json": "json", ".jsonl": "json",
                ".ndjson": "json", ".parquet": "parquet", ".orc": "orc", ".avro": "avro", ".xlsx": "excel", ".xlsm": "excel"}
STATEMENT_EXT = {".pdf", ".docx", ".sta", ".mt940", ".940", ".xml", ".ofx", ".qfx"}
CONNECTOR_FOR = {"s3": "s3", "storagegrid": "storagegrid", "minio": "minio", "azure": "azure", "gcs": "gcs",
                 "hdfs": "hdfs", "local": "file"}


class UploadError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Staged:
    path: str  # temp file on the API server
    name: str  # safe original file name
    size: int

    def open(self):
        return open(self.path, "rb")

    def head(self, n: int = 65536) -> bytes:
        with open(self.path, "rb") as f:
            return f.read(n)

    def discard(self) -> None:
        try:
            os.remove(self.path)
        except OSError:
            pass


def safe_name(name: str) -> str:
    base = os.path.basename(name or "upload")
    base = SAFE.sub("_", base).strip("._") or "upload"
    return base[:120]


def limit_bytes(destination: str) -> int:
    s = get_settings()
    return (s.upload_max_mb_local if destination == "server" else s.upload_max_mb) * 1024 * 1024


async def stage(upload, destination: str) -> Staged:
    """Stream the upload to a temp file, stopping as soon as it passes the destination's size limit."""
    limit = limit_bytes(destination)
    fd, tmp = tempfile.mkstemp(prefix="reconix-upload-")
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise UploadError(f"the file is larger than the {limit // (1024 * 1024)} MB limit for this destination", 413)
                out.write(chunk)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if size == 0:
        os.remove(tmp)
        raise UploadError("the file is empty")
    return Staged(tmp, safe_name(upload.filename), size)


def kind_of(name: str, head: bytes, declared: Optional[str]) -> str:
    """'statement' or 'data'."""
    if declared in ("statement", "data"):
        return declared
    ext = os.path.splitext(name.lower())[1]
    if ext in STATEMENT_EXT or head.startswith(b"%PDF"):
        return "statement"
    if ext == ".xml" or b"camt.053" in head:
        return "statement"
    return "data"


def data_format(name: str) -> str:
    ext = os.path.splitext(name.lower())[1]
    f = DATA_FORMATS.get(ext)
    if not f:
        raise UploadError(f"unsupported data file type '{ext or name}'. Use CSV, JSON, Parquet, ORC, Avro or Excel, "
                          "or upload it as a bank statement")
    return f


def csv_options(head: bytes) -> dict[str, str]:
    text = head.decode("utf-8-sig", errors="replace")
    try:
        delim = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|").delimiter
    except csv.Error:
        delim = ","
    return {"header": "true", "delimiter": delim}


# ------------------------------------------------------------------------------------------ previews
def _infer(values: list[Any]) -> str:
    vals = [v for v in values if v not in (None, "")]
    if not vals:
        return "string"

    def all_(fn):
        try:
            return all(fn(v) for v in vals)
        except Exception:
            return False

    if all_(lambda v: re.fullmatch(r"-?\d{1,18}", str(v))):
        return "bigint"
    if all_(lambda v: isinstance(v, (int, float, Decimal)) or re.fullmatch(r"-?[\d,]*\.?\d+", str(v).replace(",", ""))):
        return "decimal(20,4)"
    if all_(lambda v: isinstance(v, (date, datetime)) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)[:10])):
        return "date"
    return "string"


def table_rows(st: Staged, fmt: str, options: dict[str, str], sheet: Optional[str] = None,
               limit: Optional[int] = None) -> tuple[list[str], Any]:
    """Header and a row iterator for CSV / Excel / JSON files."""
    if fmt == "csv":
        f = open(st.path, newline="", encoding="utf-8-sig", errors="replace")
        r = csv.reader(f, delimiter=options.get("delimiter", ","))
        header = next(r, [])
        return [h.strip() or f"col_{i + 1}" for i, h in enumerate(header)], r
    if fmt == "excel":
        try:
            import openpyxl
        except ModuleNotFoundError as e:
            raise UploadError("reading Excel needs the openpyxl package on the API server") from e
        wb = openpyxl.load_workbook(st.path, read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = [str(h).strip() if h is not None else f"col_{i + 1}" for i, h in enumerate(next(it, []))]
        return header, it
    if fmt == "json":
        with open(st.path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        text = text.strip()
        recs = json.loads(text) if text.startswith("[") else [json.loads(l) for l in text.splitlines() if l.strip()]
        if isinstance(recs, dict):
            recs = [recs]
        header = list(dict.fromkeys(k for r in recs[:1000] for k in r))
        return header, ([r.get(h) for h in header] for r in recs)
    raise UploadError(f"{fmt} files cannot be previewed or loaded into a database; send them to object storage")


def preview(st: Staged, kind: str, fmt: str, options: dict[str, str], statement_opts: Any = None,
            sheet: Optional[str] = None, n: int = 20) -> dict[str, Any]:
    if kind == "statement":
        from . import statements

        with st.open() as f:
            data = f.read()
        rows, summary = statements.read_statements([(st.name, data)], statement_opts)
        cols = statements.COLUMNS + (["search_score"] if rows and "search_score" in rows[0] else [])
        return {"columns": [{"name": c, "type": "string"} for c in cols], "rows": [_json_row(r, cols) for r in rows[:500]],
                "summary": summary, "total": len(rows)}
    if fmt in ("parquet", "orc", "avro"):
        return {"columns": [], "rows": [], "note": f"{fmt} files are previewed after upload from the connection browser"}
    header, it = table_rows(st, fmt, options, sheet)
    sample = []
    for row in it:
        sample.append(list(row))
        if len(sample) >= max(n, 200):
            break
    cols = [{"name": h, "type": _infer([r[i] if i < len(r) else None for r in sample])} for i, h in enumerate(header)]
    return {"columns": cols, "rows": [dict(zip(header, [_j(v) for v in r])) for r in sample[:n]]}


def _j(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v


def _json_row(r: dict[str, Any], cols: list[str]) -> dict[str, Any]:
    return {c: _j(r.get(c)) for c in cols}


# ------------------------------------------------------------------------------------------ destinations
def _object_key(folder: Optional[str], name: str) -> str:
    folder = (folder or "").strip().strip("/")
    if ".." in folder.split("/"):
        raise UploadError("the folder may not contain '..'")
    return f"{folder}/{name}" if folder else name


def to_server(st: Staged, folder: Optional[str]) -> dict[str, Any]:
    base = os.path.realpath(get_settings().upload_dir)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rel = _object_key(folder or stamp, st.name)
    dest = os.path.realpath(os.path.join(base, rel))
    if not dest.startswith(base + os.sep):
        raise UploadError("the folder escapes the upload directory")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(st.path, dest + ".part")
    os.replace(dest + ".part", dest)
    return {"destination": "server", "path": dest, "uri": "file://" + dest}


def to_object_store(st: Staged, connection: str, bucket: Optional[str], folder: Optional[str]) -> dict[str, Any]:
    spec = store.resolve(connection)
    t = spec["type"]
    if t not in OBJECT_TYPES:
        raise UploadError(f"connection '{connection}' ({t}) is not a file store")
    b = bucket or drivers.default_bucket(spec) or ""
    if t not in ("hdfs", "local") and not b:
        raise UploadError("choose a bucket / container")
    key = _object_key(folder, st.name)
    os_ = drivers.object_store(spec, timeout=60)
    with st.open() as f:
        os_.write(b, key, f, st.size)
    from .connections.spark_bind import object_uri

    return {"destination": "connection", "connection": connection, "connection_type": t, "bucket": b or None,
            "path": key, "uri": object_uri(spec, b, key)}


def _sql_type(t: str) -> str:
    return {"bigint": "BIGINT", "decimal(20,4)": "NUMERIC(20,4)", "date": "DATE"}.get(t, "TEXT")


def _convert(v: Any, t: str) -> Any:
    if v in (None, ""):
        return None
    try:
        if t == "bigint":
            return int(str(v).strip())
        if t.startswith("decimal"):
            return Decimal(str(v).replace(",", "").strip())
        if t == "date":
            return v if isinstance(v, (date, datetime)) else date.fromisoformat(str(v)[:10])
    except (ValueError, InvalidOperation):
        return str(v)
    return str(v) if not isinstance(v, str) else v


def to_database(st: Staged, connection: str, table: str, mode: str, fmt: str, options: dict[str, str],
                sheet: Optional[str] = None, database: Optional[str] = None) -> dict[str, Any]:
    """Load CSV / Excel / JSON rows into a table through the connection (create, replace or append)."""
    from sqlalchemy import Column, MetaData, Table, inspect
    from sqlalchemy import types as T

    spec = store.resolve(connection)
    if spec["type"] not in JDBC_TYPES:
        raise UploadError(f"connection '{connection}' is not a database")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?", table or ""):
        raise UploadError("table must be a plain name, optionally schema.table")
    if mode not in ("create", "replace", "append"):
        raise UploadError("mode must be create, replace or append")
    schema, _, name = table.rpartition(".")
    schema = schema or None
    header, _ = table_rows(st, fmt, options, sheet)
    pv = preview(st, "data", fmt, options, sheet=sheet, n=0)
    types = {c["name"]: c["type"] for c in pv["columns"]}
    cols = [re.sub(r"[^A-Za-z0-9_]", "_", h).strip("_").lower() or f"col_{i + 1}" for i, h in enumerate(header)]
    eng = drivers._engine(spec, database, timeout=30)
    md = MetaData()
    sqlt = {"bigint": T.BigInteger(), "decimal(20,4)": T.Numeric(20, 4), "date": T.Date()}
    tbl = Table(name, md, *[Column(c, sqlt.get(types[h], T.Text())) for c, h in zip(cols, header)], schema=schema)
    exists = inspect(eng).has_table(name, schema=schema)
    if exists and mode == "create":
        raise UploadError(f"table {table} already exists: choose replace or append", 409)
    with eng.begin() as conn:
        if exists and mode == "replace":
            tbl.drop(conn)
            exists = False
        if not exists:
            tbl.create(conn)
        elif mode == "append":
            tbl = Table(name, MetaData(), schema=schema, autoload_with=conn)
            missing = [c for c in cols if c not in tbl.c]
            if missing:
                raise UploadError(f"table {table} has no columns {missing}", 409)
    batch, n = [], 0
    bs = get_settings().upload_jdbc_batch_rows
    _, it = table_rows(st, fmt, options, sheet)
    with eng.begin() as conn:
        for row in it:
            batch.append({c: _convert(row[i] if i < len(row) else None, types[h]) for i, (c, h) in enumerate(zip(cols, header))})
            if len(batch) >= bs:
                conn.execute(tbl.insert(), batch)
                n += len(batch)
                batch = []
        if batch:
            conn.execute(tbl.insert(), batch)
            n += len(batch)
    return {"destination": "database", "connection": connection, "table": table, "rows_loaded": n, "mode": mode,
            "columns": [{"name": c, "type": _sql_type(types[h])} for c, h in zip(cols, header)]}


# ------------------------------------------------------------------------------------------ dataset definition
def dataset_for(stored: dict[str, Any], kind: str, fmt: str, options: dict[str, str], name: str,
                statement_opts: Optional[dict[str, Any]] = None, sheet: Optional[str] = None) -> dict[str, Any]:
    ds: dict[str, Any] = {"name": name}
    if stored["destination"] == "database":
        ds.update(connector="jdbc", connection=stored["connection"], table=stored["table"])
        return ds
    if kind == "statement":
        ds["connector"] = "bank_statement"
        ds["statement"] = {k: v for k, v in (statement_opts or {}).items() if v not in (None, [], "")}
    else:
        ds.update(format=fmt, options=options if fmt == "csv" else {})
    if stored["destination"] == "server":
        ds.setdefault("connector", "file")
        ds["path"] = stored["uri"]
    else:
        ds.setdefault("connector", CONNECTOR_FOR[stored["connection_type"]])
        ds.update(connection=stored["connection"], path=stored["path"])
        if stored.get("bucket"):
            ds["bucket"] = stored["bucket"]
    return ds


def excel_to_csv(st: Staged, sheet: Optional[str] = None) -> Staged:
    """Spark reads CSV natively but not Excel, so a data workbook is stored as CSV (one sheet)."""
    header, it = table_rows(st, "excel", {}, sheet)
    fd, tmp = tempfile.mkstemp(prefix="reconix-upload-", suffix=".csv")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(header)
        for row in it:
            w.writerow(["" if v is None else (v.isoformat() if isinstance(v, (date, datetime)) else v) for v in row])
    st.discard()
    return Staged(tmp, os.path.splitext(st.name)[0] + ".csv", os.path.getsize(tmp))
