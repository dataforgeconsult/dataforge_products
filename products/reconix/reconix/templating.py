"""Templating engine: query formatting, date formatting, concatenation and variable formatting.

Every string in a recon config is a Jinja2 template rendered against the run context:

    built-ins   : recon_id, run_id, attempt, run_ts, today_date ...
    parameters  : config `parameters` overridden by runtime params
    variables   : config `variables`, resolved in order (later variables may reference earlier ones)

Examples
    "{{ run_date | date_format('yyyyMMdd') }}"
    "{{ today() | date_add(-1) | date_format('dd-MMM-yyyy') | upper }}"
    "{{ concat('STL', '_', run_date | date_format('yyMMdd'), '_', region) }}"
    "{{ ['A','B'] | sql_in }}"                    -> ('A', 'B')
    "{{ secret('CORE_DB_PASSWORD') }}"            -> from env or mounted secret file
    "{{ month_start(run_date) | date_format('yyyy-MM-dd') }}"
"""
from __future__ import annotations

import calendar
import os
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Optional

from jinja2 import StrictUndefined, TemplateError, Undefined
from jinja2.sandbox import SandboxedEnvironment

SECRET_DIRS = [os.environ.get("RECONIX_SECRETS_DIR", "/var/run/secrets/reconix"), "/run/secrets"]

# Java (Spark/SimpleDateFormat) -> strftime token mapping, longest tokens first.
_JAVA_TOKENS = [
    ("yyyy", "%Y"), ("YYYY", "%Y"), ("yy", "%y"), ("MMMM", "%B"), ("MMM", "%b"), ("MM", "%m"),
    ("dd", "%d"), ("EEEE", "%A"), ("EEE", "%a"), ("HH", "%H"), ("hh", "%I"), ("mm", "%M"),
    ("ss", "%S"), ("SSSSSS", "%f"), ("SSS", "%MS3"), ("a", "%p"), ("DDD", "%j"), ("Z", "%z"),
    ("M", "%-m"), ("d", "%-d"), ("H", "%-H"),
]


class TemplateRenderError(ValueError):
    pass


def java_to_strftime(fmt: str) -> str:
    if "%" in fmt:
        return fmt  # already strftime
    out, i = [], 0
    while i < len(fmt):
        if fmt[i] == "'":  # quoted literal
            j = fmt.find("'", i + 1)
            j = len(fmt) if j == -1 else j
            out.append(fmt[i + 1:j])
            i = j + 1
            continue
        for tok, rep in _JAVA_TOKENS:
            if fmt.startswith(tok, i):
                out.append(rep)
                i += len(tok)
                break
        else:
            out.append(fmt[i])
            i += 1
    return "".join(out)


def _strftime(d: date, fmt: str) -> str:
    py = java_to_strftime(fmt)
    if "%MS3" in py:
        ms = f"{getattr(d, 'microsecond', 0) // 1000:03d}"
        py = py.replace("%MS3", ms)
    # portable handling of non-padded tokens
    for tok, attr in (("%-m", "month"), ("%-d", "day"), ("%-H", "hour")):
        if tok in py:
            py = py.replace(tok, str(getattr(d, attr, 0)))
    return d.strftime(py)


_ISO_FORMATS = ["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y%m%d", "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S.%f", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"]


def to_datetime(value: Any, fmt: Optional[str] = None) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if value is None:
        raise TemplateRenderError("cannot convert None to date")
    s = str(value).strip()
    if fmt:
        return datetime.strptime(s, java_to_strftime(fmt))
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        pass
    for f in _ISO_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    raise TemplateRenderError(f"cannot parse date '{s}' (pass an explicit input format)")


def to_date(value: Any, fmt: Optional[str] = None) -> date:
    return to_datetime(value, fmt).date()


# ---------------------------------------------------------------- filters
def f_date_format(value: Any, fmt: str = "yyyy-MM-dd", input_format: Optional[str] = None) -> str:
    return _strftime(to_datetime(value, input_format) if not isinstance(value, (date, datetime)) else value, fmt)


def f_date_add(value: Any, days: int = 0, hours: int = 0, minutes: int = 0):
    is_dt = isinstance(value, datetime) or (hours or minutes)
    d = to_datetime(value) + timedelta(days=days, hours=hours, minutes=minutes)
    return d if is_dt else d.date()


def f_add_months(value: Any, months: int):
    d = to_datetime(value)
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    out = d.replace(year=y, month=m, day=day)
    return out if isinstance(value, datetime) else out.date()


def f_month_start(value: Any) -> date:
    return to_date(value).replace(day=1)


def f_month_end(value: Any) -> date:
    d = to_date(value)
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def f_week_start(value: Any, first_day: int = 0) -> date:
    d = to_date(value)
    return d - timedelta(days=(d.weekday() - first_day) % 7)


def f_concat(*parts: Any, sep: str = "") -> str:
    flat: list[str] = []
    for p in parts:
        if isinstance(p, (list, tuple)):
            flat.extend("" if x is None else str(x) for x in p)
        else:
            flat.append("" if p is None else str(p))
    return sep.join(flat)


def f_sql_quote(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def f_sql_in(values: Any) -> str:
    if isinstance(values, str):
        values = [v.strip() for v in values.split(",") if v.strip()]
    return "(" + ", ".join(f_sql_quote(v) for v in values) + ")"


def f_lpad(value: Any, width: int, char: str = "0") -> str:
    return str(value).rjust(width, char)


def f_rpad(value: Any, width: int, char: str = " ") -> str:
    return str(value).ljust(width, char)


def f_number_format(value: Any, decimals: int = 2, thousands: bool = True) -> str:
    return f"{float(value):,.{decimals}f}" if thousands else f"{float(value):.{decimals}f}"


def f_substr(value: Any, start: int, length: Optional[int] = None) -> str:
    s = str(value)
    return s[start:] if length is None else s[start:start + length]


def f_regex_replace(value: Any, pattern: str, repl: str) -> str:
    return re.sub(pattern, repl, str(value))


def f_split(value: Any, sep: str = ",") -> list[str]:
    return [x.strip() for x in str(value).split(sep)]


def g_env(name: str, default: Optional[str] = None) -> str:
    val = os.environ.get(name, default)
    if val is None:
        raise TemplateRenderError(f"environment variable '{name}' is not set")
    return val


def g_secret(name: str, default: Optional[str] = None) -> str:
    """Resolve a secret from env var or from a mounted file (Kubernetes / Docker secrets)."""
    if name in os.environ:
        return os.environ[name]
    for d in SECRET_DIRS:
        p = Path(d) / name
        if p.is_file():
            return p.read_text().strip()
    if default is not None:
        return default
    raise TemplateRenderError(f"secret '{name}' not found in env or {SECRET_DIRS}")


FILTERS = {
    "date_format": f_date_format, "date_add": f_date_add, "add_months": f_add_months,
    "month_start": f_month_start, "month_end": f_month_end, "week_start": f_week_start,
    "to_date": to_date, "to_datetime": to_datetime, "concat": f_concat, "sql_quote": f_sql_quote,
    "sql_in": f_sql_in, "lpad": f_lpad, "rpad": f_rpad, "number_format": f_number_format,
    "substr": f_substr, "regex_replace": f_regex_replace, "split": f_split,
}

GLOBALS = {
    "today": lambda: date.today(), "now": lambda: datetime.now(),
    "yesterday": lambda: date.today() - timedelta(days=1), "env": g_env, "secret": g_secret,
    "uuid": lambda: uuid.uuid4().hex, "concat": f_concat, "to_date": to_date, "to_datetime": to_datetime,
    "date_add": f_date_add, "add_months": f_add_months, "month_start": f_month_start,
    "month_end": f_month_end, "week_start": f_week_start, "date_format": f_date_format,
    "sql_in": f_sql_in, "sql_quote": f_sql_quote, "lpad": f_lpad,
}


def make_env() -> SandboxedEnvironment:
    env = SandboxedEnvironment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)
    env.filters.update(FILTERS)
    env.globals.update(GLOBALS)
    return env


_ENV = make_env()


def render(template: Any, context: Mapping[str, Any]) -> Any:
    if not isinstance(template, str) or ("{{" not in template and "{%" not in template):
        return template
    try:
        return _ENV.from_string(template).render(**context)
    except TemplateError as e:
        raise TemplateRenderError(f"template error in '{template[:120]}': {e}") from e


def render_native(template: Any, context: Mapping[str, Any]) -> Any:
    """Render; if the template is a single expression, return the native python value (date, list...)."""
    if isinstance(template, str):
        m = re.fullmatch(r"\s*\{\{(.+?)\}\}\s*", template, flags=re.S)
        if m and "{{" not in m.group(1):
            try:
                val = _ENV.compile_expression(m.group(1).strip(), undefined_to_none=False)(**context)
                if isinstance(val, Undefined):
                    str(val)  # StrictUndefined raises UndefinedError here
                return val
            except TemplateError as e:
                raise TemplateRenderError(f"template error in '{template[:120]}': {e}") from e
    return render(template, context)


def deep_render(obj: Any, context: Mapping[str, Any], skip_keys: tuple[str, ...] = ()) -> Any:
    if isinstance(obj, str):
        return render(obj, context)
    if isinstance(obj, list):
        return [deep_render(x, context, skip_keys) for x in obj]
    if isinstance(obj, dict):
        return {k: (v if k in skip_keys else deep_render(v, context, skip_keys)) for k, v in obj.items()}
    return obj


def _coerce(value: Any, spec: dict[str, Any]) -> Any:
    typ, fmt, in_fmt = spec.get("type", "string"), spec.get("format"), spec.get("input_format")
    if typ in ("date", "datetime"):
        dt = to_datetime(value, in_fmt) if not isinstance(value, (date, datetime)) else value
        if typ == "date" and isinstance(dt, datetime):
            dt = dt.date()
        return _strftime(dt, fmt) if fmt else dt
    if typ == "int":
        return int(value)
    if typ == "float":
        return float(value)
    if typ == "bool":
        return str(value).lower() in ("1", "true", "yes", "y")
    if typ == "list":
        return value if isinstance(value, list) else f_split(value)
    return value if fmt is None else _strftime(to_datetime(value, in_fmt), fmt)


def resolve_variables(variables: Mapping[str, Any], base_context: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve variables in declaration order; supports forward references with multiple passes."""
    ctx = dict(base_context)
    pending = dict(variables)
    resolved: dict[str, Any] = {}
    for _ in range(len(pending) + 1):
        progress = False
        errors: dict[str, str] = {}
        for name, raw in list(pending.items()):
            spec = raw if isinstance(raw, dict) else (raw.model_dump() if hasattr(raw, "model_dump") else {"value": raw})
            try:
                val = render_native(spec["value"], ctx)
                val = _coerce(val, spec)
            except (TemplateRenderError, ValueError) as e:
                errors[name] = str(e)
                continue
            ctx[name] = resolved[name] = val
            pending.pop(name)
            progress = True
        if not pending:
            return resolved
        if not progress:
            raise TemplateRenderError(f"could not resolve variables: {errors}")
    return resolved


def jsonable(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


def encode_context(v: Any) -> Any:
    """Type-preserving JSON encoding so a resumed run sees exactly the same variable values."""
    if isinstance(v, datetime):
        return {"$datetime": v.isoformat()}
    if isinstance(v, date):
        return {"$date": v.isoformat()}
    if isinstance(v, dict):
        return {k: encode_context(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [encode_context(x) for x in v]
    return v


def decode_context(v: Any) -> Any:
    if isinstance(v, dict):
        if set(v) == {"$datetime"}:
            return datetime.fromisoformat(v["$datetime"])
        if set(v) == {"$date"}:
            return date.fromisoformat(v["$date"])
        return {k: decode_context(x) for k, x in v.items()}
    if isinstance(v, list):
        return [decode_context(x) for x in v]
    return v


SENSITIVE = re.compile(r"(pass(word)?|secret|token|api[_-]?key|credential|private)", re.I)


def mask(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("****" if SENSITIVE.search(str(k)) and v else mask(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask(x) for x in obj]
    return obj
