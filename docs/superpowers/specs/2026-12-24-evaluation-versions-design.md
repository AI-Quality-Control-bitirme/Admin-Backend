# Evaluation versions

**Why:** "Yeniden değerlendir" deletes the previous result at once. The analyst cannot go
back, and a failed re-evaluation leaves the call without any result.

**Goal:** keep every AI evaluation of a call, look at an older one, make it the current one.

**Not in this change** (the rest of SCRUM-100): a side-by-side comparison, a log of who
changed which field, a history of publications.

## Approaches

| Going back to an old version | For | Against |
|---|---|---|
| **The old version becomes the current one (chosen)** | Short list, only the "Güncel" label moves | The list does not show when somebody went back |
| Its copy is added as a new version | Every step stays visible | The same result appears twice, the list grows |

## Rules

- Only an evaluation creates a version. Manual edits are saved in the current version. The
  result as the AI gave it is kept next to it.
- A version holds its scores, transcript, transcript edits and tool calls. Going back brings
  all of them back.
- A new evaluation becomes the current version. If it fails, the version from before stays
  current and the error is reported.
- Nobody can change the current version while an evaluation runs.
- A published card is a copy, so an edit or a change of version does not touch it. The card
  remembers which version it came from. Publishing again replaces it: one card per call.

## Data

- `evaluation_versions`: `call_id`, `number` (unique per call, from 1), `ai_result`, `draft`,
  the three transcript edit fields of `call_uploads`, `created_at`.
- `call_uploads.current_version`, `published_cards.version_number`.
- `call_uploads.evaluation_draft` stays the working copy of the current version, so lists
  and publishing read it as before. Reports read `published_cards`.
- Migration 021 turns the existing result of every call into version 1. `ai_result` stays
  empty where somebody had edited the draft, because the AI's own result is gone there.

## API (call managers of the same company)

- `GET /calls/{id}/evaluation/versions`: number, score, date, edited, current, published.
- `GET /calls/{id}/evaluation/versions/{number}`: same shape as the draft.
- `POST /calls/{id}/evaluation/versions/{number}/use`: makes it the current version.

## Panel

A row of versions under the scorecard header, shown from the second version on. Choosing an
older one opens it read-only with "Güncele dön" and "Bu versiyonu kullan". After a
re-evaluation the notice names the new and the previous score and offers "Öncekine dön".
Unsaved edits are saved before a re-evaluation; before changing the version the panel asks.
