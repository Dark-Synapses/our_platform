"""Catalog-grounded qualification service matching."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.modules.karen.context import KarenSessionState, ProjectTopic
from app.modules.karen.llm import LLMResult
from app.modules.karen.qualification import (
    Qualification,
    QualificationError,
    load_service_catalog,
    qualify,
)

SERVICES = [
    "AI Services",
    "Cybersecurity",
    "AI Security",
    "AI-Powered Security",
    "Digital Forensics",
]


def payload(**overrides):
    return {
        "scope": "IN_SCOPE",
        "assessment": "ENGINEERING_REQUIRED",
        "rationale": "Preliminary assessment.",
        "questions": [],
        "matched_services": ["AI Services"],
        **overrides,
    }


def test_authoritative_catalog():
    assert {
        item["service"] for item in load_service_catalog()
    } == set(SERVICES)


@pytest.mark.parametrize("service", SERVICES)
def test_supported_service(service):
    result = Qualification.model_validate(
        payload(matched_services=[service])
    )
    assert result.matched_services == [service]


def test_primary_service_order_preserved():
    services = ["AI Security", "Cybersecurity"]
    result = Qualification.model_validate(
        payload(matched_services=services)
    )
    assert result.matched_services == services


@pytest.mark.parametrize("services", [
    [],
    ["Invented Service"],
    ["AI Services", "AI Services"],
    ["AI Services", "AI Security", "Cybersecurity"],
    ["ai services"],
    [" AI Services"],
    [123],
    None,
    "AI Services",
])
def test_invalid_service_matches(services):
    with pytest.raises(ValidationError):
        Qualification.model_validate(
            payload(matched_services=services)
        )


def test_missing_service_field_rejected():
    data = payload()
    del data["matched_services"]

    with pytest.raises(ValidationError):
        Qualification.model_validate(data)


@pytest.mark.parametrize("scope", [
    "IN_SCOPE", "PARTIALLY_IN_SCOPE",
])
@pytest.mark.parametrize("assessment", [
    "ENGINEERING_REQUIRED",
    "RESEARCH_REQUIRED",
    "FEASIBILITY_STUDY_REQUIRED",
])
def test_proceeding_assessment_requires_match(scope, assessment):
    with pytest.raises(ValidationError):
        Qualification.model_validate(payload(
            scope=scope,
            assessment=assessment,
            matched_services=[],
        ))


@pytest.mark.parametrize("scope,assessment,questions", [
    ("OUT_OF_SCOPE", "NOT_APPLICABLE", []),
    (
        "NEEDS_CLARIFICATION",
        "INSUFFICIENT_REQUIREMENTS",
        ["What is the application?"],
    ),
    (
        "IN_SCOPE",
        "INSUFFICIENT_REQUIREMENTS",
        ["What data is available?"],
    ),
    (
        "PARTIALLY_IN_SCOPE",
        "INSUFFICIENT_REQUIREMENTS",
        ["What is the technical requirement?"],
    ),
])
@pytest.mark.parametrize("has_match", [True, False])
def test_blocked_assessment(scope, assessment, questions, has_match):
    data = payload(
        scope=scope,
        assessment=assessment,
        questions=questions,
        matched_services=["AI Services"] if has_match else [],
    )

    if has_match:
        with pytest.raises(ValidationError):
            Qualification.model_validate(data)
    else:
        result = Qualification.model_validate(data)
        assert result.matched_services == []


def test_optional_question_does_not_block_matching():
    result = Qualification.model_validate(payload(
        questions=["What hardware is available?"],
    ))
    assert result.matched_services == ["AI Services"]


def test_schema_requires_service_matches():
    schema = Qualification.model_json_schema()
    assert "matched_services" in schema["required"]
    assert schema["properties"]["matched_services"]["maxItems"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("valid", [True, False])
async def test_provider_service_matching_boundary(valid):
    topic = ProjectTopic(title="Industrial anomaly detection")
    state = KarenSessionState(
        topics={topic.topic_id: topic},
        active_topic_id=topic.topic_id,
    )
    before = state.model_dump_json()

    data = payload(
        matched_services=[
            "AI Services" if valid else "Invented Service"
        ]
    )

    llm = SimpleNamespace(
        generate=AsyncMock(return_value=LLMResult(
            json.dumps(data), 100, 50, 150, "test",
        ))
    )

    if valid:
        result = await qualify(
            llm, state, "Detect industrial anomalies."
        )
        assert result.qualification.matched_services == [
            "AI Services"
        ]
        assert result.usage.total_tokens == 150
    else:
        with pytest.raises(QualificationError):
            await qualify(
                llm, state, "Detect industrial anomalies."
            )

    llm.generate.assert_awaited_once()
    assert state.model_dump_json() == before
