"""Shared agents and the tools of the online travel agency (OTA) API.

The files in `seed/` are frozen: migration 012 writes `agents_v1.json` to `catalog_agents` and
migration 014 replaces three agents with `agents_v2.json`. After that the database is the
source: the super admin edits the shared agents in the panel. Do not edit a seed file; ship
new content in a new file and a new migration.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import CatalogAgent

SEED_DIR = Path(__file__).parent / "seed"

CALL_TYPES: tuple[str, ...] = ("enquiry", "booking", "date_change", "cancellation", "complaint")


@dataclass(frozen=True)
class CatalogAgentSeed:
    key: str
    title: str
    criterion_prefix: str
    prompt: str
    criteria: list[dict[str, Any]]
    requires_company_data: bool
    is_ready: bool


def read_seed(name: str) -> list[dict[str, Any]]:
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


# The content after every migration. A key keeps the position it had in the first file.
READY_AGENTS: tuple[CatalogAgentSeed, ...] = tuple(
    CatalogAgentSeed(**row)
    for row in {
        row["key"]: row for name in ("agents_v1.json", "agents_v2.json") for row in read_seed(name)
    }.values()
)

READY_TOOLS: tuple[dict[str, str], ...] = (
    {"key": "get_product", "title": "Ürün bilgisi"},
    {"key": "get_availability", "title": "Müsaitlik ve fiyat"},
    {"key": "get_hotel", "title": "Otel bilgisi"},
    {"key": "get_procedure", "title": "Prosedür adımları"},
)

TOOL_KEYS = tuple(item["key"] for item in READY_TOOLS)


def seed_catalog(session: Session) -> None:
    """Fill an empty catalog. Tests use it; a real database is filled by the migrations."""
    existing = set(session.scalars(select(CatalogAgent.key)).all())
    for position, item in enumerate(READY_AGENTS):
        if item.key not in existing:
            session.add(CatalogAgent(position=position, **vars(item)))
    session.flush()
