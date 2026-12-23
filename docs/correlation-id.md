# Correlation ID (SCRUM-80)

One UUID traces a call from this service through STT and, when the evaluation HTTP API exists, into AIP. The Panel polls one Admin endpoint. It does not mint the id and it does not call STT or AIP directly.

Jira: [SCRUM-80](https://stu-team-ds0iu9kn.atlassian.net/browse/SCRUM-80)

## Who creates it

`POST /calls` (authenticated `company_admin` or `hr`) creates `correlation_id` (UUID v4) and stores it on `call_uploads`, unique, not null. The client does not send it. The `201` body includes it.

## STT

The same id is sent on every STT request for that call:

| Placement | Name |
|---|---|
| Header | `X-Correlation-ID` |
| `POST /calls` form field | `correlation_id` |

`GET /calls/{call_id}` and `GET /calls/{call_id}/transcript` on STT repeat the header. STT persists the id and echoes it. See STT `docs/correlation-id.md`.

## Status the Panel polls

Both endpoints return the same body: `call_id`, `correlation_id`, `original_filename`, `stage`, `is_terminal`, `error_message`, `uploaded_at`, `updated_at`.

| Endpoint | Lookup |
|---|---|
| `GET /calls/{call_id}` | STT call id |
| `GET /calls/correlation/{correlation_id}` | correlation id |

Unknown `correlation_id`, or a call that belongs to another company, is `404`. There is no fallback id.

| `stage` | When | Terminal | `error_message` |
|---|---|---|---|
| `uploaded` | STT `pending` | no | null |
| `transcribing` | STT `processing` | no | null |
| `transcribed` | STT `completed`, evaluation not started | no | null |
| `evaluating` | evaluation job queued or running | no | null |
| `evaluation_complete` | AIP evaluation finished | yes | null |
| `failed` | STT failed, or evaluation failed after retries | yes | non-empty |

## Evaluation queue (SCRUM-102)

When STT reaches `completed` and `AIP_SERVICE_URL` is set, the first status poll after `transcribed` enqueues one durable row in `evaluation_jobs` (unique on `call_id`; duplicate polls do nothing). A background worker calls AIP with the same `correlation_id` as the call, as `X-Correlation-ID` and in the JSON body. Transient AIP errors are retried up to three attempts; then the call stage becomes `failed` with `error_message` set. Admin restarts resume pending jobs from the database. Re-run evaluation via `POST /calls/{call_id}/evaluation/rerun` after a previous result.

## Logs

Admin log lines include `correlation_id=<uuid>` on upload, STT status polls, STT errors, and the evaluation stub. Lines that are not about a call use `correlation_id=-`.
