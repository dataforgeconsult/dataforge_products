"""Bank statements -> transaction rows.

Reads statements as banks send them and returns one row per transaction in a fixed shape, so a statement can be
reconciled against any other source like a table:

    account, currency, txn_date, value_date, description, reference, debit, credit, amount (credit +, debit -),
    direction (CR/DR), balance, statement_file, line_no, raw

Formats
    pdf      text PDFs (scanned images need OCR first). Lines that start with a date are transactions; the trailing
             numbers are amount and balance. When a balance is present the sign comes from the change in balance,
             which is reliable across layouts; otherwise from DR/CR markers, minus signs or debit/credit columns.
             Wrapped description lines are joined to the transaction above.
    docx     tables are read like a spreadsheet (header row detected); paragraphs fall back to the PDF line reader
    csv/xlsx header names are recognised in many spellings (Narration, Details, Particulars, Withdrawals, Lodgements ...)
    mt940    SWIFT MT940 (:61: and :86:)
    camt053  ISO 20022 camt.053 XML (Ntry)
    ofx      OFX / QFX (STMTTRN)

For an unusual layout set `line_pattern`, a regex with named groups (date, description, amount, debit, credit,
balance, reference, value_date).

Filters (date range, credit/debit, amount range, include/exclude words or regexes, fuzzy search) are applied while
reading, so only the lines you want reach Spark.
"""
from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

from . import fuzzy

COLUMNS = ["account", "currency", "txn_date", "value_date", "description", "reference", "debit", "credit", "amount",
           "direction", "balance", "statement_file", "line_no", "raw"]
SPARK_SCHEMA = ("account STRING, currency STRING, txn_date DATE, value_date DATE, description STRING, reference STRING, "
                "debit DECIMAL(20,2), credit DECIMAL(20,2), amount DECIMAL(20,2), direction STRING, balance DECIMAL(20,2), "
                "statement_file STRING, line_no INT, raw STRING")
EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".csv": "csv", ".txt": "auto", ".xlsx": "xlsx", ".xlsm": "xlsx",
              ".sta": "mt940", ".mt940": "mt940", ".940": "mt940", ".xml": "camt053", ".ofx": "ofx", ".qfx": "ofx"}


class StatementError(ValueError):
    pass


@dataclass
class Txn:
    txn_date: Optional[date]
    description: str = ""
    debit: Optional[Decimal] = None
    credit: Optional[Decimal] = None
    balance: Optional[Decimal] = None
    value_date: Optional[date] = None
    reference: Optional[str] = None
    account: Optional[str] = None
    currency: Optional[str] = None
    line_no: int = 0
    raw: str = ""
    statement_file: Optional[str] = None
    _sign_known: bool = field(default=False, repr=False)

    @property
    def amount(self) -> Optional[Decimal]:
        if self.credit is not None:
            return self.credit
        if self.debit is not None:
            return -self.debit
        return None

    def row(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("_sign_known", None)
        amt = self.amount
        d["amount"] = amt
        d["direction"] = None if amt is None else ("CR" if amt >= 0 else "DR")
        d["description"] = re.sub(r"\s+", " ", self.description or "").strip()
        return {k: d.get(k) for k in COLUMNS}


# ------------------------------------------------------------------------------------------------ values
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|" \
         "september|october|november|december"
DATE_RE = re.compile(
    rf"(?<![\d])(\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|"
    rf"\d{{1,2}}[ -/]?(?:{MONTHS})[a-z]*[ ,-/]?\d{{2,4}}|(?:{MONTHS})[a-z]* \d{{1,2}},? \d{{4}})(?![\d])", re.I)
AMOUNT_RE = re.compile(r"(?<![\w.])\(?-?(?:[A-Z]{3}|₦|N|\$|£|€)?\s?-?\d{1,3}(?:[,\s]\d{3})*(?:\.\d{1,2})?\)?(?:\s?(?:CR|DR|Cr|Dr|C|D))?(?![\w])"
                       r"|(?<![\w.])-?\d+\.\d{2}(?:\s?(?:CR|DR|Cr|Dr))?(?![\w])")
REF_RE = re.compile(r"(?:REF(?:ERENCE)?|RRN|STAN|SESSION(?: ?ID)?|TXN ?ID|TRAN(?:SACTION)? ?ID|CHQ|CHEQUE)[:#\s/.-]*([A-Z0-9-]{4,})"
                    r"|(?<![\d])(\d{10,30})(?![\d])", re.I)
BASE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y", "%d %b %Y", "%d %b %y",
                "%d-%b-%Y", "%d-%b-%y", "%d/%b/%Y", "%d%b%Y", "%d%b%y", "%d %B %Y", "%d-%B-%Y", "%b %d %Y", "%b %d, %Y",
                "%B %d, %Y", "%B %d %Y", "%Y%m%d", "%y%m%d", "%Y/%m/%d"]
MONTH_FIRST = ["%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y"]


def parse_date(text: Any, formats: Iterable[str] = (), day_first: bool = True) -> Optional[date]:
    if text is None or text == "":
        return None
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text
    t = re.sub(r"\s+", " ", str(text).strip()).replace("Sept", "Sep").replace("sept", "sep")
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    fmts = list(formats) + (BASE_FORMATS + MONTH_FIRST if day_first else MONTH_FIRST + BASE_FORMATS)
    for f in fmts:
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(t[:19]).date()
    except ValueError:
        return None


def parse_amount(text: Any) -> tuple[Optional[Decimal], Optional[str]]:
    """'1,234.50 CR' -> (Decimal('1234.50'), 'CR'); '(500.00)' -> (Decimal('-500.00'), None)."""
    if text is None:
        return None, None
    if isinstance(text, (int, float, Decimal)):
        return Decimal(str(text)), None
    t = str(text).strip()
    if not t or t in ("-", "--", "—"):
        return None, None
    marker = None
    m = re.search(r"\b(CR|DR|Cr|Dr|C|D)\s*$", t)
    if m:
        marker = "CR" if m.group(1).upper().startswith("C") else "DR"
        t = t[:m.start()]
    neg = t.startswith("(") and t.endswith(")") or t.strip().startswith("-") or t.strip().endswith("-")
    digits = re.sub(r"[^\d.]", "", t)
    if not digits or digits == ".":
        return None, marker
    try:
        v = Decimal(digits)
    except InvalidOperation:
        return None, marker
    return (-v if neg else v), marker


def find_reference(text: str) -> Optional[str]:
    m = REF_RE.search(text or "")
    if not m:
        return None
    return (m.group(1) or m.group(2)).strip()


# ------------------------------------------------------------------------------------------------ text layouts
SKIP_DEFAULT = [r"opening balance", r"closing balance", r"balance (b/f|c/f|brought|carried)", r"^\s*page \d+",
                r"total (debits?|credits?|withdrawals|deposits|lodgements)", r"statement (of account|period)",
                r"^\s*(date|trans(action)? date|posting date)\b.*\b(balance|amount|description|narration)"]
OPENING_RE = re.compile(r"(opening|brought forward|b/f|previous) balance.*?(-?[\d,]+\.\d{2})", re.I)


def parse_text_lines(lines: list[str], opts: Any, file_name: str = "") -> list[Txn]:
    pattern = re.compile(opts.line_pattern, re.I) if getattr(opts, "line_pattern", None) else None
    skips = [re.compile(p, re.I) for p in SKIP_DEFAULT + list(getattr(opts, "skip_patterns", []) or [])]
    fmts, day_first = getattr(opts, "date_formats", []) or [], getattr(opts, "day_first", True)
    out: list[Txn] = []
    prev_balance: Optional[Decimal] = None
    for i, raw in enumerate(lines, 1):
        line = raw.rstrip()
        if not line.strip():
            continue
        mo = OPENING_RE.search(line)
        if mo and prev_balance is None and not out:
            prev_balance, _ = parse_amount(mo.group(2))
            continue
        if any(s.search(line) for s in skips):
            continue
        if pattern:
            m = pattern.search(line)
            if not m:
                if out and line.strip():
                    out[-1].description += " " + line.strip()
                continue
            g = {k: v for k, v in m.groupdict().items() if v is not None}
            t = Txn(parse_date(g.get("date"), fmts, day_first), g.get("description", ""), line_no=i, raw=line,
                    statement_file=file_name, value_date=parse_date(g.get("value_date"), fmts, day_first),
                    reference=g.get("reference"))
            if "debit" in g:
                t.debit = abs(parse_amount(g["debit"])[0] or 0) or None
            if "credit" in g:
                t.credit = abs(parse_amount(g["credit"])[0] or 0) or None
            if "balance" in g:
                t.balance = parse_amount(g["balance"])[0]
            if "amount" in g and t.debit is None and t.credit is None:
                v, mk = parse_amount(g["amount"])
                if v is not None:
                    if mk == "DR" or v < 0:
                        t.debit = abs(v)
                    else:
                        t.credit = abs(v)
            out.append(t)
            continue
        m = DATE_RE.match(line.strip())
        if not m:  # continuation of the previous description
            if out and not AMOUNT_RE.fullmatch(line.strip()):
                out[-1].description += " " + line.strip()
            continue
        d1 = parse_date(m.group(1), fmts, day_first)
        if d1 is None:
            continue
        rest = line.strip()[m.end():]
        vd = None
        m2 = DATE_RE.match(rest.strip())
        if m2:
            vd = parse_date(m2.group(1), fmts, day_first)
            rest = rest.strip()[m2.end():]
        # trailing amounts
        amounts: list[tuple[Decimal, Optional[str], int]] = []
        for am in AMOUNT_RE.finditer(rest):
            v, mk = parse_amount(am.group(0))
            if v is not None and ("." in am.group(0) or "," in am.group(0)):
                amounts.append((v, mk, am.start()))
        if not amounts:
            continue
        cut = amounts[0][2]
        # keep only the trailing run of amounts (numbers inside the narration such as references stay in it)
        tail = []
        for v, mk, pos in reversed(amounts):
            tail.insert(0, (v, mk, pos))
            if len(tail) == 3:
                break
        cut = tail[0][2]
        desc = rest[:cut].strip(" -|")
        ref = None
        parts = desc.rsplit(None, 1)
        # a reference column printed just before the amounts (long code with a digit) is split off the narration
        if len(parts) == 2 and re.fullmatch(r"[A-Z0-9/-]{5,}", parts[1]) and re.search(r"\d", parts[1]) \
                and re.search(r"\s{2,}", rest[:cut].rstrip()):
            desc, ref = parts[0].rstrip(), parts[1]
        t = Txn(d1, desc, value_date=vd, line_no=i, raw=line, statement_file=file_name, reference=ref)
        if len(tail) >= 2:
            t.balance = tail[-1][0]
            amt, mk = tail[-2][0], tail[-2][1]
            if len(tail) == 3:  # debit column, credit column, balance: one of the first two is the amount
                a, b = tail[0][0], tail[1][0]
                if prev_balance is not None:
                    delta = t.balance - prev_balance
                    amt = b if abs(abs(delta) - abs(b)) <= abs(abs(delta) - abs(a)) else a
                else:
                    amt = b
            if prev_balance is not None and t.balance is not None:
                delta = t.balance - prev_balance
                if abs(abs(delta) - abs(amt)) <= Decimal("0.01"):
                    if delta >= 0:
                        t.credit = abs(amt)
                    else:
                        t.debit = abs(amt)
                    t._sign_known = True
            if not t._sign_known:
                if mk == "DR" or amt < 0:
                    t.debit = abs(amt)
                elif mk == "CR":
                    t.credit = abs(amt)
                else:
                    t.debit = abs(amt) if re.search(r"\b(dr|debit|withdrawal|charge|fee|pos|atm|purchase)\b", desc, re.I) \
                        else None
                    if t.debit is None:
                        t.credit = abs(amt)
            prev_balance = t.balance
        else:
            v, mk = tail[0][0], tail[0][1]
            if mk == "DR" or v < 0:
                t.debit = abs(v)
            else:
                t.credit = abs(v)
        out.append(t)
    for t in out:
        if not t.reference:
            t.reference = find_reference(t.description)
    return out


# ------------------------------------------------------------------------------------------------ tabular layouts
HEADERS = {
    "txn_date": ["transaction date", "trans date", "txn date", "posting date", "post date", "booking date", "tran date",
                 "date", "trans. date", "entry date"],
    "value_date": ["value date", "val date", "value dt", "effective date"],
    "description": ["description", "narration", "narrative", "details", "particulars", "remarks", "transaction details",
                    "memo", "payee", "transaction description", "beneficiary", "remark"],
    "reference": ["reference", "ref", "ref no", "reference no", "reference number", "cheque no", "chq no", "transaction id",
                  "txn id", "rrn", "session id", "document no", "instrument no"],
    "debit": ["debit", "debits", "withdrawal", "withdrawals", "dr", "debit amount", "money out", "paid out", "payments"],
    "credit": ["credit", "credits", "deposit", "deposits", "lodgement", "lodgements", "lodgment", "cr", "credit amount",
               "money in", "paid in", "receipts"],
    "amount": ["amount", "transaction amount", "txn amount", "value", "amt"],
    "balance": ["balance", "running balance", "closing balance", "available balance", "ledger balance", "bal"],
    "direction": ["dr/cr", "cr/dr", "type", "debit/credit", "d/c", "transaction type"],
    "account": ["account", "account number", "account no", "acct no"],
    "currency": ["currency", "ccy", "curr"],
}


def _norm_h(h: Any) -> str:
    return re.sub(r"[^a-z/ ]", "", str(h or "").lower().replace("_", " ").replace(".", " ")).strip()


def map_headers(header: list[Any]) -> dict[str, int]:
    found: dict[str, int] = {}
    normed = [_norm_h(h) for h in header]
    for field_, names in HEADERS.items():
        for i, h in enumerate(normed):
            if i in found.values():
                continue
            if h in names:
                found.setdefault(field_, i)
                break
    for field_, names in HEADERS.items():  # second pass: contains
        if field_ in found:
            continue
        for i, h in enumerate(normed):
            if i not in found.values() and h and any(n in h for n in names if len(n) > 3):
                found[field_] = i
                break
    return found


def _find_header(rows: list[list[Any]]) -> tuple[int, dict[str, int]]:
    for i, r in enumerate(rows[:40]):
        m = map_headers(r)
        if "txn_date" in m and ("amount" in m or "debit" in m or "credit" in m):
            return i, m
    raise StatementError("no header row with a date and an amount (or debit/credit) column was found")


def parse_table(rows: list[list[Any]], opts: Any, file_name: str = "") -> list[Txn]:
    hi, m = _find_header(rows)
    fmts, day_first = getattr(opts, "date_formats", []) or [], getattr(opts, "day_first", True)
    out: list[Txn] = []
    for n, r in enumerate(rows[hi + 1:], hi + 2):
        def g(k):
            i = m.get(k)
            return r[i] if i is not None and i < len(r) else None

        d = parse_date(g("txn_date"), fmts, day_first)
        if d is None:
            desc = g("description")
            if out and desc and not any(g(k) for k in ("debit", "credit", "amount")):
                out[-1].description += " " + str(desc)
            continue
        t = Txn(d, str(g("description") or ""), value_date=parse_date(g("value_date"), fmts, day_first),
                reference=(str(g("reference")).strip() or None) if g("reference") not in (None, "") else None,
                account=str(g("account")) if g("account") else None, currency=str(g("currency")) if g("currency") else None,
                line_no=n, raw=" | ".join("" if c is None else str(c) for c in r), statement_file=file_name)
        dv, _ = parse_amount(g("debit"))
        cv, _ = parse_amount(g("credit"))
        if dv:
            t.debit = abs(dv)
        if cv:
            t.credit = abs(cv)
        if t.debit is None and t.credit is None:
            av, mk = parse_amount(g("amount"))
            dirn = str(g("direction") or "").strip().upper()
            if av is not None:
                if mk == "DR" or av < 0 or dirn.startswith("D"):
                    t.debit = abs(av)
                else:
                    t.credit = abs(av)
        t.balance = parse_amount(g("balance"))[0]
        if not t.reference:
            t.reference = find_reference(t.description)
        out.append(t)
    return out


# ------------------------------------------------------------------------------------------------ file formats
def _pages(spec: Optional[str], n: int) -> list[int]:
    if not spec:
        return list(range(n))
    out = []
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        lo, hi = int(a), int(b or a)
        out += [p - 1 for p in range(lo, hi + 1) if 0 < p <= n]
    return out


def read_pdf(data: bytes, opts: Any, name: str) -> list[Txn]:
    from pypdf import PdfReader

    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted:
        if not r.decrypt(getattr(opts, "password", None) or ""):
            raise StatementError(f"{name}: the PDF is password-protected; set statement.password")
    lines: list[str] = []
    for p in _pages(getattr(opts, "pages", None), len(r.pages)):
        try:
            text = r.pages[p].extract_text(extraction_mode="layout") or ""
        except TypeError:
            text = r.pages[p].extract_text() or ""
        lines += text.splitlines()
    if not any(l.strip() for l in lines):
        raise StatementError(f"{name}: no text in the PDF (a scanned image?). Run it through OCR first.")
    rows = parse_text_lines(lines, opts, name)
    if not rows:
        raise StatementError(f"{name}: no transaction lines were recognised; set statement.line_pattern for this layout")
    return rows


def read_docx(data: bytes, opts: Any, name: str) -> list[Txn]:
    import docx

    d = docx.Document(io.BytesIO(data))
    rows: list[list[Any]] = []
    for tbl in d.tables:
        for row in tbl.rows:
            rows.append([c.text.strip() for c in row.cells])
    if rows:
        try:
            return parse_table(rows, opts, name)
        except StatementError:
            pass
    return parse_text_lines([p.text for p in d.paragraphs], opts, name)


def read_csv_bytes(data: bytes, opts: Any, name: str) -> list[Txn]:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    try:
        return parse_table(rows, opts, name)
    except StatementError:
        return parse_text_lines(text.splitlines(), opts, name)


def read_xlsx(data: bytes, opts: Any, name: str) -> list[Txn]:
    try:
        import openpyxl
    except ModuleNotFoundError as e:
        raise StatementError("reading Excel statements needs the openpyxl package on the Spark driver") from e
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[opts.sheet] if getattr(opts, "sheet", None) else wb.worksheets[0]
    return parse_table([list(r) for r in ws.iter_rows(values_only=True)], opts, name)


def read_mt940(data: bytes, opts: Any, name: str) -> list[Txn]:
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    acct = re.search(r":25:([^\n]+)", text)
    ccy = re.search(r":60[FM]:[CD]\d{6}([A-Z]{3})", text)
    out: list[Txn] = []
    for n, m in enumerate(re.finditer(r":61:([^\n]+)((?:\n(?!:6[12]:|:86:|:62|-})[^\n]*)*)(?:\n:86:((?:[^\n]|\n(?!:))*))?", text), 1):
        line = m.group(1)
        f = re.match(r"(\d{6})(\d{4})?(R?[CD])([A-Z])?([\d,]+)(\w{4})?([^/\n]*)(?://(\S+))?", line)
        if not f:
            continue
        vd = datetime.strptime(f.group(1), "%y%m%d").date()
        bd = vd
        if f.group(2):
            try:
                bd = date(vd.year, int(f.group(2)[:2]), int(f.group(2)[2:]))
            except ValueError:
                pass
        amt = Decimal(f.group(5).replace(",", "."))
        desc = re.sub(r"\s+", " ", (m.group(3) or "")).strip()
        t = Txn(bd, desc, value_date=vd, reference=(f.group(7) or "").strip() or f.group(8),
                account=acct.group(1).strip() if acct else None, currency=ccy.group(1) if ccy else None,
                line_no=n, raw=m.group(0)[:500], statement_file=name)
        if f.group(3).endswith("D") != f.group(3).startswith("R"):
            t.debit = amt
        else:
            t.credit = amt
        if not t.reference or t.reference.upper() == "NONREF":
            t.reference = find_reference(desc)
        out.append(t)
    return out


def read_camt(data: bytes, opts: Any, name: str) -> list[Txn]:
    root = ET.fromstring(data)
    ns = {"c": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
    p = "c:" if ns else ""

    def tx(el, path):
        x = el.find(path.replace("/", "/" + p).replace(p + p, p) if ns else path, ns)
        return x.text.strip() if x is not None and x.text else None

    out: list[Txn] = []
    for stmt in root.iter(("{%s}" % ns["c"] if ns else "") + "Stmt"):
        acct = tx(stmt, f"{p}Acct/{p}Id/{p}IBAN") or tx(stmt, f"{p}Acct/{p}Id/{p}Othr/{p}Id")
        for n, e in enumerate(stmt.findall(f"{p}Ntry", ns), 1):
            amt_el = e.find(f"{p}Amt", ns)
            amt = Decimal(amt_el.text) if amt_el is not None else None
            desc = " ".join(x.text.strip() for x in e.iter() if x.tag.endswith(("Ustrd", "AddtlNtryInf", "Nm")) and x.text)
            t = Txn(parse_date(tx(e, f"{p}BookgDt/{p}Dt") or tx(e, f"{p}BookgDt/{p}DtTm")), desc,
                    value_date=parse_date(tx(e, f"{p}ValDt/{p}Dt") or tx(e, f"{p}ValDt/{p}DtTm")),
                    reference=tx(e, f"{p}AcctSvcrRef") or tx(e, f"{p}NtryDtls/{p}TxDtls/{p}Refs/{p}EndToEndId"),
                    account=acct, currency=amt_el.get("Ccy") if amt_el is not None else None, line_no=n,
                    raw=ET.tostring(e, encoding="unicode")[:500], statement_file=name)
            if tx(e, f"{p}CdtDbtInd") == "DBIT":
                t.debit = amt
            else:
                t.credit = amt
            out.append(t)
    return out


def read_ofx(data: bytes, opts: Any, name: str) -> list[Txn]:
    text = data.decode("utf-8", errors="replace")
    acct = re.search(r"<ACCTID>([^<\r\n]+)", text)
    ccy = re.search(r"<CURDEF>([^<\r\n]+)", text)
    out = []
    for n, blk in enumerate(re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", text, re.S), 1):
        def g(tag):
            m = re.search(rf"<{tag}>([^<\r\n]+)", blk)
            return m.group(1).strip() if m else None

        amt = Decimal(g("TRNAMT") or "0")
        desc = " ".join(x for x in (g("NAME"), g("MEMO")) if x)
        t = Txn(parse_date((g("DTPOSTED") or "")[:8], ["%Y%m%d"]), desc, reference=g("FITID") or g("CHECKNUM"),
                account=acct.group(1).strip() if acct else None, currency=ccy.group(1).strip() if ccy else None,
                line_no=n, raw=blk.strip()[:500], statement_file=name)
        if amt < 0:
            t.debit = -amt
        else:
            t.credit = amt
        out.append(t)
    return out


READERS = {"pdf": read_pdf, "docx": read_docx, "csv": read_csv_bytes, "xlsx": read_xlsx, "mt940": read_mt940,
           "camt053": read_camt, "ofx": read_ofx}


def detect_format(name: str, data: bytes, fmt: str = "auto") -> str:
    if fmt and fmt != "auto":
        return fmt
    head = data[:2048]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "xlsx" if name.lower().endswith((".xlsx", ".xlsm")) or b"xl/" in data[:4000] else "docx"
    if b"OFXHEADER" in head or b"<OFX>" in head.upper():
        return "ofx"
    if b"camt.053" in head or b"<BkToCstmrStmt" in head:
        return "camt053"
    if b":20:" in head and (b":61:" in data[:20000] or b":60F:" in data[:20000]):
        return "mt940"
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    f = EXTENSIONS.get(ext, "csv")
    return "csv" if f == "auto" else f


def parse_statement(data: bytes, name: str, opts: Any) -> list[Txn]:
    fmt = detect_format(name, data, getattr(opts, "format", "auto"))
    rows = READERS[fmt](data, opts, name)
    if not rows and fmt in ("pdf", "docx", "csv", "xlsx"):
        raise StatementError(f"{name}: no transactions were recognised. Check the format, or set statement.line_pattern "
                             "for this layout")
    for t in rows:
        if not t.account and getattr(opts, "account", None):
            t.account = opts.account
        if not t.currency and getattr(opts, "currency", None):
            t.currency = opts.currency
    return rows


# ------------------------------------------------------------------------------------------------ filters
def _contains(text: str, pat: str) -> bool:
    if pat.startswith("re:"):
        return re.search(pat[3:], text, re.I) is not None
    return pat.lower() in text.lower()


def search_score(query: str, t: "Txn") -> float:
    """How well a statement line answers a fuzzy search: words in any order, typos and abbreviations allowed.
    A single-word query also matches inside longer words; an exact reference scores 1."""
    q = query.strip()
    if t.reference and q.lower() == t.reference.lower():
        return 1.0
    sc = fuzzy.score(q, t.description, "token_set")
    if len(q.split()) == 1:
        sc = max(sc, fuzzy.score(q, t.description, "partial"))
    return sc


def apply_filters(rows: list[Txn], opts: Any) -> list[tuple[Txn, Optional[float]]]:
    """Keep the lines that pass every filter. Returns (txn, fuzzy score or None)."""
    dfrom = parse_date(opts.date_from) if getattr(opts, "date_from", None) else None
    dto = parse_date(opts.date_to) if getattr(opts, "date_to", None) else None
    out = []
    for t in rows:
        amt = t.amount
        if dfrom and (t.txn_date is None or t.txn_date < dfrom):
            continue
        if dto and (t.txn_date is None or t.txn_date > dto):
            continue
        if opts.direction == "credit" and not (amt is not None and amt >= 0):
            continue
        if opts.direction == "debit" and not (amt is not None and amt < 0):
            continue
        if opts.min_amount is not None and (amt is None or abs(amt) < Decimal(str(opts.min_amount))):
            continue
        if opts.max_amount is not None and (amt is None or abs(amt) > Decimal(str(opts.max_amount))):
            continue
        text = f"{t.description} {t.reference or ''}"
        if opts.include and not any(_contains(text, p) for p in opts.include):
            continue
        if opts.exclude and any(_contains(text, p) for p in opts.exclude):
            continue
        sc = None
        if getattr(opts, "search", None):
            sc = search_score(opts.search, t)
            if sc < opts.search_threshold:
                continue
        out.append((t, sc))
    if getattr(opts, "search", None):
        out.sort(key=lambda x: -(x[1] or 0))
    return out


def read_statements(files: list[tuple[str, bytes]], opts: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse and filter several statement files. Returns rows and a reading summary."""
    rows, summary = [], {"files": [], "read": 0, "kept": 0}
    for name, data in files:
        txns = parse_statement(data, name, opts)
        kept = apply_filters(txns, opts)
        summary["files"].append({"file": name, "format": detect_format(name, data, opts.format), "read": len(txns),
                                 "kept": len(kept)})
        summary["read"] += len(txns)
        summary["kept"] += len(kept)
        for t, sc in kept:
            r = t.row()
            if sc is not None:
                r["search_score"] = sc
            rows.append(r)
    return rows, summary
