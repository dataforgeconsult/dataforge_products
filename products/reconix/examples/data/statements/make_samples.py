"""Write the sample bank statements and the ledger/gateway files used by examples/configs/bank_statement_3way.yaml.

python examples/data/statements/make_samples.py      (needs reportlab and python-docx; dev only)

Every file describes the same November 2026 collections of 'Lagoon Traders Ltd':
  statement.pdf / statement.docx / statement.csv / statement.sta (MT940)   the bank's view
  ledger.csv                                                              the company's receipts ledger (ERP)
  gateway.csv                                                             the card/transfer gateway settlement report
Narrations differ between files on purpose (abbreviations, word order, typos) to exercise fuzzy matching.
"""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).parent

# date, narration on the statement, debit, credit, reference
LINES = [
    ("03/11/2026", "NIP TRF FROM ADEBAYO OGUNLESI INV 1001", None, "250000.00", "100231445501"),
    ("03/11/2026", "POS SETTLEMENT GATEWAY BATCH 7781", None, "184350.00", "GW7781"),
    ("04/11/2026", "SMS ALERT CHARGES", "350.00", None, None),
    ("05/11/2026", "TRF FROM CHIOMA NWOSU PAYMT INV 1003", None, "92500.00", "100231445612"),
    ("06/11/2026", "NIP TRF FROM KANO AGRO SUPPLIES LTD INV 1004", None, "1200000.00", "100231445790"),
    ("07/11/2026", "COMM ON TURNOVER", "1250.00", None, None),
    ("10/11/2026", "POS SETTLEMENT GATEWAY BATCH 7790", None, "96120.50", "GW7790"),
    ("11/11/2026", "TRF FRM EMEKA OKAFOR INVOICE 1007", None, "45000.00", "100231446020"),
    ("12/11/2026", "CHQ DEP 000412 BLUEWATER HOTELS", None, "310000.00", "000412"),
    ("13/11/2026", "TRANSFER TO PAYROLL NOV", "850000.00", None, "100231446188"),
    ("17/11/2026", "NIP TRF FROM UNKNOWN SENDER", None, "15000.00", "100231446301"),
    ("18/11/2026", "POS SETTLEMENT GATEWAY BATCH 7802", None, "203775.00", "GW7802"),
]
OPENING = Decimal("1500000.00")

# the ledger: what the company expected to receive (narrations written by staff)
LEDGER = [
    ("R-1001", "2026-11-03", "Adebayo Ogunlesi - invoice 1001", "250000.00", "INV-1001"),
    ("R-1003", "2026-11-05", "Chioma Nwosu payment for invoice 1003", "92500.00", "INV-1003"),
    ("R-1004", "2026-11-06", "Kano Agro Supplies Limited inv 1004", "1200000.00", "INV-1004"),
    ("R-1007", "2026-11-13", "Emeka Okafor inv 1007", "45000.00", "INV-1007"),      # booked 2 days late
    ("R-1009", "2026-11-12", "Bluewater Hotels cheque 412", "310000.00", "INV-1009"),
    ("R-1010", "2026-11-14", "Zenith Foods invoice 1010", "77000.00", "INV-1010"),       # not received yet
    ("R-GW1", "2026-11-03", "Card gateway settlement batch 7781", "184350.00", "GW7781"),
    ("R-GW2", "2026-11-10", "Card gateway settlement batch 7790", "96120.50", "GW7790"),
    ("R-GW3", "2026-11-18", "Card gateway settlement batch 7802", "203775.00", "GW7802"),
]

# the payment gateway's settlement report (only gateway batches)
GATEWAY = [
    ("7781", "2026-11-03", "184350.00", "SETTLED"),
    ("7790", "2026-11-10", "96120.50", "SETTLED"),
    ("7802", "2026-11-18", "203775.00", "SETTLED"),
    ("7811", "2026-11-19", "58000.00", "PENDING"),   # settled by the gateway, not yet on the statement
]


def _rows():
    bal = OPENING
    for d, narr, dr, cr, ref in LINES:
        bal += Decimal(cr or "0") - Decimal(dr or "0")
        yield d, narr, dr, cr, ref, bal


def fmt(v):
    return "" if v is None else f"{Decimal(v):,.2f}"


def write_pdf(path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    y = h - 60
    c.setFont("Helvetica-Bold", 13); c.drawString(40, y, "LAGOON BANK PLC - STATEMENT OF ACCOUNT"); y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(40, y, "Account name: LAGOON TRADERS LTD     Account number: 0123456789     Currency: NGN"); y -= 14
    c.drawString(40, y, "Statement period: 01/11/2026 to 30/11/2026"); y -= 22
    c.setFont("Helvetica-Bold", 8.5)
    for x, t in [(40, "Date"), (100, "Narration"), (330, "Reference"), (420, "Debit"), (475, "Credit"), (530, "Balance")]:
        c.drawString(x, y, t)
    y -= 14
    c.setFont("Helvetica", 8.5)
    c.drawString(100, y, "Opening Balance"); c.drawRightString(570, y, fmt(OPENING)); y -= 13
    for d, narr, dr, cr, ref, bal in _rows():
        first, rest = narr[:38], narr[38:]
        c.drawString(40, y, d); c.drawString(100, y, first); c.drawString(330, y, ref or "")
        if dr:
            c.drawRightString(455, y, fmt(dr))
        if cr:
            c.drawRightString(515, y, fmt(cr))
        c.drawRightString(570, y, fmt(bal)); y -= 13
        if rest:
            c.drawString(100, y, rest); y -= 13
    y -= 6
    c.setFont("Helvetica-Bold", 8.5); c.drawString(100, y, "Closing Balance"); c.drawRightString(570, y, fmt(bal))
    c.showPage(); c.save()


def write_docx(path: Path) -> None:
    import docx

    d = docx.Document()
    d.add_paragraph("LAGOON BANK PLC - STATEMENT OF ACCOUNT")
    d.add_paragraph("Account number: 0123456789   Period: 01/11/2026 - 30/11/2026")
    t = d.add_table(rows=1, cols=6)
    for c, txt in zip(t.rows[0].cells, ["Trans Date", "Details", "Ref No", "Withdrawals", "Lodgements", "Balance"]):
        c.text = txt
    for dt, narr, dr, cr, ref, bal in _rows():
        cells = t.add_row().cells
        for c, txt in zip(cells, [dt, narr, ref or "", fmt(dr), fmt(cr), fmt(bal)]):
            c.text = txt
    d.save(str(path))


def write_csv(path: Path) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Posting Date", "Value Date", "Narration", "Reference", "Debit", "Credit", "Balance"])
        for dt, narr, dr, cr, ref, bal in _rows():
            w.writerow([dt, dt, narr, ref or "", fmt(dr), fmt(cr), fmt(bal)])


def write_mt940(path: Path) -> None:
    out = [":20:STMT2611", ":25:0123456789", ":28C:00011/001", f":60F:C261101NGN{str(OPENING).replace('.', ',')}"]
    bal = OPENING
    for dt, narr, dr, cr, ref, b in _rows():
        dd, mm, yy = dt.split("/")
        ymd = yy[2:] + mm + dd
        amt = (cr or dr).replace(".", ",")
        out.append(f":61:{ymd}{mm}{dd}{'C' if cr else 'D'}{amt}NTRF{ref or 'NONREF'}")
        out.append(f":86:{narr}")
        bal = b
    out.append(f":62F:C261130NGN{str(bal).replace('.', ',')}")
    out.append("-")
    path.write_text("\n".join(out) + "\n")


def write_ledger_and_gateway() -> None:
    with open(HERE / "ledger.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["receipt_id", "receipt_date", "narrative", "amount", "invoice_ref"])
        w.writerows(LEDGER)
    with open(HERE / "gateway.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["batch_id", "settlement_date", "net_amount", "status"])
        w.writerows(GATEWAY)


if __name__ == "__main__":
    write_pdf(HERE / "statement.pdf")
    write_docx(HERE / "statement.docx")
    write_csv(HERE / "statement.csv")
    write_mt940(HERE / "statement.sta")
    write_ledger_and_gateway()
    print("written to", HERE)
