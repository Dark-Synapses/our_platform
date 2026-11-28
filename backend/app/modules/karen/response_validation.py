"""Validate execution results before response construction."""

from app.modules.karen.execution import (
    select_qualification_route,
)
from app.modules.karen.resolver import (
    ResolutionError,
    validate_response_objective,
)
from app.modules.karen.retrieval import Evidence


class ExecutionContractError(Exception):
    pass


def validate_response_execution(execution: dict) -> None:

    required = {
        "route",
        "message",
        "resolved",
        "original",
        "candidate",
    }

    if not required.issubset(execution):
        raise ExecutionContractError(
            "Incomplete execution result"
        )

    original = execution["original"]
    candidate = execution["candidate"]

    if original.session_id != candidate.session_id:
        raise ExecutionContractError(
            "Session identity mismatch"
        )

    if original.revision != candidate.revision:
        raise ExecutionContractError(
            "Session revision mismatch"
        )

    route = execution["route"]
    resolution = execution["resolved"].resolution

    allowed_intents = {
        "technical": {"technical_consultation"},
        "fact_update": {"technical_consultation"},
        "company": {"company_information"},
        "general": {"general_conversation"},
        "action": {"contact", "service_request"},
    }

    if route in allowed_intents:
        if resolution.intent not in allowed_intents[route]:
            raise ExecutionContractError(
                "Route and intent mismatch"
            )

        if resolution.requires_clarification:
            raise ExecutionContractError(
                "Unresolved clarification requirement"
            )

    if route == "technical":
        if resolution.requires_technical_analysis is False:
            raise ExecutionContractError(
                "Technical analysis not requested"
            )

        if not resolution.retrieval_query.strip():
            raise ExecutionContractError(
                "Missing technical query"
            )

        result = execution.get("qualification")

        if result is None:
            raise ExecutionContractError(
                "Missing qualification result"
            )

        expected = select_qualification_route(
            result.qualification
        )

        if execution.get("qualification_route") != expected:
            raise ExecutionContractError(
                "Qualification outcome mismatch"
            )

    elif execution.get("qualification") is not None:
        raise ExecutionContractError(
            "Unexpected qualification result"
        )

    if route == "fact_update":
        if resolution.requires_technical_analysis is True:
            raise ExecutionContractError(
                "Fact update requires technical analysis"
            )

    try:
        validate_response_objective(
            resolution,
            require_objective=True,
        )
    except ResolutionError as exc:
        raise ExecutionContractError(str(exc)) from exc

    if route == "company":
        if "company_evidence" not in execution:
            return

        evidence = execution["company_evidence"]

        if not isinstance(evidence, list):
            raise ExecutionContractError(
                "Invalid company evidence collection"
            )

        seen = set()

        for item in evidence:
            if not isinstance(item, Evidence):
                raise ExecutionContractError(
                    "Invalid company evidence item"
                )

            if not all(
                isinstance(value, str) and value.strip()
                for value in (
                    item.point_id,
                    item.source_id,
                    item.title,
                    item.text,
                    item.source_path,
                    item.revision,
                )
            ):
                raise ExecutionContractError(
                    "Incomplete company evidence"
                )

            if item.point_id in seen:
                raise ExecutionContractError(
                    "Duplicate company evidence"
                )

            seen.add(item.point_id)
