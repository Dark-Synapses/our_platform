from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.modules.karen.assistant_response import (
    PROMPTS,
    AnswerOnly,
    AssistantResponse,
    validate_response_evidence,
)
from app.modules.karen.response_generation import (
    ResponseGenerationError,
)


def make_response(
    status="not_applicable",
    ids=None,
    answer="Example response",
):
    return AssistantResponse(
        answer=answer,
        evidence_ids=ids or [],
        evidence_status=status,
    )


def company_execution():
    return {
        "company_evidence": [
            SimpleNamespace(point_id="source-1"),
            SimpleNamespace(point_id="source-2"),
        ]
    }


def test_all_response_modes():

    assert set(PROMPTS) == {
        "company",
        "technical",
        "clarification",
        "out_of_scope",
        "fact_update",
        "general",
        "action",
    }


@pytest.mark.parametrize("answer", ["", " ", "\n"])
def test_empty_answer_rejected(answer):

    with pytest.raises(ValidationError):
        make_response(answer=answer)


def test_duplicate_sources_rejected():

    with pytest.raises(ValidationError):
        make_response(
            "supported",
            ["source-1", "source-1"],
        )


@pytest.mark.parametrize(
    "status",
    ["supported", "partial"],
)
def test_valid_company_evidence(status):

    validate_response_evidence(
        make_response(status, ["source-1"]),
        company_execution(),
        "company",
    )


def test_insufficient_company_evidence():

    validate_response_evidence(
        make_response("insufficient"),
        company_execution(),
        "company",
    )


@pytest.mark.parametrize(
    "status,ids",
    [
        ("supported", []),
        ("partial", []),
        ("supported", ["invented-source"]),
        ("partial", ["invented-source"]),
        ("insufficient", ["source-1"]),
        ("not_applicable", []),
    ],
)
def test_invalid_company_evidence(status, ids):

    with pytest.raises(ResponseGenerationError):

        validate_response_evidence(
            make_response(status, ids),
            company_execution(),
            "company",
        )


@pytest.mark.parametrize(
    "mode",
    [
        "technical",
        "clarification",
        "out_of_scope",
        "fact_update",
        "general",
        "action",
    ],
)
def test_non_company_modes(mode):

    validate_response_evidence(
        make_response(),
        {},
        mode,
    )

    with pytest.raises(ResponseGenerationError):

        validate_response_evidence(
            make_response(
                "supported",
                ["source-1"],
            ),
            {},
            mode,
        )


@pytest.mark.parametrize(
    "payload",
    [{"answer": " "}, {"answer": "ok", "evidence_ids": []}],
)
def test_answer_only_rejects_invalid_output(payload):
    with pytest.raises(ValidationError):
        AnswerOnly.model_validate(payload)


def test_evidence_error_code():
    with pytest.raises(ResponseGenerationError) as exc:
        validate_response_evidence(
            make_response("supported", ["unknown"]),
            company_execution(),
            "company",
        )
    assert exc.value.code == "unknown_evidence"
