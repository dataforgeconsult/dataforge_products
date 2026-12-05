"""Generate deterministic sample data for the card_settlement example recon.

python examples/data/generate.py --out examples/data --rows 1000 --date 2026-11-05
"""
import argparse
import csv
import json
import random
from datetime import datetime, timedelta
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).parent))
    ap.add_argument("--rows", type=int, default=1000)
    ap.add_argument("--date", default="2026-11-05")
    a = ap.parse_args()
    rnd = random.Random(42)
    out = Path(a.out)
    d = datetime.strptime(a.date, "%Y-%m-%d")
    tag = d.strftime("%Y%m%d")

    switch = []
    for i in range(a.rows):
        ts = d + timedelta(seconds=rnd.randint(0, 86399))
        switch.append({
            "rrn": f"{tag[2:]}{i:06d}", "stan": f"{rnd.randint(1, 999999):06d}", "terminal_id": f"T{rnd.randint(1, 50):04d}",
            "pan_masked": f"5399****{rnd.randint(1000, 9999)}", "amount": f"{rnd.randint(100, 500000) / 100:.2f}",
            "currency": "NGN", "txn_time": ts.strftime("%Y-%m-%d %H:%M:%S"), "response_code": "00" if rnd.random() > 0.05 else "51",
            "channel": rnd.choice(["POS", "ATM", "WEB"]),
        })
    approved = [r for r in switch if r["response_code"] == "00"]

    # core banking: missing 50 approved txns, 5 amount breaks, 3 status breaks, 20 extra, 2 duplicates
    missing = set(r["rrn"] for r in approved[:50])
    cbs = []
    for idx, r in enumerate(approved):
        if r["rrn"] in missing:
            continue
        amt = float(r["amount"])
        if 100 <= idx < 105:
            amt += 10.0
        if 200 <= idx < 202:
            amt += 0.004  # inside tolerance
        cbs.append({
            "ref_no": r["rrn"], "acct_no": f"00{rnd.randint(10000000, 99999999)}",
            "txn_amount": f"{amt:,.2f}",  # thousands separators -> needs formatting
            "value_date": datetime.strptime(r["txn_time"], "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y"),
            "status": "REVERSED" if 300 <= idx < 303 else "SUCCESS", "narration": f"POS/{r['terminal_id']}/{r['stan']}",
        })
    for j in range(20):
        cbs.append({"ref_no": f"X{tag[2:]}{j:05d}", "acct_no": "0012345678", "txn_amount": "1,000.00",
                    "value_date": d.strftime("%d/%m/%Y"), "status": "SUCCESS", "narration": "MANUAL"})
    cbs.append(dict(cbs[10]))
    cbs.append(dict(cbs[11]))

    # scheme settlement contains 30 of the 50 txns missing in CBS
    scheme = [{"retrieval_ref": r["rrn"], "settle_amount": float(r["amount"]), "settle_date": a.date, "scheme": "CARD_SCHEME"}
              for r in approved[:30]]

    with open(out / f"switch_{tag}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(switch[0].keys())); w.writeheader(); w.writerows(switch)
    with open(out / f"cbs_{tag}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cbs[0].keys()), delimiter="|"); w.writeheader(); w.writerows(cbs)
    with open(out / f"scheme_{tag}.json", "w") as f:
        for r in scheme:
            f.write(json.dumps(r) + "\n")
    print(f"switch={len(switch)} approved={len(approved)} cbs={len(cbs)} scheme={len(scheme)}")


if __name__ == "__main__":
    main()
