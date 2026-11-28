from dataclasses import FrozenInstanceError

import pytest

from app.modules.karen.response_policy import (
    select_response_policy,
)


@pytest.mark.parametrize(
    "route,outcome,mode,domains",
    [
        (
            "technical",
            "proceed",
            "technical",
            (
                "project_state",
                "conversation",
            ),
        ),
        (
            "technical",
            "clarification",
            "clarification",
            ("project_state", "conversation"),
        ),
        (
            "technical",
            "out_of_scope",
            "out_of_scope",
            ("conversation",),
        ),
        (
            "company",
            None,
            "company",
            ("company_knowledge", "conversation"),
        ),
        (
            "fact_update",
            None,
            "fact_update",
            ("project_state",),
        ),
        (
            "clarify",
            None,
            "clarification",
            ("conversation",),
        ),
        (
            "general",
            None,
            "general",
            ("conversation",),
        ),
        (
            "action",
            None,
            "action",
            ("action_context", "conversation"),
        ),
    ],
)
def test_response_policy_mapping(
    route, outcome, mode, domains
):
    policy = select_response_policy(
        route,
        qualification_outcome=outcome,
    )

    assert policy.mode == mode
    assert policy.evidence_domains == domains

    assert policy.allow_technical_reasoning == (
        mode == "technical"
    )

    assert policy.allow_company_claims == (
        mode == "company"
    )

    assert not policy.allow_project_mutation
    assert not policy.allow_action_execution


@pytest.mark.parametrize(
    "route",
    [
        "company",
        "fact_update",
        "clarify",
        "general",
        "action",
    ],
)
@pytest.mark.parametrize(
    "outcome",
    [
        "proceed",
        "clarification",
        "out_of_scope",
    ],
)
def test_nontechnical_qualification_rejected(
    route, outcome
):
    with pytest.raises(
        ValueError,
        match="Qualification outcome on nontechnical route",
    ):
        select_response_policy(
            route,
            qualification_outcome=outcome,
        )


def test_unqualified_technical_response_rejected():
    with pytest.raises(
        ValueError,
        match="Technical response requires qualification",
    ):
        select_response_policy("technical")


def test_unknown_route_rejected():
    with pytest.raises(
        ValueError,
        match="Unknown response route",
    ):
        select_response_policy("invented")


def test_unknown_qualification_rejected():
    with pytest.raises(
        ValueError,
        match="Unknown qualification outcome",
    ):
        select_response_policy(
            "technical",
            qualification_outcome="invented",
        )


def test_company_cannot_access_project_state():
    policy = select_response_policy("company")

    assert "project_state" not in policy.evidence_domains
    assert "technical_research" not in policy.evidence_domains


def test_technical_cannot_claim_company_capabilities():
    policy = select_response_policy(
        "technical",
        qualification_outcome="proceed",
    )

    assert "company_knowledge" not in policy.evidence_domains
    assert not policy.allow_company_claims


def test_out_of_scope_cannot_generate_technical_analysis():
    policy = select_response_policy(
        "technical",
        qualification_outcome="out_of_scope",
    )

    assert not policy.allow_technical_reasoning
    assert "technical_research" not in policy.evidence_domains
    assert "project_state" not in policy.evidence_domains


def test_policy_is_immutable():
    policy = select_response_policy("company")

    with pytest.raises(FrozenInstanceError):
        policy.mode = "technical"
