"""Verify effective resolver context boundaries."""

import json

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.resolver import (
    build_resolution_payload,
)


def make_state(domain=None):
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        problem="PRIVATE_PROBLEM_ALPHA",
        requirements={
            "training": "PRIVATE_DATA_BETA",
        },
        constraints={
            "device": "PRIVATE_DEVICE_ORION",
        },
    )

    second = ProjectTopic(
        title="Synthetic media detection",
        problem="PRIVATE_PROBLEM_GAMMA",
        constraints={
            "latency": "PRIVATE_LATENCY_DELTA",
        },
    )

    focus = None

    if domain is not None:
        focus = ConversationFocus(
            domain=domain,
            subject="Current discussion",
            related_topic_id=(
                first.topic_id
                if domain == "technical"
                else None
            ),
        )

    state = KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
        conversation_focus=focus,
    )

    aliases = {
        "T1": first.topic_id,
        "T2": second.topic_id,
    }

    return state, aliases


@pytest.mark.parametrize(
    "domain",
    ["company", "general", "action"],
)
def test_nontechnical_payload_excludes_details(domain):
    state, aliases = make_state(domain)

    payload = build_resolution_payload(
        state, "What about audio?", aliases
    )

    serialized = json.dumps(payload)

    assert "PRIVATE_" not in serialized
    assert payload["active_topic_id"] is None

    assert len(payload["topics"]) == 2

    for topic in payload["topics"]:
        assert set(topic) == {
            "title",
            "reference_only",
            "topic_id",
        }

        assert topic["reference_only"] is True


def test_technical_payload_loads_selected_details():
    state, aliases = make_state("technical")

    payload = build_resolution_payload(
        state, "What about deployment?", aliases
    )

    serialized = json.dumps(payload)

    assert "PRIVATE_PROBLEM_ALPHA" in serialized
    assert "PRIVATE_DATA_BETA" in serialized
    assert "PRIVATE_DEVICE_ORION" in serialized

    assert "PRIVATE_PROBLEM_GAMMA" not in serialized
    assert "PRIVATE_LATENCY_DELTA" not in serialized

    assert payload["active_topic_id"] == "T1"

    assert (
        payload["conversation_focus"]["related_topic_id"]
        == "T1"
    )


def test_legacy_payload_preserves_existing_behavior():
    state, aliases = make_state()

    payload = build_resolution_payload(
        state, "Continue our project", aliases
    )

    serialized = json.dumps(payload)

    assert "PRIVATE_PROBLEM_ALPHA" in serialized
    assert "PRIVATE_PROBLEM_GAMMA" in serialized

    assert payload["active_topic_id"] == "T1"
    assert "conversation_focus" not in payload


@pytest.mark.parametrize(
    "domain",
    [None, "company", "technical", "general", "action"],
)
def test_payload_does_not_mutate_state(domain):
    state, aliases = make_state(domain)

    before = state.model_dump_json()

    build_resolution_payload(
        state, "Current message", aliases
    )

    assert state.model_dump_json() == before


def test_real_topic_ids_not_exposed_in_project_entries():
    state, aliases = make_state("company")

    payload = build_resolution_payload(
        state, "Current message", aliases
    )

    serialized = json.dumps(payload)

    for topic_id in state.topics:
        assert topic_id not in serialized


def test_conversation_context_preserved():
    state, aliases = make_state("company")

    state.conversation_summary = (
        "Discussing digital forensics services"
    )

    payload = build_resolution_payload(
        state, "What about audio?", aliases
    )

    assert payload["summary"] == (
        "Discussing digital forensics services"
    )

    assert payload["message"] == "What about audio?"
    assert payload["conversation_focus"]["domain"] == "company"
