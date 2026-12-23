"""Persist the OTA tool calls AIP made for one evaluation."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.call_upload import CallUpload, EvaluationToolLog


def replace_tool_logs(session: Session, record: CallUpload, tool_calls: list[Any]) -> list[dict[str, Any]]:
    """Replace the stored log of this call with the records of the latest evaluation."""
    session.flush()
    session.execute(delete(EvaluationToolLog).where(EvaluationToolLog.call_id == record.call_id))
    session.flush()
    stored: list[dict[str, Any]] = []
    for index, raw in enumerate(tool_calls, start=1):
        if not isinstance(raw, dict):
            continue
        row = EvaluationToolLog(
            call_id=record.call_id,
            correlation_id=record.correlation_id,
            evaluation_id=str(raw.get("evaluation_id") or "")[:64] or "unknown",
            audit_id=str(raw.get("audit_id") or f"{record.call_id}-{index}")[:80],
            caller=str(raw.get("caller") or "unknown")[:64],
            tool=str(raw.get("tool") or "unknown")[:64],
            args=raw.get("args") if isinstance(raw.get("args"), dict) else {},
            ok=bool(raw.get("ok")),
            data=raw.get("data") if isinstance(raw.get("data"), dict) else None,
            error=str(raw["error"])[:2000] if raw.get("error") else None,
            error_code=str(raw["error_code"])[:32] if raw.get("error_code") else None,
            duration_ms=float(raw.get("duration_ms") or 0),
        )
        session.add(row)
        stored.append(_as_dict(row))
    return stored


def tool_logs_for(session: Session, call_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(EvaluationToolLog)
        .where(EvaluationToolLog.call_id == call_id)
        .order_by(EvaluationToolLog.created_at, EvaluationToolLog.audit_id)
    ).all()
    return [_as_dict(row) for row in rows]


def _as_dict(row: EvaluationToolLog) -> dict[str, Any]:
    return {
        "audit_id": row.audit_id,
        "evaluation_id": row.evaluation_id,
        "correlation_id": str(row.correlation_id),
        "caller": row.caller,
        "tool": row.tool,
        "args": row.args,
        "ok": row.ok,
        "data": row.data,
        "error": row.error,
        "error_code": row.error_code,
        "duration_ms": row.duration_ms,
    }
