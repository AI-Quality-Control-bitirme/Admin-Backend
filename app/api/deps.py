from collections.abc import Generator

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.agent_catalog_service import AgentCatalogService
from app.services.call_service import CallService
from app.services.company_service import CompanyService
from app.services.evaluation_config_service import EvaluationConfigService
from app.services.evaluation_service import EvaluationService
from app.services.registration_service import RegistrationService
from app.services.stt_client import SttClient
from app.services.user_service import UserService


def get_registration_service(
    session: Session = Depends(get_db),
) -> RegistrationService:
    return RegistrationService(session)


def get_user_service(
    session: Session = Depends(get_db),
) -> UserService:
    return UserService(session)


def get_company_service(
    session: Session = Depends(get_db),
) -> CompanyService:
    return CompanyService(session)


def get_stt_client(
    settings: Settings = Depends(get_settings),
) -> Generator[SttClient, None, None]:
    admin_key = settings.stt_admin_api_key.get_secret_value().strip()
    client = SttClient(
        settings.stt_service_url,
        timeout=settings.stt_timeout_seconds,
        admin_api_key=admin_key or None,
    )
    try:
        yield client
    finally:
        client.close()


def get_call_service(
    session: Session = Depends(get_db),
    stt: SttClient = Depends(get_stt_client),
) -> CallService:
    return CallService(session, stt)


def get_evaluation_service(
    session: Session = Depends(get_db),
) -> EvaluationService:
    return EvaluationService(session)


def get_agent_catalog_service(
    session: Session = Depends(get_db),
) -> AgentCatalogService:
    return AgentCatalogService(session)


def get_evaluation_config_service(
    session: Session = Depends(get_db),
) -> EvaluationConfigService:
    return EvaluationConfigService(session)
