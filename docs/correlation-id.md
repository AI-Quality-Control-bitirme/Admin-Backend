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
| `evaluating` | evaluation stub started | no | null |
| `evaluation_complete` | evaluation stub finished | yes | null |
| `failed` | STT failed, or the evaluation stub failed | yes | non-empty |

## Evaluation stub

`POST /calls/{call_id}/evaluation` stands in for the AIP request. It does not call AIP.

- First call, after `transcribed`: stage becomes `evaluating`.
- Next call: stage becomes `evaluation_complete`.
- `{"fail": true, "error_message": "..."}` while evaluating (or before complete): stage becomes `failed` and `error_message` is that text. `fail` without `error_message` is `422`.
- Calling it before STT completes, or after STT failed, is `409`.

When the AIP HTTP API exists, that request will carry the same id as `X-Correlation-ID` and as a JSON `correlation_id` field. This service will log that id on the request. Until then the stub logs `correlation_id` and moves the stage.

## Logs

Admin log lines include `correlation_id=<uuid>` on upload, STT status polls, STT errors, and the evaluation stub. Lines that are not about a call use `correlation_id=-`.
