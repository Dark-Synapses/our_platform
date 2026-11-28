"""Deterministic response policies for Karen.

This module performs no provider calls, retrieval,
state mutation, persistence or business actions.
"""

from dataclasses import dataclass
from typing import Literal

from app.modules.karen.graph import Route
from app.modules.karen.qualification import load_service_catalog
from app.modules.karen.resolver import ResponseObjective

ResponseMode = Literal[
    "technical",
    "company",
    "fact_update",
    "clarification",
    "out_of_scope",
    "general",
    "action",
]

EvidenceDomain = Literal[
    "company_knowledge",
    "project_state",
    "conversation",
    "action_context",
]

QualificationOutcome = Literal[
    "proceed",
    "clarification",
    "out_of_scope",
]


@dataclass(frozen=True, slots=True)
class ResponsePolicy:
    mode: ResponseMode
    evidence_domains: tuple[EvidenceDomain, ...]
    allow_technical_reasoning: bool = False
    allow_company_claims: bool = False
    allow_project_mutation: bool = False
    allow_action_execution: bool = False
    response_objective: ResponseObjective | None = None
    allowed_services: tuple[str, ...] = ()
    require_service_recommendation: bool = False


def select_response_policy(
    route: Route,
    *,
    qualification_outcome: QualificationOutcome | None = None,
    response_objective: ResponseObjective | None = None,
    matched_services: tuple[str, ...] = (),
) -> ResponsePolicy:
    """Select a response policy from validated execution results."""

    if route not in {
        "technical",
        "company",
        "fact_update",
        "clarify",
        "general",
        "action",
    }:
        raise ValueError("Unknown response route")

    if qualification_outcome not in {
        None,
        "proceed",
        "clarification",
        "out_of_scope",
    }:
        raise ValueError("Unknown qualification outcome")

    if route != "technical" and qualification_outcome is not None:
        raise ValueError(
            "Qualification outcome on nontechnical route"
        )

    if route != "technical" and (
        response_objective is not None or matched_services
    ):
        raise ValueError("Unexpected technical response decision")

    if response_objective not in {
        None,
        "technical_guidance",
        "technical_explanation",
        "technical_comparison",
        "feasibility_assessment",
        "service_recommendation",
    }:
        raise ValueError("Unknown response objective")

    if matched_services:
        approved = {
            item["service"] for item in load_service_catalog()
        }
        if (
            len(matched_services) > 2
            or len(set(matched_services)) != len(matched_services)
            or not set(matched_services) <= approved
        ):
            raise ValueError("Invalid matched services")

        if qualification_outcome != "proceed":
            raise ValueError("Unexpected blocked service matches")

    if route == "technical":
        if qualification_outcome is None:
            raise ValueError(
                "Technical response requires qualification"
            )

        if qualification_outcome == "clarification":
            return ResponsePolicy(
                mode="clarification",
                evidence_domains=(
                    "project_state",
                    "conversation",
                ),
            )

        if qualification_outcome == "out_of_scope":
            return ResponsePolicy(
                mode="out_of_scope",
                evidence_domains=("conversation",),
            )

        recommend = response_objective == "service_recommendation"

        if recommend and not matched_services:
            raise ValueError("Service recommendation requires matches")

        return ResponsePolicy(
            mode="technical",
            evidence_domains=(
                "project_state",
                "conversation",
            ),
            allow_technical_reasoning=True,
            response_objective=response_objective,
            allowed_services=matched_services if recommend else (),
            require_service_recommendation=recommend,
        )

    if route == "company":
        return ResponsePolicy(
            mode="company",
            evidence_domains=(
                "company_knowledge",
                "conversation",
            ),
            allow_company_claims=True,
        )

    if route == "fact_update":
        return ResponsePolicy(
            mode="fact_update",
            evidence_domains=("project_state",),
        )

    if route == "clarify":
        return ResponsePolicy(
            mode="clarification",
            evidence_domains=("conversation",),
        )

    if route == "action":
        return ResponsePolicy(
            mode="action",
            evidence_domains=(
                "action_context",
                "conversation",
            ),
        )

    return ResponsePolicy(
        mode="general",
        evidence_domains=("conversation",),
    )


def policy_from_execution(execution: dict) -> ResponsePolicy:
    """Use the existing decisions without reclassifying the request."""
    resolution = execution["resolved"].resolution
    qualification = execution.get("qualification")

    return select_response_policy(
        execution["route"],
        qualification_outcome=execution.get("qualification_route"),
        response_objective=resolution.response_objective,
        matched_services=(
            tuple(qualification.qualification.matched_services)
            if qualification is not None else ()
        ),
    )
