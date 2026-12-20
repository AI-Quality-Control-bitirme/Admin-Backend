import uuid
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.evaluation.catalog import TOOL_KEYS

ToolKey = Literal["get_product", "get_availability", "get_procedure"]


class CatalogAgentRead(BaseModel):
    key: str
    title: str


class CatalogRead(BaseModel):
    agents: list[CatalogAgentRead]
    tools: list[dict[str, str]]


class HotelEndpointWrite(BaseModel):
    base_url: str
    api_token: str | None = None

    @field_validator("base_url")
    @classmethod
    def _origin(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must be an http or https URL")
        if parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise ValueError("base_url must be the origin without a path")
        return cleaned.rstrip("/")

    @field_validator("api_token")
    @classmethod
    def _strip_token(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or ""


class HotelEndpointRead(BaseModel):
    company_id: uuid.UUID
    base_url: str | None
    has_token: bool


class AgentToolSetting(BaseModel):
    tool: ToolKey
    endpoint: str

    @field_validator("endpoint")
    @classmethod
    def _http_url(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("endpoint must be an http or https URL")
        return cleaned


class AgentSelection(BaseModel):
    agent: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")]
    rules: list[str] = Field(default_factory=list)
    tools: list[AgentToolSetting] = Field(default_factory=list)

    @field_validator("rules")
    @classmethod
    def _rules(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("rule text is empty")
        if any(len(item) > 500 for item in cleaned):
            raise ValueError("rule text is too long")
        return cleaned

    @model_validator(mode="after")
    def _unique_tools(self) -> "AgentSelection":
        keys = [item.tool for item in self.tools]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate tool")
        return self


class EvaluationWrite(BaseModel):
    agents: list[AgentSelection]

    @model_validator(mode="after")
    def _unique_agents(self) -> "EvaluationWrite":
        keys = [item.agent for item in self.agents]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate agent")
        for item in self.agents:
            bad = [tool.tool for tool in item.tools if tool.tool not in TOOL_KEYS]
            if bad:
                raise ValueError(f"unknown tool {bad[0]}")
        return self


class EvaluationRead(BaseModel):
    agents: list[AgentSelection]
