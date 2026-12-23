import re
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.evaluation.catalog import CALL_TYPES, TOOL_KEYS
from app.evaluation.rubric import Criterion, CriterionWrite

ToolKey = Literal["get_product", "get_availability", "get_hotel", "get_procedure"]
CallType = Literal["enquiry", "booking", "date_change", "cancellation", "complaint"]
CriteriaWrite = Annotated[list[CriterionWrite], Field(max_length=30)]

PLACE = re.compile(r"\{[a-z_]+\}")


class CatalogAgentRead(BaseModel):
    key: str
    title: str
    is_ready: bool


class SharedAgentRead(BaseModel):
    """A shared agent with its prompt. For the super admin only."""

    key: str
    title: str
    prompt: str
    criteria: list[Criterion]
    requires_company_data: bool
    is_ready: bool
    updated_at: datetime | None


class SharedAgentWrite(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20000)]
    criteria: CriteriaWrite
    is_ready: bool


class CatalogRead(BaseModel):
    agents: list[CatalogAgentRead]
    tools: list[dict[str, str]]


class AgentToolRead(BaseModel):
    tool: str
    endpoint: str


class AgentToolSetting(BaseModel):
    """A tool and its address, such as `https://ota.example/v1/products/{product_id}`."""

    tool: ToolKey
    endpoint: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

    @field_validator("endpoint")
    @classmethod
    def _url_template(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("endpoint must be an http or https URL")
        parsed.port  # raises ValueError when it is not a valid port
        if "@" in parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("endpoint must not have a user name, a query or a fragment")
        # The AI Evaluation Service puts the product ID, the hotel ID or the call type there.
        places = [part for part in parsed.path.split("/") if PLACE.fullmatch(part)]
        if len(places) != 1 or value.count("{") != 1 or value.count("}") != 1:
            raise ValueError("endpoint needs one path part in braces, such as /products/{product_id}")
        return value


class AgentSelection(BaseModel):
    """Settings a company saves for one agent. `None` keeps what is stored."""

    agent: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")]
    rules: list[str] = Field(default_factory=list)
    tools: list[AgentToolSetting] = Field(default_factory=list)
    call_types: Annotated[list[CallType], Field(min_length=1)] | None = None
    criteria: CriteriaWrite | None = None
    removed_criteria: list[str] = Field(default_factory=list)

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

    @field_validator("call_types")
    @classmethod
    def _known_order(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) != len(set(value)):
            raise ValueError("duplicate call type")
        return [item for item in CALL_TYPES if item in value]

    @model_validator(mode="after")
    def _removal_needs_the_list(self) -> "AgentSelection":
        if self.removed_criteria and self.criteria is None:
            raise ValueError("removed_criteria needs criteria")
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
        # One evaluation looks a product up once for all agents.
        addresses: dict[str, str] = {}
        for tool in (tool for item in self.agents for tool in item.tools):
            if addresses.setdefault(tool.tool, tool.endpoint) != tool.endpoint:
                raise ValueError(f"{tool.tool} has two addresses; it must be the same for every agent")
        return self


class CompanyCriterionRead(Criterion):
    source: Literal["inherited", "changed", "added"]
    # The shared values, so the panel can reset a changed criterion.
    shared: Criterion | None


class AgentSettingsRead(BaseModel):
    agent: str
    rules: list[str]
    tools: list[AgentToolRead]
    call_types: list[CallType]
    criteria: list[CompanyCriterionRead]
    removed_criteria: list[Criterion]


class EvaluationRead(BaseModel):
    agents: list[AgentSettingsRead]
