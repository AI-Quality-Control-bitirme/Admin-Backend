from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.company import Company


class CompanyHotelEndpoint(Base):
    __tablename__ = "company_hotel_endpoints"

    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True
    )
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    api_token: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    company: Mapped[Company] = relationship("Company", back_populates="hotel_endpoint")


class CompanyAgentBinding(Base):
    __tablename__ = "company_agent_bindings"
    __table_args__ = (UniqueConstraint("company_id", "agent_key", name="uq_company_agent"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_key: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)

    company: Mapped[Company] = relationship("Company", back_populates="agent_bindings")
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
