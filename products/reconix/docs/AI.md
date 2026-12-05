# Reconix AI Features

All AI features call the AI gateway at **`mfm.ai-gateway.com`**. The model is selectable per call: `deepseek-4.1`, `kimi-2.6`, or any other model the gateway exposes (`GET /api/v1/ai/models`). The API key is configured **per deployed environment** with `RECONIX_AI_GATEWAY_API_KEY` (a Kubernetes Secret, a systemd env file with mode 0640, or a vault-synced secret). AI features are off when the key is missing, and runs are never blocked by AI failures.

## 1. Gateway contract

Reconix uses the OpenAI-compatible chat-completions contract:

```http
POST https://mfm.ai-gateway.com/v1/chat/completions
Authorization: Bearer <RECONIX_AI_GATEWAY_API_KEY>
Content-Type: application/json

{"model": "deepseek-4.1", "temperature": 0.1,
 "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}],
 "response_format": {"type": "json_object"}}          # only for config generation
→ {"model": "...", "choices": [{"message": {"content": "..."}}]}
```

* If your gateway uses a different path or auth header, set `RECONIX_AI_CHAT_PATH`, `RECONIX_AI_MODELS_PATH`, `RECONIX_AI_AUTH_HEADER` and `RECONIX_AI_AUTH_SCHEME` (e.g. header `x-api-key` with an empty scheme).
* **Fallback.** Models are tried in order: the requested model, then `RECONIX_AI_DEFAULT_MODEL`, then `RECONIX_AI_FALLBACK_MODELS`. Each model gets `RECONIX_AI_MAX_RETRIES` retries with exponential backoff on 429/5xx/timeouts.
* If a model rejects `response_format`, Reconix retries without it and relies on the prompt plus robust JSON extraction.

## 2. Run reports

* **When.** Automatically at the end of every run (`RECONIX_AI_AUTO_RUN_REPORT=true`), including failed runs. They are included in the email (`notifications.include_ai_report`). They can also be generated on demand: `POST /api/v1/ai/runs/{run_id}/report?model=kimi-2.6`, or the CLI `reconix ai-report <run_id>`.
* **Input.** The leg structure (names, keys, compared fields, direction), this run's summary (counts, rates, amounts, top mismatch fields, durations, failed stage), the alerts, and compact metrics of the last 15 runs.
* **Output (Markdown).** Outcome, leg results, trend vs history, alerts and risks, and recommended actions. The model is instructed to use only the numbers provided.
* **Stored** in `ai_reports` and retrievable with `GET /api/v1/ai/runs/{run_id}/report`.

## 3. FRD/PRD to configuration, with human review

```
upload FRD ─► text extraction (pdf, docx incl. tables, md, txt, xlsx)
          ─► LLM with: the full ReconConfig JSON schema + a working example + platform rules
          ─► JSON {config, assumptions, open_questions, field_sources, confidence}
          ─► pydantic validation ──errors──► automatic repair prompt (up to 2 rounds)
          ─► draft PENDING_REVIEW (YAML)  ─► reviewer edits (PUT, re-validated) ─► approve ─► recon vN
                                                                               └► reject
```

* `POST /api/v1/ai/drafts` (multipart `file`, optional `hint`, `model`, `recon_id`), or the CLI `reconix ai-generate frd.pdf --hint "..."`.
* The generator is told **never to invent credentials, hosts or paths**. It uses `{{ secret('NAME') }}` / `{{ env('NAME') }}` placeholders and lists them under `open_questions` for the reviewer.
* `assumptions` lists every decision not explicit in the document (e.g. "amount in kobo, divided by 100"). `field_sources` maps config fields to the document sections they came from.
* **Nothing runs until a person approves the draft.** Approval creates the recon (or a new version with `source = ai_draft`) and records `reviewed_by` and `review_comment`.
* Try it with `examples/frd/sample_frd.md`.

Review checklist for approvers:
1. Sources: connector, query filters (business-date window), secret names exist in the environment.
2. Keys and `match_rules`: correct fields and logical combination (AND within a rule, OR across rules).
3. `compare` tolerances and `compare_logic`.
4. `direction` per leg.
5. Sinks and `output.columns`.
6. Recipients and alert thresholds.
7. Run `POST /api/v1/tools/preview` with the YAML to see the rendered SQL before approving.

## 4. Historical reports and alerts

`GET /api/v1/ai/recons/{recon_id}/insights?days=30` (CLI: `reconix ai-insights <recon_id> --days 30`).

**Deterministic statistics**, computed by Reconix and not by the model:
* Run counts by status, failure rate, average and p95 duration.
* Per leg: average, min and latest match rate; match-rate trend (second half vs first half of the window); average and max exceptions; recurring mismatch fields; anomalies (leave-one-out z-score ≥ 3 on exceptions); the full series for charts.
* Alerts by rule, unacknowledged count, recent alerts.

**AI narrative** over those statistics: health summary, trends, anomalies and recurring issues, alerts, and recommendations. Stored as `INSIGHTS` reports. Use `narrative=false` for statistics only.

Real-time alerting is not AI-dependent. Per-run alert rules (thresholds plus z-score anomalies vs history) are evaluated in the `metrics` stage of every run and sent through Kafka, email and the alerts API.

## 5. Data handling

| Feature | Sent to the gateway | Not sent |
|---|---|---|
| Run report | Aggregated counts, rates, amounts per status, field names, stage names, error messages | Individual records, keys, account numbers, exception rows |
| Insights | Aggregated historical statistics | Records |
| Config generation | Text of the uploaded document (truncated to `RECONIX_AI_MAX_INPUT_CHARS`), the config schema, the example config | Data from any source system |

Error messages can contain table names or SQL fragments. If that is a concern, set `RECONIX_AI_AUTO_RUN_REPORT=false` and generate reports on demand. Set `RECONIX_AI_ENABLED=false` to turn AI off entirely for an environment.
