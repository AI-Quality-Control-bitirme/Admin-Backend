from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.catalog import CatalogAgent
    from app.models.company import Company


class CompanyAgentBinding(Base):
    """An agent a company activated: child of the shared agent, holding only what the company changed."""

    __tablename__ = "company_agent_bindings"
    __table_args__ = (UniqueConstraint("company_id", "agent_key", name="uq_company_agent"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_key: Mapped[str] = mapped_column(String(64), ForeignKey("catalog_agents.key"), nullable=False)
    call_types: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=lambda: ["enquiry", "booking", "date_change", "cancellation", "complaint"]
    )
    # CriteriaOverrides (app/evaluation/rubric.py): only the differences from the shared criteria.
    criteria_overrides: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    company: Mapped[Company] = relationship("Company", back_populates="agent_bindings")
    agent: Mapped[CatalogAgent] = relationship("CatalogAgent")
    rules: Mapped[list[CompanyAgentRule]] = relationship(
        "CompanyAgentRule",
        back_populates="binding",
        cascade="all, delete-orphan",
        order_by="CompanyAgentRule.position",
    )
    tools: Mapped[list[CompanyAgentTool]] = relationship(
        "CompanyAgentTool",
        back_populates="binding",
        cascade="all, delete-orphan",
    )


class CompanyAgentTool(Base):
    __tablename__ = "company_agent_tools"
    __table_args__ = (UniqueConstraint("binding_id", "tool_key", name="uq_binding_tool"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    binding_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company_agent_bindings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tool_key: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(500), nullable=False)

    binding: Mapped[CompanyAgentBinding] = relationship("CompanyAgentBinding", back_populates="tools")


class CompanyAgentRule(Base):
    __tablename__ = "company_agent_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    binding_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("company_agent_bindings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(String(500), nullable=False)

    binding: Mapped[CompanyAgentBinding] = relationship("CompanyAgentBinding", back_populates="rules")
