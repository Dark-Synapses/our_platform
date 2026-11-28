"""Conversation focus lifecycle and memory preservation."""

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.focus_manager import advance_focus
from app.modules.karen.resolver import QueryResolution


def make_state():
    topic = ProjectTopic(
        title="Acoustic anomaly detection",
        constraints={"ram": "137 MB"},
        requirements={
            "training_data": "healthy recordings only",
        },
    )

    return KarenSessionState(
        topics={topic.topic_id: topic},
        active_topic_id=topic.topic_id,
        conversation_focus=ConversationFocus(
            domain="technical",
            subject=topic.title,
            related_topic_id=topic.topic_id,
        ),
    )


def resolution(**overrides):
    return QueryResolution(
        **{
            "intent": "company_information",
            "topic_relation": "none",
            "target_topic_id": None,
            "retrieval_query": "Dark Synapses digital forensics",
            "requires_clarification": False,
            "requires_technical_analysis": False,
            **overrides,
        }
    )


def test_company_focus_preserves_project_memory():
    state = make_state()
    before = state.model_dump_json()

    candidate = advance_focus(
        state, resolution(), "company"
    )

    assert candidate.conversation_focus.domain == "company"
    assert candidate.conversation_focus.related_topic_id is None

    assert candidate.topics == state.topics
    assert candidate.active_topic_id == state.active_topic_id
    assert candidate.revision == state.revision
    assert state.model_dump_json() == before


def test_company_followup_updates_subject():
    state = advance_focus(
        make_state(), resolution(), "company"
    )

    candidate = advance_focus(
        state,
        resolution(
            retrieval_query="Dark Synapses audio forensic services"
        ),
        "company",
    )

    assert candidate.conversation_focus.subject == (
        "Dark Synapses audio forensic services"
    )


@pytest.mark.parametrize(
    "route",
    ["technical", "fact_update"],
)
def test_return_to_technical_focus(route):
    state = advance_focus(
        make_state(), resolution(), "company"
    )

    candidate = advance_focus(
        state,
        resolution(
            intent="technical_consultation",
            topic_relation="continue",
            target_topic_id=state.active_topic_id,
            retrieval_query="Acoustic deployment requirements",
            requires_technical_analysis=route == "technical",
        ),
        route,
    )

    assert candidate.conversation_focus.domain == "technical"

    assert (
        candidate.conversation_focus.related_topic_id
        == state.active_topic_id
    )

    assert candidate.topics == state.topics


@pytest.mark.parametrize(
    "route",
    ["general", "clarify"],
)
def test_nontransition_routes_preserve_focus(route):
    state = make_state()

    candidate = advance_focus(
        state, resolution(), route
    )

    assert candidate == state
    assert candidate is not state


def test_clarification_never_changes_focus():
    state = make_state()

    candidate = advance_focus(
        state,
        resolution(requires_clarification=True),
        "company",
    )

    assert candidate == state


def test_action_focus_preserves_project():
    state = make_state()

    candidate = advance_focus(
        state,
        resolution(
            intent="contact",
            retrieval_query="Dark Synapses contact information",
        ),
        "action",
    )

    assert candidate.conversation_focus.domain == "action"
    assert candidate.topics == state.topics
    assert candidate.active_topic_id == state.active_topic_id
    assert candidate.pending_action == state.pending_action


def test_first_company_turn_creates_focus():
    state = KarenSessionState()

    candidate = advance_focus(
        state, resolution(), "company"
    )

    assert candidate.conversation_focus.domain == "company"
    assert state.conversation_focus is None


def test_technical_focus_without_project_rejected():
    with pytest.raises(
        ValueError,
        match="Technical focus requires active topic",
    ):
        advance_focus(
            KarenSessionState(),
            resolution(),
            "technical",
        )


def test_empty_company_subject_rejected():
    with pytest.raises(
        ValueError,
        match="Company focus requires subject",
    ):
        advance_focus(
            make_state(),
            resolution(retrieval_query=""),
            "company",
        )


def test_focus_json_roundtrip():
    candidate = advance_focus(
        make_state(), resolution(), "company"
    )

    restored = KarenSessionState.model_validate_json(
        candidate.model_dump_json()
    )

    assert restored == candidate
