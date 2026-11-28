"""Bounded, route-specific response context construction.

No provider calls, persistence, retrieval or state mutation.
"""

import json

from app.modules.karen.qualification import load_service_catalog
from app.modules.karen.response_delta import (
    StateDeltaError,
    build_fact_delta,
)
from app.modules.karen.response_policy import (
    policy_from_execution,
)
from app.modules.karen.response_validation import (
    ExecutionContractError,
    validate_response_execution,
)

MAX_RESPONSE_CONTEXT_BYTES = 24000


class ResponseContextError(Exception):
    pass


def build_response_context(execution: dict) -> dict:
    """Build a detached response payload from graph results."""

    try:
        validate_response_execution(execution)
    except ExecutionContractError as exc:
        raise ResponseContextError(str(exc)) from exc

    try:
        policy = policy_from_execution(execution)
    except ValueError as exc:
        raise ResponseContextError(str(exc)) from exc

    resolved = execution["resolved"].resolution
    message = execution["message"].strip()

    if not message or len(message) > 2000:
        raise ResponseContextError(
            "Invalid response message"
        )

    payload = {
        "mode": policy.mode,
        "message": message,
    }

    if policy.mode == "company":
        if not resolved.retrieval_query.strip():
            raise ResponseContextError(
                "Missing company query"
            )

        if "company_evidence" not in execution:
            raise ResponseContextError(
                "Company retrieval not executed"
            )

        evidence = execution["company_evidence"]

        if len(evidence) > 5:
            raise ResponseContextError(
                "Company evidence capacity exceeded"
            )

        payload["query"] = resolved.retrieval_query

        payload["company_evidence"] = [
            {
                "point_id": item.point_id,
                "source_id": item.source_id,
                "title": item.title,
                "text": item.text,
                "source_path": item.source_path,
                "revision": item.revision,
            }
            for item in evidence
        ]

    elif policy.mode == "technical":
        candidate = execution["candidate"]
        topic = candidate.active_topic

        if topic is None:
            raise ResponseContextError(
                "Missing selected project"
            )

        if (
            resolved.topic_relation in {"continue", "return"}
            and resolved.target_topic_id != topic.topic_id
        ):
            raise ResponseContextError(
                "Selected project mismatch"
            )

        if resolved.topic_relation not in {
            "new", "continue", "return"
        }:
            raise ResponseContextError(
                "Invalid technical topic relation"
            )

        if "qualification" not in execution:
            raise ResponseContextError(
                "Missing qualification result"
            )

        payload["query"] = resolved.retrieval_query

        payload["project"] = topic.model_dump(
            exclude={"topic_id"},
            mode="json",
        )

        payload["unresolved_evidence"] = [
            item.text
            for item in candidate.unresolved_evidence
            if item.topic_id == topic.topic_id
        ]

        payload["qualification"] = (
            execution["qualification"]
            .qualification.model_dump(mode="json")
        )

        payload["reasoning_basis"] = "preliminary_llm_reasoning"
        payload["response_objective"] = policy.response_objective
        payload["require_service_recommendation"] = (
            policy.require_service_recommendation
        )

        # Matching is an internal qualification decision.
        # Do not expose it as an invitation to sell services.
        payload["qualification"].pop("matched_services")


    elif policy.mode == "clarification":
        qualification = execution.get("qualification")

        if qualification is not None:
            payload["questions"] = list(
                qualification.qualification.questions
            )
        else:
            payload["questions"] = []

    elif policy.mode == "out_of_scope":
        qualification = execution.get("qualification")

        if qualification is None:
            raise ResponseContextError(
                "Missing qualification result"
            )

        payload["scope"] = (
            qualification.qualification.scope
        )

    elif policy.mode == "fact_update":
        if resolved.topic_relation not in {"continue", "return"}:
            raise ResponseContextError(
                "Invalid fact update topic relation"
            )

        try:
            payload["fact_delta"] = build_fact_delta(
                execution["original"],
                execution["candidate"],
                target_topic_id=resolved.target_topic_id,
            )
        except StateDeltaError as exc:
            raise ResponseContextError(str(exc)) from exc

    elif policy.mode == "action":
        payload["intent"] = resolved.intent
        payload["action_status"] = "not_executed"

    if policy.mode in {"technical", "out_of_scope"}:
        catalog = load_service_catalog()

        if policy.mode == "technical":
            by_service = {
                item["service"]: item for item in catalog
            }
            catalog = [
                by_service[name]
                for name in policy.allowed_services
            ]

        payload["approved_services"] = [
            {
                "service": item["service"],
                "description": item["text"],
                "path": item["source_path"],
            }
            for item in catalog
            if item["kind"] == "service"
        ]


    # Raw conversation history is intentionally excluded
    # until domain-aware history selection is implemented.

    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    if (
        len(serialized.encode("utf-8"))
        > MAX_RESPONSE_CONTEXT_BYTES
    ):
        raise ResponseContextError(
            "Response context budget exceeded"
        )

    return json.loads(serialized)
