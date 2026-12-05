"""Saved connections: CRUD with encrypted secrets, and resolution (values may also be {{ secret('X') }} templates)."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from typing import Any, Optional

from ..settings import get_settings
from ..store.db import Connection, session_scope, to_dict, utcnow
from ..store.repository import NotFound
from ..templating import render
from .catalog import BY_TYPE, secret_fields

log = logging.getLogger(__name__)
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{1,127}$")
MASK = "••••••••"
_warned = False


def _fernet():
    from cryptography.fernet import Fernet

    global _warned
    key = get_settings().secret_key
    if not key:
        if not _warned:
            log.warning("RECONIX_SECRET_KEY not set: deriving a dev key. Set it in production (and keep it stable!)")
            _warned = True
        key = base64.urlsafe_b64encode(hashlib.sha256(("reconix-dev:" + get_settings().database_url).encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(d: dict[str, Any]) -> Optional[str]:
    return _fernet().encrypt(json.dumps(d).encode()).decode() if d else None


def decrypt(token: Optional[str]) -> dict[str, Any]:
    if not token:
        return {}
    return json.loads(_fernet().decrypt(token.encode()))


class ConnectionError_(ValueError):
    pass


def _split(conn_type: str, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if conn_type not in BY_TYPE:
        raise ConnectionError_(f"unknown connection type '{conn_type}' (have {sorted(BY_TYPE)})")
    known = {f["name"]: f for f in BY_TYPE[conn_type]["fields"]}
    secrets = secret_fields(conn_type)
    cfg, sec = {}, {}
    for k, v in (values or {}).items():
        if k not in known:
            continue
        if k in secrets:
            if v not in (None, "", MASK):
                sec[k] = v
        else:
            cfg[k] = v
    for f in known.values():  # defaults
        if f["name"] not in cfg and "default" in f and not f.get("secret"):
            cfg[f["name"]] = f["default"]
    return cfg, sec


def validate_required(conn_type: str, values: dict[str, Any]) -> list[str]:
    errs = []
    for f in BY_TYPE[conn_type]["fields"]:
        if not f.get("required"):
            continue
        cond = f.get("show_if") or {}
        if any(values.get(k, next((x.get("default") for x in BY_TYPE[conn_type]["fields"] if x["name"] == k), None)) != v
               for k, v in cond.items()):
            continue
        if values.get(f["name"]) in (None, ""):
            errs.append(f"{f['label']} is required")
    return errs


def public_view(c: Connection) -> dict[str, Any]:
    d = to_dict(c)
    sec = decrypt(d.pop("secrets_enc"))
    d["values"] = {**(d.pop("config") or {}), **{k: MASK for k in sec}}
    d["secrets_set"] = sorted(sec)
    d["type_label"] = BY_TYPE.get(c.type, {}).get("label", c.type)
    return d


def create(name: str, conn_type: str, values: dict[str, Any], description: Optional[str] = None,
           tags: Optional[list[str]] = None, created_by: Optional[str] = None) -> dict[str, Any]:
    if not NAME_RE.match(name or ""):
        raise ConnectionError_("name must start with a letter: letters, digits, '_' or '-' (2-128 chars)")
    from .. import licensing

    licensing.check_connection(conn_type)
    cfg, sec = _split(conn_type, values)
    errs = validate_required(conn_type, {**cfg, **sec})
    if errs:
        raise ConnectionError_("; ".join(errs))
    with session_scope() as s:
        if s.get(Connection, name) is not None:
            raise ConnectionError_(f"connection '{name}' already exists")
        c = Connection(name=name, type=conn_type, description=description, config=cfg, secrets_enc=encrypt(sec),
                       tags=tags or [], created_by=created_by)
        s.add(c)
        s.flush()
        return public_view(c)


def update(name: str, values: dict[str, Any], description: Optional[str] = None,
           tags: Optional[list[str]] = None) -> dict[str, Any]:
    with session_scope() as s:
        c = s.get(Connection, name)
        if c is None:
            raise NotFound(f"connection '{name}' not found")
        cfg, sec = _split(c.type, values)
        merged_sec = {**decrypt(c.secrets_enc), **sec}  # empty / masked secret = keep existing
        for k, v in (values or {}).items():  # explicit null clears a secret
            if v is None and k in merged_sec:
                merged_sec.pop(k)
        errs = validate_required(c.type, {**cfg, **merged_sec})
        if errs:
            raise ConnectionError_("; ".join(errs))
        c.config, c.secrets_enc = cfg, encrypt(merged_sec)
        if description is not None:
            c.description = description
        if tags is not None:
            c.tags = tags
        s.flush()
        return public_view(c)


def delete(name: str) -> None:
    with session_scope() as s:
        c = s.get(Connection, name)
        if c is None:
            raise NotFound(f"connection '{name}' not found")
        s.delete(c)


def list_all(conn_type: Optional[str] = None) -> list[dict[str, Any]]:
    from sqlalchemy import select

    with session_scope() as s:
        q = select(Connection).order_by(Connection.name)
        if conn_type:
            q = q.where(Connection.type == conn_type)
        return [public_view(c) for c in s.scalars(q)]


def get_public(name: str) -> dict[str, Any]:
    with session_scope() as s:
        c = s.get(Connection, name)
        if c is None:
            raise NotFound(f"connection '{name}' not found")
        return public_view(c)


def resolve(name_or_spec: Any) -> dict[str, Any]:
    """Full connection spec {name, type, values} with secrets decrypted and templates rendered.

    Accepts a saved connection name or an inline spec {"type": ..., "values": {...}} (UI 'test before save')."""
    if isinstance(name_or_spec, dict):
        t = name_or_spec.get("type")
        cfg, sec = _split(t, name_or_spec.get("values") or {})
        base_name = name_or_spec.get("name")
        if base_name:  # editing an existing connection: masked secrets fall back to stored ones
            try:
                with session_scope() as s:
                    c = s.get(Connection, base_name)
                    if c is not None and c.type == t:
                        sec = {**decrypt(c.secrets_enc), **sec}
            except Exception:
                pass
        values = {**cfg, **sec}
        name = base_name or "inline"
    else:
        with session_scope() as s:
            c = s.get(Connection, name_or_spec)
            if c is None:
                raise NotFound(f"connection '{name_or_spec}' not found")
            t, name, values = c.type, c.name, {**(c.config or {}), **decrypt(c.secrets_enc)}
    values = {k: (render(v, {}) if isinstance(v, str) else v) for k, v in values.items()}  # {{ secret('X') }} support
    return {"name": name, "type": t, "values": values}


def record_test(name: str, ok: bool, message: str) -> None:
    with session_scope() as s:
        c = s.get(Connection, name)
        if c is not None:
            c.last_test_ok, c.last_test_at, c.last_test_message = ok, utcnow(), message[:2000]
