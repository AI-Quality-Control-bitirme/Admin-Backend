import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.catalog import CatalogAgent
from app.models.company import Company
from app.models.hotel import CompanyAgentBinding, CompanyAgentRule, CompanyAgentTool, CompanyHotelEndpoint


class EvaluationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def company_exists(self, company_id: uuid.UUID) -> bool:
        stmt = select(Company.id).where(Company.id == company_id)
        return self._session.scalar(stmt) is not None

    def get_endpoint(self, company_id: uuid.UUID) -> CompanyHotelEndpoint | None:
        return self._session.get(CompanyHotelEndpoint, company_id)

    def catalog_agents(self) -> list[CatalogAgent]:
        stmt = select(CatalogAgent).order_by(CatalogAgent.position, CatalogAgent.key)
        return list(self._session.scalars(stmt).all())

    def bindings(self, company_id: uuid.UUID) -> list[CompanyAgentBinding]:
        stmt = (
            select(CompanyAgentBinding)
            .options(
                selectinload(CompanyAgentBinding.tools),
                selectinload(CompanyAgentBinding.rules),
            )
            .where(CompanyAgentBinding.company_id == company_id)
            .order_by(CompanyAgentBinding.agent_key)
        )
        return list(self._session.scalars(stmt).all())

    def replace_bindings(
        self,
        company_id: uuid.UUID,
        agents: list[tuple[str, str, list[str], list[tuple[str, str]]]],
    ) -> None:
        existing = self.bindings(company_id)
        for binding in existing:
            self._session.delete(binding)
        self._session.flush()
        for agent_key, prompt, rules, tools in agents:
            binding = CompanyAgentBinding(company_id=company_id, agent_key=agent_key, prompt=prompt)
            binding.rules = [
                CompanyAgentRule(position=index, text=text) for index, text in enumerate(rules)
            ]
            binding.tools = [
                CompanyAgentTool(tool_key=tool, endpoint=endpoint) for tool, endpoint in tools
            ]
            self._session.add(binding)
        self._session.commit()
