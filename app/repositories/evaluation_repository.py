import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.catalog import CatalogAgent
from app.models.company import Company
from app.models.company_settings import (
    CompanyAgentBinding,
    CompanyAgentRule,
    CompanyAgentTool,
)


@dataclass(frozen=True)
class BindingValues:
    agent_key: str
    rules: list[str]
    tools: list[tuple[str, str]]
    call_types: list[str]
    criteria_overrides: dict[str, Any]


class EvaluationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_company(self, company_id: uuid.UUID) -> Company | None:
        return self._session.get(Company, company_id)

    def catalog_agents(self) -> list[CatalogAgent]:
        stmt = select(CatalogAgent).order_by(CatalogAgent.position, CatalogAgent.key)
        return list(self._session.scalars(stmt).all())

    def bindings(self, company_id: uuid.UUID) -> list[CompanyAgentBinding]:
        stmt = (
            select(CompanyAgentBinding)
            .options(
                joinedload(CompanyAgentBinding.agent),
                selectinload(CompanyAgentBinding.tools),
                selectinload(CompanyAgentBinding.rules),
            )
            .where(CompanyAgentBinding.company_id == company_id)
            .order_by(CompanyAgentBinding.agent_key)
        )
        return list(self._session.scalars(stmt).all())

    def replace_bindings(self, company_id: uuid.UUID, agents: Sequence[BindingValues]) -> None:
        for binding in self.bindings(company_id):
            self._session.delete(binding)
        # Deleted first, because (company, agent) is unique.
        self._session.flush()
        for values in agents:
            binding = CompanyAgentBinding(
                company_id=company_id,
                agent_key=values.agent_key,
                call_types=values.call_types,
                criteria_overrides=values.criteria_overrides,
            )
            binding.rules = [
                CompanyAgentRule(position=index, text=text) for index, text in enumerate(values.rules)
            ]
            binding.tools = [
                CompanyAgentTool(tool_key=tool, endpoint=endpoint) for tool, endpoint in values.tools
            ]
            self._session.add(binding)
        self._session.commit()
