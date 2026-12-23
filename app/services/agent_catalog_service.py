from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.evaluation.rubric import assign_shared_ids
from app.models.catalog import CatalogAgent
from app.models.user import User
from app.repositories.evaluation_repository import EvaluationRepository
from app.schemas.evaluation import SharedAgentRead, SharedAgentWrite
from app.services.errors import InvalidInputError, NotFoundError
from app.services.evaluation_service import shared_criteria


class AgentCatalogService:
    """The shared agents. A change here reaches every company that activated the agent."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._repo = EvaluationRepository(session)

    def list_agents(self) -> list[SharedAgentRead]:
        return [_read(agent) for agent in self._repo.catalog_agents()]

    def update_agent(self, key: str, data: SharedAgentWrite, actor: User) -> SharedAgentRead:
        agent = self._session.get(CatalogAgent, key)
        if agent is None:
            raise NotFoundError("Agent not found")
        if data.is_ready and not data.criteria:
            raise InvalidInputError("a ready agent needs at least one criterion")
        criteria = assign_shared_ids(shared_criteria(agent), data.criteria, agent.criterion_prefix)
        agent.prompt = data.prompt
        agent.criteria = [item.model_dump(mode="json") for item in criteria]
        agent.is_ready = data.is_ready
        agent.updated_at = datetime.now(UTC)
        agent.updated_by = actor.id
        self._session.commit()
        self._session.refresh(agent)
        return _read(agent)


def _read(agent: CatalogAgent) -> SharedAgentRead:
    return SharedAgentRead(
        key=agent.key,
        title=agent.title,
        prompt=agent.prompt,
        criteria=shared_criteria(agent),
        requires_company_data=agent.requires_company_data,
        is_ready=agent.is_ready,
        updated_at=agent.updated_at,
    )
