from app.evaluation.catalog import CALL_TYPES, READY_AGENTS
from app.evaluation.rubric import Criterion


def test_seed_matches_what_aip_scores_today() -> None:
    agents = {agent.key: agent for agent in READY_AGENTS}
    assert list(agents) == ["communication", "product_knowledge", "procedure", "sales", "problem_resolution"]
    assert [row["criterion_id"] for row in agents["communication"].criteria] == ["COM1", "COM2", "COM3"]
    assert [row["criterion_id"] for row in agents["product_knowledge"].criteria] == ["PK1", "PK2"]
    assert [row["criterion_id"] for row in agents["procedure"].criteria] == ["PRC1", "PRC2", "PRC3"]
    assert [row["criterion_id"] for row in agents["sales"].criteria] == ["SAL1", "SAL2"]
    assert [row["criterion_id"] for row in agents["problem_resolution"].criteria] == ["RES1", "RES2"]
    assert all(agent.is_ready for agent in READY_AGENTS)
    assert [a.key for a in READY_AGENTS if a.requires_company_data] == ["product_knowledge", "procedure"]


def test_every_prompt_names_the_one_thing_its_agent_judges() -> None:
    scopes = {"communication": "COMMUNICATION", "product_knowledge": "PRODUCT KNOWLEDGE", "procedure": "PROCEDURE COMPLIANCE",
              "sales": "SALES", "problem_resolution": "PROBLEM RESOLUTION"}
    for agent in READY_AGENTS:
        assert f"**{scopes[agent.key]}** only" in agent.prompt
        assert "Do NOT evaluate" in agent.prompt


def test_seed_prompts_hold_no_template_or_output_section() -> None:
    assert all("{{" not in agent.prompt and "## Output" not in agent.prompt for agent in READY_AGENTS)


def test_seed_criteria_are_valid_and_use_the_agent_prefix() -> None:
    for agent in READY_AGENTS:
        for row in agent.criteria:
            assert Criterion(**row).criterion_id.startswith(agent.criterion_prefix)


def test_call_types_are_the_sow_values() -> None:
    assert CALL_TYPES == ("enquiry", "booking", "date_change", "cancellation", "complaint")
