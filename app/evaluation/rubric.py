"""Rubric inheritance: shared criteria plus what one company changed.

A company stores only its differences, so a later correction of a shared criterion still
reaches a company that changed, for example, just its weight. No database access here.
"""

import re
from collections.abc import Iterable, Sequence
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.services.errors import InvalidInputError

# Shared criteria use 1-100 and company criteria 101 and up, so the two can never collide.
FIRST_COMPANY_NUMBER = 101

CriterionId = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,4}\d+$", max_length=12)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Definition = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Example = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Weight = Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)]


class CriterionContent(BaseModel):
    name: Name
    definition: Definition
    example_fail: Example
    weight: Weight = 1.0
    mandatory: bool = False


class Criterion(CriterionContent):
    criterion_id: CriterionId


class CriterionWrite(CriterionContent):
    """An edited criterion. No ID means a new one; the backend assigns the ID."""

    criterion_id: CriterionId | None = None


class CriteriaOverrides(BaseModel):
    """What one company changed. Stored as JSON on its agent binding."""

    model_config = ConfigDict(extra="forbid")

    changed: dict[str, dict[str, Any]] = Field(default_factory=dict)
    removed: list[str] = Field(default_factory=list)
    added: list[Criterion] = Field(default_factory=list)


def merge_criteria(shared: Sequence[Criterion], overrides: CriteriaOverrides) -> list[Criterion]:
    """The criteria in force for a company: shared order first, then its own."""
    merged = [
        item.model_copy(update=overrides.changed.get(item.criterion_id, {}))
        for item in shared
        if item.criterion_id not in overrides.removed
    ]
    return merged + list(overrides.added)


def build_overrides(
    shared: Sequence[Criterion],
    current: CriteriaOverrides,
    edited: Sequence[CriterionWrite],
    removed: Sequence[str],
    prefix: str,
) -> CriteriaOverrides:
    """Compare an edited company list with the shared one and keep only the differences.

    A shared criterion that is neither edited nor removed was added while the form was open.
    It is kept as it is.
    """
    shared_by_id = {item.criterion_id: item for item in shared}
    own_ids = {item.criterion_id for item in current.added}
    _check_ids(edited, known=shared_by_id.keys() | own_ids)

    edited_ids = {item.criterion_id for item in edited}
    changed = {
        criterion_id: fields
        for criterion_id, fields in current.changed.items()
        if criterion_id in shared_by_id and criterion_id not in edited_ids
    }
    added: list[Criterion] = []
    next_number = _next_number(own_ids, FIRST_COMPANY_NUMBER)
    for item in edited:
        if item.criterion_id in shared_by_id:
            fields = _differences(shared_by_id[item.criterion_id], item)
            if fields:
                changed[item.criterion_id] = fields
        elif item.criterion_id is not None:
            added.append(_with_id(item, item.criterion_id))
        else:
            added.append(_with_id(item, f"{prefix}{next_number}"))
            next_number += 1
    left_out = [
        criterion_id
        for criterion_id in shared_by_id
        if criterion_id in removed and criterion_id not in edited_ids
    ]
    return CriteriaOverrides(
        changed={key: value for key, value in changed.items() if key not in left_out},
        removed=left_out,
        added=added,
    )


def assign_shared_ids(
    current: Sequence[Criterion], edited: Sequence[CriterionWrite], prefix: str
) -> list[Criterion]:
    """The new shared list. Here a criterion that is left out is deleted."""
    current_ids = {item.criterion_id for item in current}
    _check_ids(edited, known=current_ids)
    next_number = _next_number(current_ids, 1)
    result = []
    for item in edited:
        criterion_id = item.criterion_id
        if criterion_id is None:
            if next_number >= FIRST_COMPANY_NUMBER:
                raise InvalidInputError("no free criterion number is left for this agent")
            criterion_id = f"{prefix}{next_number}"
            next_number += 1
        result.append(_with_id(item, criterion_id))
    return result


def _check_ids(edited: Sequence[CriterionWrite], *, known: Iterable[str]) -> None:
    known = set(known)
    seen: set[str] = set()
    for item in edited:
        if item.criterion_id is None:
            continue
        if item.criterion_id not in known:
            raise InvalidInputError(f"unknown criterion {item.criterion_id}")
        if item.criterion_id in seen:
            raise InvalidInputError(f"duplicate criterion {item.criterion_id}")
        seen.add(item.criterion_id)


def _differences(shared: Criterion, edited: CriterionWrite) -> dict[str, Any]:
    before = shared.model_dump(exclude={"criterion_id"})
    after = edited.model_dump(exclude={"criterion_id"})
    return {key: value for key, value in after.items() if value != before[key]}


def _next_number(criterion_ids: Iterable[str], first: int) -> int:
    numbers = [int(re.sub(r"\D", "", item)) for item in criterion_ids]
    return max([first - 1, *numbers]) + 1


def _with_id(item: CriterionWrite, criterion_id: str) -> Criterion:
    return Criterion(**{**item.model_dump(), "criterion_id": criterion_id})
