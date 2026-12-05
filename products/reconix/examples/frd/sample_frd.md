# FRD: POS Acquiring Daily Reconciliation (v1.2)

## 1. Purpose
Reconcile POS transactions acquired by the bank between the Postilion switch, the core banking (Finacle)
postings, and the NIBSS settlement report, every day for the previous business day (T-1).

## 2. Sources
| Source | System | Access | Key fields |
|---|---|---|---|
| S1 | Postilion switch | Oracle DB `POSTILION.TRAN_LOG`, filter `TRAN_DATE = T-1`, `RSP_CODE = '00'` | RRN, STAN, TERMINAL_ID, AMOUNT (kobo), TRAN_DATE |
| S2 | Finacle | Oracle DB `TBAADM.HTD`, `TRAN_DATE = T-1`, `TRAN_PARTICULAR LIKE 'POS%'` | REF_NUM, TRAN_AMT (naira), VALUE_DATE, PART_TRAN_TYPE |
| S3 | NIBSS settlement | CSV file `/landing/nibss/POS_SETTLEMENT_YYYYMMDD.csv`, comma delimited, header | RETRIEVAL_REF, SETTLE_AMOUNT, SETTLE_DATE (dd/MM/yyyy) |

## 3. Matching rules
* Rule 1 (Switch vs Finacle): RRN = REF_NUM. Switch amount is in kobo: divide by 100 before comparing.
* If RRN is not found, match on TERMINAL_ID + STAN contained in Finacle narration `POS/<terminal>/<stan>`
  and amount difference not more than NGN 1.
* Compare: amount (tolerance NGN 0.01) and date (Switch TRAN_DATE vs Finacle VALUE_DATE).
* A record is MATCHED when amount agrees and either the date agrees or the narration is present.
* Both directions are required: switch-not-in-Finacle and Finacle-not-in-switch.
* Rule 2 (Unposted vs NIBSS): Switch items not in Finacle must be checked against NIBSS on RRN = RETRIEVAL_REF
  (forward only).

## 4. Outputs
* Exceptions to table `RECON.POS_EXCEPTIONS` (Oracle) with columns: RRN, terminal, switch amount, Finacle amount,
  difference, exception type.
* Daily metrics to `RECON.RUN_METRICS`.

## 5. Notifications & SLAs
* Send summary to pos-recon@bank.com daily; failures to recon-support@bank.com.
* Raise an alert if match rate < 99% or exceptions > 2,000. Must finish within 30 minutes.
