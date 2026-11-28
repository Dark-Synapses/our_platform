"""Context selection and project memory isolation."""

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.context_selection import select_context


def make_state(domain=None, related=None):
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        constraints={"ram": "137 MB"},
    )

    second = ProjectTopic(
        title="Synthetic media detection",
        constraints={"latency": "100 ms"},
    )

    focus = None

    if domain is not None:
        topic_id = None

        if domain == "technical":
            topic_id = (
                second.topic_id
                if related == "second"
                else first.topic_id
            )

        focus = ConversationFocus(
            domain=domain,
            subject="Current discussion",
            related_topic_id=topic_id,
        )

    state = KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
        conversation_focus=focus,
    )

    return state, first, second


def test_legacy_context_preserved():
    state, first, second = make_state()

    selection = select_context(state)

    assert selection.mode == "legacy"

    assert set(selection.detailed_topic_ids) == {
        first.topic_id,
        second.topic_id,
    }

    assert (
        selection.effective_active_topic_id
        == first.topic_id
    )


@pytest.mark.parametrize(
    "domain",
    ["company", "general", "action"],
)
def test_nontechnical_context_excludes_project_details(domain):
    state, first, second = make_state(domain)

    selection = select_context(state)

    assert selection.mode == "conversation_only"
    assert selection.detailed_topic_ids == ()
    assert selection.effective_active_topic_id is None

    assert set(selection.reference_topic_ids) == {
        first.topic_id,
        second.topic_id,
    }


def test_technical_focus_selects_relevant_project():
    state, first, second = make_state(
        "technical",
        related="second",
    )

    selection = select_context(state)

    assert selection.mode == "selected_project"
    assert selection.detailed_topic_ids == (second.topic_id,)

    assert (
        selection.effective_active_topic_id
        == second.topic_id
    )

    assert state.active_topic_id == first.topic_id


def test_validated_project_switch_from_company():
    state, first, second = make_state("company")

    selection = select_context(
        state,
        requested_topic_id=second.topic_id,
    )

    assert selection.mode == "selected_project"
    assert selection.detailed_topic_ids == (second.topic_id,)

    assert state.conversation_focus.domain == "company"
    assert state.active_topic_id == first.topic_id


def test_validated_switch_between_technical_projects():
    state, first, second = make_state("technical")

    selection = select_context(
        state,
        requested_topic_id=second.topic_id,
    )

    assert selection.detailed_topic_ids == (second.topic_id,)
    assert first.topic_id not in selection.detailed_topic_ids


def test_unknown_requested_topic_rejected():
    state, _, _ = make_state("company")

    with pytest.raises(ValueError, match="Unknown requested topic"):
        select_context(
            state,
            requested_topic_id="unknown-topic",
        )


@pytest.mark.parametrize(
    "domain",
    [None, "company", "technical", "general", "action"],
)
def test_selection_never_mutates_session(domain):
    state, _, _ = make_state(domain)

    before = state.model_dump_json()

    select_context(state)

    assert state.model_dump_json() == before


def test_empty_legacy_session():
    selection = select_context(KarenSessionState())

    assert selection.mode == "legacy"
    assert selection.reference_topic_ids == ()
    assert selection.detailed_topic_ids == ()
    assert selection.effective_active_topic_id is None


def test_empty_company_session():
    state = KarenSessionState(
        conversation_focus=ConversationFocus(
            domain="company",
            subject="Digital forensics",
        )
    )

    selection = select_context(state)

    assert selection.mode == "conversation_only"
    assert selection.reference_topic_ids == ()
    assert selection.detailed_topic_ids == ()
    assert selection.effective_active_topic_id is None
