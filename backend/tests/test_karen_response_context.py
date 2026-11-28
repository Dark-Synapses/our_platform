import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.modules.karen.context import (
    ConversationTurn,
    KarenSessionState,
    ProjectTopic,
    UnresolvedEvidence,
)
from app.modules.karen.qualification import Qualification
from app.modules.karen.resolver import QueryResolution
from app.modules.karen.response_context import (
    ResponseContextError,
    build_response_context,
)
from app.modules.karen.retrieval import Evidence


def make_execution(route="company"):
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        requirements={
            "training_data": "Healthy recordings only",
        },
        constraints={
            "ram_limit": "PRIVATE_RAM_137",
        },
    )

    second = ProjectTopic(
        title="PRIVATE_PROJECT_ZEBRA",
        constraints={
            "device": "PRIVATE_DEVICE_ORION",
        },
    )

    state = KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
        recent_messages=[
            ConversationTurn(
                role="user",
                content="PRIVATE_HISTORY_MARKER",
            )
        ],
        conversation_summary="PRIVATE_SUMMARY_MARKER",
        unresolved_evidence=[
            UnresolvedEvidence(
                topic_id=first.topic_id,
                text="Selected project unresolved evidence",
            ),
            UnresolvedEvidence(
                topic_id=second.topic_id,
                text="PRIVATE_OTHER_EVIDENCE",
            ),
        ],
    )

    intents = {
        "company": "company_information",
        "technical": "technical_consultation",
        "fact_update": "technical_consultation",
        "clarify": "unclear",
        "general": "general_conversation",
        "action": "contact",
    }

    technical = route in {"technical", "fact_update"}

    resolution = QueryResolution(
        intent=intents[route],
        topic_relation="continue" if technical else "none",
        target_topic_id=first.topic_id if technical else None,
        retrieval_query=(
            "Acoustic anomaly detection methods"
            if technical
            else "Dark Synapses services"
        ),
        requires_clarification=route == "clarify",
        requires_technical_analysis=route == "technical",
        response_objective=(
            "technical_guidance" if route == "technical" else None
        ),
    )

    execution = {
        "route": route,
        "message": "Current user request",
        "resolved": SimpleNamespace(resolution=resolution),
        "original": state,
        "candidate": state.model_copy(deep=True),
    }

    if route == "company":
        execution["company_evidence"] = [
            Evidence(
                point_id="point-1",
                source_id="service:ai",
                title="AI Services",
                text="AI development and automation",
                source_path="/services",
                revision="revision-1",
                dense_score=0.7,
                fusion_score=0.03,
            )
        ]

    if route == "technical":
        execution["qualification_route"] = "proceed"
        execution["qualification"] = SimpleNamespace(
            qualification=Qualification(
                scope="IN_SCOPE",
                assessment="RESEARCH_REQUIRED",
                rationale="Technical research is needed.",
                questions=[],
                matched_services=["AI Services"],
            )
        )

    return execution


def test_company_context_excludes_private_projects():
    payload = build_response_context(make_execution())

    assert payload["mode"] == "company"
    assert payload["query"] == "Dark Synapses services"
    assert len(payload["company_evidence"]) == 1
    assert "PRIVATE_" not in json.dumps(payload)
    assert "project" not in payload
    assert "qualification" not in payload
    assert "technical_evidence" not in payload


def test_company_context_preserves_source_identity():
    source = build_response_context(
        make_execution()
    )["company_evidence"][0]

    assert source["point_id"] == "point-1"
    assert source["source_id"] == "service:ai"
    assert source["source_path"] == "/services"
    assert source["revision"] == "revision-1"
    assert "dense_score" not in source
    assert "fusion_score" not in source


def test_company_retrieval_must_be_executed():
    execution = make_execution()
    del execution["company_evidence"]

    with pytest.raises(
        ResponseContextError,
        match="Company retrieval not executed",
    ):
        build_response_context(execution)


def test_empty_company_evidence_is_explicit():
    execution = make_execution()
    execution["company_evidence"] = []

    assert build_response_context(
        execution
    )["company_evidence"] == []


def test_company_evidence_capacity():
    execution = make_execution()
    item = execution["company_evidence"][0]

    execution["company_evidence"] = [
        replace(item, point_id=f"point-{i}")
        for i in range(6)
    ]

    with pytest.raises(
        ResponseContextError,
        match="Company evidence capacity exceeded",
    ):
        build_response_context(execution)


def test_technical_context_loads_selected_project_only():
    payload = build_response_context(
        make_execution("technical")
    )

    assert payload["mode"] == "technical"
    assert payload["project"]["constraints"] == {
        "ram_limit": "PRIVATE_RAM_137",
    }

    assert payload["unresolved_evidence"] == [
        "Selected project unresolved evidence",
    ]

    for marker in [
        "PRIVATE_PROJECT_ZEBRA",
        "PRIVATE_DEVICE_ORION",
        "PRIVATE_OTHER_EVIDENCE",
        "PRIVATE_HISTORY_MARKER",
        "PRIVATE_SUMMARY_MARKER",
    ]:
        assert marker not in json.dumps(payload)

    assert "company_evidence" not in payload
    assert "topic_id" not in payload["project"]


def test_technical_context_has_no_fabricated_research():
    payload = build_response_context(
        make_execution("technical")
    )

    assert "technical_evidence" not in payload
    assert payload["reasoning_basis"] == "preliminary_llm_reasoning"


def test_technical_context_rejects_topic_mismatch():
    execution = make_execution("technical")

    execution["resolved"].resolution.target_topic_id = (
        "unknown-topic"
    )

    with pytest.raises(
        ResponseContextError,
        match="Selected project mismatch",
    ):
        build_response_context(execution)


def test_technical_context_requires_selected_project():
    execution = make_execution("technical")
    execution["candidate"].active_topic_id = None

    with pytest.raises(
        ResponseContextError,
        match="Missing selected project",
    ):
        build_response_context(execution)


def test_technical_context_requires_qualification():
    execution = make_execution("technical")
    del execution["qualification"]

    with pytest.raises(
        ResponseContextError,
        match="Missing qualification result",
    ):
        build_response_context(execution)


def test_qualification_clarification():
    execution = make_execution("technical")
    execution["qualification_route"] = "clarification"

    execution["qualification"] = SimpleNamespace(
        qualification=Qualification(
            scope="NEEDS_CLARIFICATION",
            assessment="INSUFFICIENT_REQUIREMENTS",
            rationale="More details are required.",
            questions=["What sampling rate is available?"],
            matched_services=[],
        )
    )

    payload = build_response_context(execution)

    assert payload["mode"] == "clarification"
    assert payload["questions"] == [
        "What sampling rate is available?",
    ]
    assert "project" not in payload
    assert "technical_evidence" not in payload


def test_out_of_scope_context():
    execution = make_execution("technical")
    execution["qualification_route"] = "out_of_scope"

    execution["qualification"] = SimpleNamespace(
        qualification=Qualification(
            scope="OUT_OF_SCOPE",
            assessment="NOT_APPLICABLE",
            rationale="Outside the supported scope.",
            questions=[],
            matched_services=[],
        )
    )

    payload = build_response_context(execution)

    assert payload["mode"] == "out_of_scope"
    assert payload["scope"] == "OUT_OF_SCOPE"
    assert len(payload["approved_services"]) == 5
    assert "project" not in payload
    assert "technical_evidence" not in payload


@pytest.mark.parametrize(
    "route,mode",
    [
        ("clarify", "clarification"),
        ("general", "general"),
        ("action", "action"),
    ],
)
def test_nontechnical_context_isolation(route, mode):
    payload = build_response_context(
        make_execution(route)
    )

    assert payload["mode"] == mode
    assert "PRIVATE_" not in json.dumps(payload)
    assert "project" not in payload
    assert "company_evidence" not in payload


def test_action_context_cannot_claim_execution():
    payload = build_response_context(
        make_execution("action")
    )

    assert payload["action_status"] == "not_executed"
    assert payload["intent"] == "contact"


def test_fact_update_context_contains_actual_delta():
    execution = make_execution("fact_update")

    execution["candidate"].active_topic.constraints[
        "ram_limit"
    ] = "512 MB"

    payload = build_response_context(execution)

    assert payload["mode"] == "fact_update"

    assert payload["fact_delta"]["changes"] == [{
        "section": "constraints",
        "key": "ram_limit",
        "operation": "updated",
        "before": "PRIVATE_RAM_137",
        "after": "512 MB",
    }]

    assert payload["fact_delta"][
        "persistence_status"
    ] == "not_committed"

    assert "PRIVATE_OTHER_" not in json.dumps(payload)
    assert "PRIVATE_PROJECT_ZEBRA" not in json.dumps(payload)
    assert "PRIVATE_DEVICE_ORION" not in json.dumps(payload)

    assert "company_evidence" not in payload
    assert "technical_evidence" not in payload
    assert "project" not in payload


def test_fact_update_context_without_changes():
    payload = build_response_context(
        make_execution("fact_update")
    )

    assert payload["fact_delta"]["changes"] == []


def test_fact_update_context_rejects_wrong_target():
    execution = make_execution("fact_update")

    execution["resolved"].resolution.target_topic_id = (
        "invalid-topic"
    )

    with pytest.raises(
        ResponseContextError,
        match="Active topic mismatch",
    ):
        build_response_context(execution)



def test_response_context_is_detached():
    execution = make_execution("technical")

    original = execution["original"].model_dump_json()
    candidate = execution["candidate"].model_dump_json()

    payload = build_response_context(execution)

    payload["project"]["constraints"]["ram_limit"] = (
        "modified"
    )

    assert execution["original"].model_dump_json() == original
    assert execution["candidate"].model_dump_json() == candidate


@pytest.mark.parametrize(
    "message",
    ["", "   ", "x" * 2001],
)
def test_invalid_response_message(message):
    execution = make_execution()
    execution["message"] = message

    with pytest.raises(
        ResponseContextError,
        match="Invalid response message",
    ):
        build_response_context(execution)


def test_response_context_budget():
    execution = make_execution()

    execution["company_evidence"] = [
        replace(
            execution["company_evidence"][0],
            text="x" * 25000,
        )
    ]

    with pytest.raises(
        ResponseContextError,
        match="Response context budget exceeded",
    ):
        build_response_context(execution)



def test_contract_session_mismatch():
    execution = make_execution()

    execution["candidate"].session_id = (
        KarenSessionState().session_id
    )

    with pytest.raises(
        ResponseContextError,
        match="Session identity mismatch",
    ):
        build_response_context(execution)


def test_contract_revision_mismatch():
    execution = make_execution()
    execution["candidate"].revision += 1

    with pytest.raises(
        ResponseContextError,
        match="Session revision mismatch",
    ):
        build_response_context(execution)


@pytest.mark.parametrize(
    "field",
    ["original", "candidate", "resolved", "message", "route"],
)
def test_contract_missing_execution_fields(field):
    execution = make_execution()
    del execution[field]

    with pytest.raises(
        ResponseContextError,
        match="Incomplete execution result",
    ):
        build_response_context(execution)


def test_contract_qualification_outcome_mismatch():
    execution = make_execution("technical")

    execution["qualification_route"] = "out_of_scope"

    with pytest.raises(
        ResponseContextError,
        match="Qualification outcome mismatch",
    ):
        build_response_context(execution)


def test_contract_unexpected_qualification():
    execution = make_execution("company")

    execution["qualification"] = (
        make_execution("technical")["qualification"]
    )

    with pytest.raises(
        ResponseContextError,
        match="Unexpected qualification result",
    ):
        build_response_context(execution)


def test_contract_duplicate_evidence():
    execution = make_execution()

    execution["company_evidence"] *= 2

    with pytest.raises(
        ResponseContextError,
        match="Duplicate company evidence",
    ):
        build_response_context(execution)


@pytest.mark.parametrize(
    "field",
    [
        "point_id",
        "source_id",
        "title",
        "text",
        "source_path",
        "revision",
    ],
)
def test_contract_incomplete_evidence(field):
    execution = make_execution()

    execution["company_evidence"] = [
        replace(
            execution["company_evidence"][0],
            **{field: " "},
        )
    ]

    with pytest.raises(
        ResponseContextError,
        match="Incomplete company evidence",
    ):
        build_response_context(execution)


def test_contract_invalid_evidence_item():
    execution = make_execution()

    execution["company_evidence"] = [
        {"text": "Unvalidated evidence"}
    ]

    with pytest.raises(
        ResponseContextError,
        match="Invalid company evidence item",
    ):
        build_response_context(execution)


def test_contract_invalid_evidence_collection():
    execution = make_execution()

    execution["company_evidence"] = None

    with pytest.raises(
        ResponseContextError,
        match="Invalid company evidence collection",
    ):
        build_response_context(execution)


@pytest.mark.parametrize(
    "route",
    ["technical", "fact_update", "company", "action"],
)
def test_contract_route_intent_mismatch(route):
    execution = make_execution(route)

    execution["resolved"].resolution.intent = (
        "general_conversation"
    )

    with pytest.raises(
        ResponseContextError,
        match="Route and intent mismatch",
    ):
        build_response_context(execution)


def test_contract_unresolved_clarification():
    execution = make_execution()

    execution["resolved"].resolution.requires_clarification = True

    with pytest.raises(
        ResponseContextError,
        match="Unresolved clarification requirement",
    ):
        build_response_context(execution)


def test_contract_technical_query_required():
    execution = make_execution("technical")

    execution["resolved"].resolution.retrieval_query = ""

    with pytest.raises(
        ResponseContextError,
        match="Missing technical query",
    ):
        build_response_context(execution)


def test_contract_technical_analysis_not_requested():
    execution = make_execution("technical")

    execution["resolved"].resolution.requires_technical_analysis = False

    with pytest.raises(
        ResponseContextError,
        match="Technical analysis not requested",
    ):
        build_response_context(execution)


def test_contract_fact_update_requires_analysis():
    execution = make_execution("fact_update")

    execution["resolved"].resolution.requires_technical_analysis = True

    with pytest.raises(
        ResponseContextError,
        match="Fact update requires technical analysis",
    ):
        build_response_context(execution)
