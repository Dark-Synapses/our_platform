"""Response objective contract tests."""

import pytest
from pydantic import ValidationError

from app.modules.karen.graph import select_route
from app.modules.karen.resolver import (
    QueryResolution,
    ResolutionError,
    validate_response_objective,
)

OBJECTIVES = [
    "technical_guidance",
    "technical_explanation",
    "technical_comparison",
    "feasibility_assessment",
    "service_recommendation",
]


def resolution(**overrides):
    return QueryResolution(**{
        "intent": "technical_consultation",
        "topic_relation": "new",
        "target_topic_id": None,
        "retrieval_query": "Technical consultation",
        "requires_clarification": False,
        "requires_technical_analysis": True,
        **overrides,
    })


@pytest.mark.parametrize("objective", OBJECTIVES)
def test_supported_objectives(objective):
    result = resolution(response_objective=objective)

    assert result.response_objective == objective
    assert select_route(result) == "technical"

    restored = QueryResolution.model_validate_json(
        result.model_dump_json()
    )

    assert restored == result


@pytest.mark.parametrize("objective", [
    "invented_objective",
    "execute_action",
    "",
    123,
    [],
])
def test_invalid_objective_rejected(objective):
    with pytest.raises(ValidationError):
        resolution(response_objective=objective)


def test_legacy_resolution_compatible():
    result = resolution()

    assert result.response_objective is None
    assert select_route(result) == "technical"


def test_objective_is_not_persistent_state():
    from app.modules.karen.context import KarenSessionState

    assert "response_objective" not in (
        KarenSessionState.model_fields
    )


def test_objective_does_not_override_routing():
    result = resolution(
        topic_relation="continue",
        requires_technical_analysis=False,
        retrieval_query="",
    )

    assert select_route(result) == "fact_update"
    assert result.response_objective is None


def test_objective_schema_exposed():
    schema = QueryResolution.model_json_schema()

    assert "response_objective" in schema["properties"]


@pytest.mark.parametrize("objective", OBJECTIVES)
def test_objective_semantic_consistency(objective):
    result = resolution(response_objective=objective)
    validate_response_objective(result, require_objective=True)


@pytest.mark.parametrize("overrides", [
    {"intent": "company_information"},
    {"intent": "contact"},
    {"intent": "service_request"},
    {"intent": "general_conversation"},
    {"intent": "unclear"},
    {"requires_technical_analysis": False},
    {"requires_technical_analysis": None},
    {"requires_clarification": True},
    {"topic_relation": "unclear"},
    {"topic_relation": "none"},
])
def test_contradictory_objective_rejected(overrides):
    result = resolution(
        response_objective="technical_guidance",
        **overrides,
    )

    with pytest.raises(ResolutionError) as caught:
        validate_response_objective(result)

    assert caught.value.code == "semantic_consistency_error"


def test_missing_required_objective_rejected():
    with pytest.raises(ResolutionError) as caught:
        validate_response_objective(
            resolution(),
            require_objective=True,
        )

    assert caught.value.code == "missing_response_objective"


def test_legacy_missing_objective_allowed():
    validate_response_objective(resolution())


@pytest.mark.parametrize("overrides", [
    {"intent": "company_information"},
    {"intent": "general_conversation"},
    {"intent": "contact"},
    {"intent": "service_request"},
    {"requires_technical_analysis": False},
    {"requires_clarification": True},
])
def test_nonanalysis_does_not_require_objective(overrides):
    validate_response_objective(
        resolution(**overrides),
        require_objective=True,
    )
