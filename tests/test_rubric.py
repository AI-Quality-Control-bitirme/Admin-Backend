import pytest
from pydantic import ValidationError

from app.evaluation.rubric import (
    CriteriaOverrides,
    Criterion,
    CriterionWrite,
    assign_shared_ids,
    build_overrides,
    merge_criteria,
)
from app.services.errors import InvalidInputError


def c(criterion_id: str, **changes) -> Criterion:
    values = {"name": "Ad", "definition": "Tanım", "example_fail": "Örnek", "weight": 1.0}
    return Criterion(criterion_id=criterion_id, **{**values, **changes})


def edit(criterion: Criterion, **changes) -> CriterionWrite:
    return CriterionWrite(**{**criterion.model_dump(), **changes})


def new(name: str = "Özel") -> CriterionWrite:
    return CriterionWrite(name=name, definition="Tanım", example_fail="Örnek")


SHARED = [c("PK1"), c("PK2")]


def test_only_the_changed_field_is_stored() -> None:
    result = build_overrides(
        SHARED, CriteriaOverrides(), [edit(SHARED[0], weight=2), edit(SHARED[1])], [], "PK"
    )
    assert result == CriteriaOverrides(changed={"PK1": {"weight": 2.0}})


def test_company_keeps_its_weight_and_gets_the_new_shared_definition() -> None:
    merged = merge_criteria(
        [c("PK1", definition="Yeni")], CriteriaOverrides(changed={"PK1": {"weight": 2.0}})
    )
    assert (merged[0].definition, merged[0].weight) == ("Yeni", 2.0)


def test_setting_the_shared_value_again_removes_the_override() -> None:
    current = CriteriaOverrides(changed={"PK1": {"weight": 2.0}})
    assert build_overrides(SHARED, current, [edit(s) for s in SHARED], [], "PK") == CriteriaOverrides()


def test_new_company_criteria_are_numbered_from_101() -> None:
    edited = [edit(s) for s in SHARED] + [new(), new()]
    result = build_overrides(SHARED, CriteriaOverrides(), edited, [], "PK")
    assert [a.criterion_id for a in result.added] == ["PK101", "PK102"]


def test_a_company_criterion_keeps_its_id_when_edited_and_goes_when_left_out() -> None:
    current = CriteriaOverrides(added=[c("PK101"), c("PK102")])
    edited = [edit(s) for s in SHARED] + [edit(c("PK102"), name="Yeni ad"), new()]
    result = build_overrides(SHARED, current, edited, [], "PK")
    assert [(a.criterion_id, a.name) for a in result.added] == [("PK102", "Yeni ad"), ("PK103", "Özel")]


def test_a_shared_criterion_missing_from_the_edit_is_kept_with_its_override() -> None:
    current = CriteriaOverrides(changed={"PK2": {"weight": 4.0}})
    result = build_overrides(SHARED, current, [edit(SHARED[0])], [], "PK")
    assert [(m.criterion_id, m.weight) for m in merge_criteria(SHARED, result)] == [("PK1", 1.0), ("PK2", 4.0)]


def test_removed_criterion_is_left_out() -> None:
    result = build_overrides(SHARED, CriteriaOverrides(), [edit(SHARED[0])], ["PK2"], "PK")
    assert [m.criterion_id for m in merge_criteria(SHARED, result)] == ["PK1"]


def test_overrides_of_a_deleted_shared_criterion_are_ignored() -> None:
    overrides = CriteriaOverrides(changed={"PK9": {"weight": 2.0}}, removed=["PK8"])
    assert merge_criteria(SHARED, overrides) == SHARED


@pytest.mark.parametrize("edited", [[edit(c("PK7"))], [edit(SHARED[0]), edit(SHARED[0])]])
def test_unknown_and_repeated_ids_are_rejected(edited: list[CriterionWrite]) -> None:
    with pytest.raises(InvalidInputError):
        build_overrides(SHARED, CriteriaOverrides(), edited, [], "PK")
    with pytest.raises(InvalidInputError):
        assign_shared_ids(SHARED, edited, "PK")


def test_shared_ids_continue_from_the_highest_number() -> None:
    assert [x.criterion_id for x in assign_shared_ids(SHARED, [edit(SHARED[1]), new()], "PK")] == ["PK2", "PK3"]


def test_shared_ids_stay_below_the_company_range() -> None:
    with pytest.raises(InvalidInputError):
        assign_shared_ids([c("PK100")], [edit(c("PK100")), new()], "PK")


@pytest.mark.parametrize("weight", [0, -1, 101, float("nan"), float("inf")])
def test_invalid_weights_are_rejected(weight: float) -> None:
    with pytest.raises(ValidationError):
        c("PK1", weight=weight)


@pytest.mark.parametrize("field", ["name", "definition", "example_fail"])
def test_blank_texts_are_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        c("PK1", **{field: "   "})
