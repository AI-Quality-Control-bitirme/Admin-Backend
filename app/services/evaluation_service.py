import uuid

from sqlalchemy.orm import Session

from app.evaluation.catalog import READY_TOOLS
from app.models.hotel import CompanyHotelEndpoint
from app.repositories.evaluation_repository import EvaluationRepository
from app.schemas.evaluation import (
    AgentSelection,
    CatalogAgentRead,
    CatalogRead,
    EvaluationRead,
    EvaluationWrite,
    HotelEndpointRead,
    HotelEndpointWrite,
)
from app.services.errors import InvalidInputError, NotFoundError


class EvaluationService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = EvaluationRepository(session)

    def catalog(self) -> CatalogRead:
        agents = [
            CatalogAgentRead(key=row.key, title=row.title)
            for row in self._repo.catalog_agents()
        ]
        return CatalogRead(agents=agents, tools=list(READY_TOOLS))

    def get_hotel(self, company_id: uuid.UUID) -> HotelEndpointRead:
        self._require_company(company_id)
        endpoint = self._repo.get_endpoint(company_id)
        if endpoint is None:
            return HotelEndpointRead(company_id=company_id, base_url=None, has_token=False)
        return _hotel_read(endpoint)

    def set_hotel(self, company_id: uuid.UUID, data: HotelEndpointWrite) -> HotelEndpointRead:
        self._require_company(company_id)
        endpoint = self._repo.get_endpoint(company_id)
        if endpoint is None:
            endpoint = CompanyHotelEndpoint(
                company_id=company_id,
                base_url=data.base_url,
                api_token=data.api_token or None,
            )
            self._session.add(endpoint)
        else:
            endpoint.base_url = data.base_url
            if data.api_token is not None:
                endpoint.api_token = data.api_token or None
        self._session.commit()
        self._session.refresh(endpoint)
        return _hotel_read(endpoint)

    def get_evaluation(self, company_id: uuid.UUID) -> EvaluationRead:
        self._require_company(company_id)
        return EvaluationRead(agents=_selections(self._repo.bindings(company_id)))

    def set_evaluation(self, company_id: uuid.UUID, data: EvaluationWrite) -> EvaluationRead:
        self._require_company(company_id)
        catalog = {row.key: row for row in self._repo.catalog_agents()}
        unknown = [item.agent for item in data.agents if item.agent not in catalog]
        if unknown:
            raise InvalidInputError(f"unknown agent {unknown[0]}")
        kept = {binding.agent_key: binding.prompt for binding in self._repo.bindings(company_id)}
        self._repo.replace_bindings(
            company_id,
            [
                (
                    item.agent,
                    kept.get(item.agent) or catalog[item.agent].prompt,
                    list(item.rules),
                    [(tool.tool, tool.endpoint) for tool in item.tools],
                )
                for item in data.agents
            ],
        )
        return self.get_evaluation(company_id)

    def _require_company(self, company_id: uuid.UUID) -> None:
        if not self._repo.company_exists(company_id):
            raise NotFoundError("Company not found")


def _hotel_read(endpoint: CompanyHotelEndpoint) -> HotelEndpointRead:
    return HotelEndpointRead(
        company_id=endpoint.company_id,
        base_url=endpoint.base_url,
        has_token=bool(endpoint.api_token),
    )


def _selections(bindings) -> list[AgentSelection]:
    return [
        AgentSelection(
            agent=binding.agent_key,
            rules=[rule.text for rule in sorted(binding.rules, key=lambda item: item.position)],
            tools=sorted(
                ({"tool": tool.tool_key, "endpoint": tool.endpoint} for tool in binding.tools),
                key=lambda item: item["tool"],
            ),
        )
        for binding in bindings
    ]
