import hashlib
import json
import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.evaluation.rubric import merge_criteria
from app.models.catalog import EvaluationConfigSnapshot
from app.models.company_settings import CompanyAgentBinding
from app.repositories.evaluation_repository import EvaluationRepository
from app.services.errors import NotFoundError
from app.services.evaluation_service import company_overrides, shared_criteria


class EvaluationConfigService:
    """The settings the AI Evaluation Service uses for one company's next evaluation."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = EvaluationRepository(session)

    def for_company(self, company_id: uuid.UUID) -> dict[str, Any]:
        company = self._repo.get_company(company_id)
        if company is None:
            raise NotFoundError("Company not found")
        bindings = sorted(
            self._repo.bindings(company_id), key=lambda item: (item.agent.position, item.agent_key)
        )
        agents = [_agent(item) for item in bindings if item.agent.is_ready]
        config = {
            "company_id": str(company_id),
            "company_name": company.name,
            "tool_endpoints": _tool_endpoints(bindings),
            "agents": [agent for agent in agents if agent["criteria"]],
        }
        version = _version(config)
        self._keep_snapshot(version, company_id, config)
        return {"config_version": version, **config}

    def _keep_snapshot(self, version: str, company_id: uuid.UUID, config: dict[str, Any]) -> None:
        if self._session.get(EvaluationConfigSnapshot, version) is not None:
            return
        try:
            with self._session.begin_nested():
                self._session.add(
                    EvaluationConfigSnapshot(config_version=version, company_id=company_id, config=config)
                )
        except IntegrityError:
            # Another evaluation stored the same settings at the same moment.
            pass
        self._session.commit()


def _agent(binding: CompanyAgentBinding) -> dict[str, Any]:
    agent = binding.agent
    criteria = merge_criteria(shared_criteria(agent), company_overrides(binding))
    return {
        "key": agent.key,
        "title": agent.title,
        "prompt": agent.prompt,
        "requires_company_data": agent.requires_company_data,
        "criteria": [item.model_dump(mode="json") for item in criteria],
        "rules": [rule.text for rule in sorted(binding.rules, key=lambda rule: rule.position)],
        "tools": sorted(tool.tool_key for tool in binding.tools),
        "call_types": list(binding.call_types),
    }


def _tool_endpoints(bindings: list[CompanyAgentBinding]) -> dict[str, str]:
    """One address per tool. A ready agent wins over an older setting of one that does not run yet."""
    endpoints: dict[str, str] = {}
    for binding in sorted(bindings, key=lambda item: not item.agent.is_ready):
        for tool in binding.tools:
            endpoints.setdefault(tool.tool_key, tool.endpoint)
    return dict(sorted(endpoints.items()))


def _version(config: dict[str, Any]) -> str:
    text = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
