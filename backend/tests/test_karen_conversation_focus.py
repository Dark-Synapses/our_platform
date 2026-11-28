"""Structured conversational focus contracts."""

import pytest
from pydantic import ValidationError

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)


def project_state():
    topic = ProjectTopic(
        title="Industrial acoustic anomaly detection",
        requirements={
            "training_data": "healthy recordings only"
        },
        constraints={"ram": "137 MB"},
    )

    state = KarenSessionState(
        topics={topic.topic_id: topic},
        active_topic_id=topic.topic_id,
    )

    return state, topic


def test_legacy_state_without_focus():
    state, _ = project_state()

    payload = state.model_dump()
    payload.pop("conversation_focus")

    restored = KarenSessionState.model_validate(payload)

    assert restored.conversation_focus is None
    assert restored.topics == state.topics
    assert restored.active_topic_id == state.active_topic_id


@pytest.mark.parametrize(
    "domain",
    ["company", "general", "action"],
)
def test_nontechnical_focus(domain):
    focus = ConversationFocus(
        domain=domain,
        subject="Current conversation",
    )

    assert focus.related_topic_id is None


def test_company_focus_preserves_active_project():
    state, topic = project_state()

    payload = state.model_dump()

    payload["conversation_focus"] = {
        "domain": "company",
        "subject": "Digital forensics services",
        "related_topic_id": None,
    }

    candidate = KarenSessionState.model_validate(payload)

    assert candidate.active_topic_id == topic.topic_id
    assert candidate.topics == state.topics
    assert candidate.conversation_focus.domain == "company"
    assert state.conversation_focus is None


def test_technical_focus_requires_topic():
    with pytest.raises(ValidationError):
        ConversationFocus(
            domain="technical",
            subject="Technical discussion",
        )


def test_technical_focus_valid_reference():
    state, topic = project_state()

    payload = state.model_dump()

    payload["conversation_focus"] = {
        "domain": "technical",
        "subject": "Deployment requirements",
        "related_topic_id": topic.topic_id,
    }

    candidate = KarenSessionState.model_validate(payload)

    assert (
        candidate.conversation_focus.related_topic_id
        == topic.topic_id
    )


def test_unknown_focus_topic_rejected():
    with pytest.raises(ValidationError):
        KarenSessionState(
            conversation_focus=ConversationFocus(
                domain="technical",
                subject="Deployment",
                related_topic_id="unknown-topic",
            )
        )


@pytest.mark.parametrize(
    "domain",
    ["company", "general", "action"],
)
def test_nontechnical_focus_rejects_topic(domain):
    with pytest.raises(ValidationError):
        ConversationFocus(
            domain=domain,
            subject="Current discussion",
            related_topic_id="topic-01",
        )


@pytest.mark.parametrize(
    "subject",
    ["", "   ", "x" * 1001],
)
def test_invalid_subject_rejected(subject):
    with pytest.raises(ValidationError):
        ConversationFocus(
            domain="company",
            subject=subject,
        )


def test_invalid_domain_rejected():
    with pytest.raises(ValidationError):
        ConversationFocus(
            domain="unknown",
            subject="Discussion",
        )


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        ConversationFocus(
            domain="company",
            subject="Digital forensics",
            arbitrary_field="invalid",
        )


def test_focus_json_roundtrip():
    state, topic = project_state()

    payload = state.model_dump()

    payload["conversation_focus"] = {
        "domain": "company",
        "subject": "Digital forensics services",
        "related_topic_id": None,
    }

    candidate = KarenSessionState.model_validate(payload)

    restored = KarenSessionState.model_validate_json(
        candidate.model_dump_json()
    )

    assert restored == candidate
    assert restored.active_topic_id == topic.topic_id


def test_focus_independent_of_active_topic():
    state, first = project_state()

    second = ProjectTopic(
        title="Synthetic media detection"
    )

    payload = state.model_dump()

    payload["topics"][second.topic_id] = second.model_dump()

    payload["conversation_focus"] = {
        "domain": "technical",
        "subject": "Discussing another stored project",
        "related_topic_id": second.topic_id,
    }

    candidate = KarenSessionState.model_validate(payload)

    assert candidate.active_topic_id == first.topic_id

    assert (
        candidate.conversation_focus.related_topic_id
        == second.topic_id
    )
