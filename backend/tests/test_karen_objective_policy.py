"""Deterministic objective policy and response composition."""

import pytest
from test_karen_response_context import make_execution

from app.modules.karen.assistant_response import (
    OBJECTIVE_PROMPTS,
    build_mode_prompt,
)
from app.modules.karen.response_context import (
    ResponseContextError,
    build_response_context,
)
from app.modules.karen.response_policy import select_response_policy

OBJECTIVES = [
    "technical_guidance",
    "technical_explanation",
    "technical_comparison",
    "feasibility_assessment",
    "service_recommendation",
]


@pytest.mark.parametrize("objective", OBJECTIVES)
def test_objective_policy(objective):
    policy = select_response_policy(
        "technical",
        qualification_outcome="proceed",
        response_objective=objective,
        matched_services=("AI Services",),
    )

    recommend = objective == "service_recommendation"

    assert policy.response_objective == objective
    assert policy.require_service_recommendation == recommend
    assert policy.allowed_services == (
        ("AI Services",) if recommend else ()
    )
    assert policy.allow_technical_reasoning
    assert not policy.allow_project_mutation
    assert not policy.allow_action_execution


@pytest.mark.parametrize("objective", OBJECTIVES)
@pytest.mark.parametrize("outcome", [
    "clarification", "out_of_scope",
])
def test_qualification_precedence(objective, outcome):
    policy = select_response_policy(
        "technical",
        qualification_outcome=outcome,
        response_objective=objective,
    )

    assert policy.mode == outcome
    assert not policy.require_service_recommendation
    assert not policy.allowed_services
    assert not policy.allow_technical_reasoning
    assert policy.response_objective is None


@pytest.mark.parametrize("objective", OBJECTIVES)
def test_objective_prompt(objective):
    policy = select_response_policy(
        "technical",
        qualification_outcome="proceed",
        response_objective=objective,
        matched_services=("AI Services",),
    )

    prompt = build_mode_prompt(policy)

    assert OBJECTIVE_PROMPTS[objective] in prompt

    if objective == "service_recommendation":
        assert "A service recommendation is required" in prompt
    else:
        assert "Do not recommend or promote company services" in prompt


@pytest.mark.parametrize("objective", OBJECTIVES)
def test_context_service_boundary(objective):
    execution = make_execution("technical")
    execution["resolved"].resolution.response_objective = objective

    context = build_response_context(execution)

    assert context["response_objective"] == objective
    assert "matched_services" not in context["qualification"]

    if objective == "service_recommendation":
        assert context["require_service_recommendation"]
        assert [
            item["service"] for item in context["approved_services"]
        ] == ["AI Services"]
    else:
        assert not context["require_service_recommendation"]
        assert context["approved_services"] == []


def test_missing_explicit_objective_rejected():
    execution = make_execution("technical")
    execution["resolved"].resolution.response_objective = None

    with pytest.raises(ResponseContextError):
        build_response_context(execution)


def test_recommendation_requires_matches():
    with pytest.raises(ValueError):
        select_response_policy(
            "technical",
            qualification_outcome="proceed",
            response_objective="service_recommendation",
        )


@pytest.mark.parametrize("services", [
    ("Invented Service",),
    ("AI Services", "AI Services"),
    ("AI Services", "AI Security", "Cybersecurity"),
])
def test_invalid_policy_matches(services):
    with pytest.raises(ValueError):
        select_response_policy(
            "technical",
            qualification_outcome="proceed",
            response_objective="service_recommendation",
            matched_services=services,
        )


def test_nontechnical_objective_rejected():
    with pytest.raises(ValueError):
        select_response_policy(
            "company",
            response_objective="technical_guidance",
        )


def test_service_order_preserved():
    policy = select_response_policy(
        "technical",
        qualification_outcome="proceed",
        response_objective="service_recommendation",
        matched_services=("AI Security", "Cybersecurity"),
    )

    assert policy.allowed_services == (
        "AI Security", "Cybersecurity",
    )
