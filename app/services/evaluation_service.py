import uuid

from sqlalchemy.orm import Session

from app.evaluation.catalog import CALL_TYPES, READY_TOOLS
from app.evaluation.rubric import CriteriaOverrides, Criterion, build_overrides, merge_criteria
from app.models.catalog import CatalogAgent
from app.models.company import Company
from app.models.company_settings import CompanyAgentBinding
from app.repositories.evaluation_repository import BindingValues, EvaluationRepository
from app.schemas.evaluation import (
    AgentSelection,
    AgentSettingsRead,
    CatalogAgentRead,
    CatalogRead,
    CompanyCriterionRead,
    EvaluationRead,
    EvaluationWrite,
)
from app.services.errors import InvalidInputError, NotFoundError


class EvaluationService:
    """Settings of one company: its agents and their tools."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = EvaluationRepository(session)

    def catalog(self) -> CatalogRead:
        agents = [
            CatalogAgentRead(key=row.key, title=row.title, is_ready=row.is_ready)
            for row in self._repo.catalog_agents()
        ]
        return CatalogRead(agents=agents, tools=list(READY_TOOLS))

    def get_evaluation(self, company_id: uuid.UUID) -> EvaluationRead:
        self._require_company(company_id)
        return EvaluationRead(agents=[_settings_read(item) for item in self._repo.bindings(company_id)])

    def set_evaluation(self, company_id: uuid.UUID, data: EvaluationWrite) -> EvaluationRead:
        self._require_company(company_id)
        catalog = {row.key: row for row in self._repo.catalog_agents()}
        stored = {binding.agent_key: binding for binding in self._repo.bindings(company_id)}
        # Every agent is checked before the first write, so a rejected request changes nothing.
        values = [_binding_values(item, catalog.get(item.agent), stored.get(item.agent)) for item in data.agents]
        self._repo.replace_bindings(company_id, values)
        return self.get_evaluation(company_id)

    def _require_company(self, company_id: uuid.UUID) -> Company:
        company = self._repo.get_company(company_id)
        if company is None:
            raise NotFoundError("Company not found")
        return company


def shared_criteria(agent: CatalogAgent) -> list[Criterion]:
    return [Criterion(**row) for row in agent.criteria]


def company_overrides(binding: CompanyAgentBinding) -> CriteriaOverrides:
    return CriteriaOverrides.model_validate(binding.criteria_overrides or {})


def _binding_values(
    item: AgentSelection, agent: CatalogAgent | None, stored: CompanyAgentBinding | None
) -> BindingValues:
    if agent is None:
        raise InvalidInputError(f"unknown agent {item.agent}")
    if stored is None and not agent.is_ready:
        raise InvalidInputError(f"agent {item.agent} is not ready yet")
    overrides = company_overrides(stored) if stored else CriteriaOverrides()
    if item.criteria is not None:
        shared = shared_criteria(agent)
        overrides = build_overrides(
            shared, overrides, item.criteria, item.removed_criteria, agent.criterion_prefix
        )
        if agent.is_ready and not merge_criteria(shared, overrides):
            raise InvalidInputError(f"agent {item.agent} needs at least one criterion")
    call_types = item.call_types or (stored.call_types if stored else list(CALL_TYPES))
    return BindingValues(
        agent_key=item.agent,
        rules=list(item.rules),
        tools=[(tool.tool, tool.endpoint) for tool in item.tools],
        call_types=list(call_types),
        criteria_overrides=overrides.model_dump(mode="json") if overrides != CriteriaOverrides() else {},
    )


def _settings_read(binding: CompanyAgentBinding) -> AgentSettingsRead:
    shared = shared_criteria(binding.agent)
    by_id = {item.criterion_id: item for item in shared}
    overrides = company_overrides(binding)
    criteria = []
    for item in merge_criteria(shared, overrides):
        original = by_id.get(item.criterion_id)
        source = "added" if original is None else "inherited" if item == original else "changed"
        criteria.append(CompanyCriterionRead(**item.model_dump(), source=source, shared=original))
    return AgentSettingsRead(
        agent=binding.agent_key,
        rules=[rule.text for rule in sorted(binding.rules, key=lambda rule: rule.position)],
        tools=[
            {"tool": tool.tool_key, "endpoint": tool.endpoint}
            for tool in sorted(binding.tools, key=lambda tool: tool.tool_key)
        ],
        call_types=binding.call_types,
        criteria=criteria,
        removed_criteria=[item for item in shared if item.criterion_id in overrides.removed],
    )
