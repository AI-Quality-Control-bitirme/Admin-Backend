"""Super-admin view of every company's uploads and the AIP trace of one evaluation."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CallUpload, Company
from app.services.errors import NotFoundError
from app.services.tool_log import tool_logs_for


class OpsService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_evaluations(self) -> list[dict[str, Any]]:
        rows = self._session.execute(
            select(CallUpload, Company.name)
            .join(Company, Company.id == CallUpload.company_id)
            .order_by(CallUpload.created_at.desc(), CallUpload.call_id.desc())
        ).all()
        return [self._list_item(record, company_name) for record, company_name in rows]

    def get_evaluation(self, call_id: uuid.UUID) -> dict[str, Any]:
        row = self._session.execute(
            select(CallUpload, Company.name)
            .join(Company, Company.id == CallUpload.company_id)
            .where(CallUpload.call_id == call_id)
        ).first()
        if row is None:
            raise NotFoundError("Call not found")
        record, company_name = row
        draft = record.evaluation_draft if isinstance(record.evaluation_draft, dict) else {}
        stored = tool_logs_for(self._session, record.call_id)
        traces = draft.get("agent_traces") if isinstance(draft.get("agent_traces"), list) else []
        return {
            **self._list_item(record, company_name),
            "correlation_id": str(record.correlation_id),
            "evaluation_error": record.evaluation_error,
            "call_type": draft.get("call_type"),
            "agents": draft.get("agents") if isinstance(draft.get("agents"), list) else [],
            "tool_calls": stored or (draft.get("tool_calls") if isinstance(draft.get("tool_calls"), list) else []),
            "agent_traces": traces,
            "trace_recorded": bool(traces),
        }

    @staticmethod
    def _list_item(record: CallUpload, company_name: str) -> dict[str, Any]:
        draft = record.evaluation_draft if isinstance(record.evaluation_draft, dict) else {}
        score = draft.get("overall_score")
        return {
            "call_id": str(record.call_id),
            "company_id": str(record.company_id),
            "company_name": company_name,
            "original_filename": record.original_filename,
            "product_id": record.product_id,
            "representative_name": record.representative_name,
            "uploaded_at": record.created_at.isoformat(),
            "evaluation_phase": record.evaluation_phase,
            "overall_score": float(score) if isinstance(score, (int, float)) else None,
            "call_type": draft.get("call_type") if isinstance(draft.get("call_type"), str) else None,
        }
