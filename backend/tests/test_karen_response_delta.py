import pytest

from app.modules.karen.context import (
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.response_delta import (
    StateDeltaError,
    build_fact_delta,
)


@pytest.fixture
def states():
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        requirements={
            "training_data": "Healthy recordings only",
        },
        constraints={
            "ram_limit": "128 MB",
        },
    )

    second = ProjectTopic(
        title="PRIVATE_OTHER_PROJECT",
        constraints={
            "device": "PRIVATE_OTHER_DEVICE",
        },
    )

    original = KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
    )

    candidate = original.model_copy(deep=True)

    return original, candidate, first.topic_id, second.topic_id


def delta(states):
    original, candidate, target, _ = states

    return build_fact_delta(
        original,
        candidate,
        target_topic_id=target,
    )


def test_updated_constraint(states):
    _, candidate, target, _ = states

    candidate.topics[target].constraints["ram_limit"] = "512 MB"

    result = delta(states)

    assert result["changes"] == [{
        "section": "constraints",
        "key": "ram_limit",
        "operation": "updated",
        "before": "128 MB",
        "after": "512 MB",
    }]


def test_added_constraint(states):
    _, candidate, target, _ = states

    candidate.topics[target].constraints["latency"] = "40 ms"

    assert delta(states)["changes"] == [{
        "section": "constraints",
        "key": "latency",
        "operation": "added",
        "before": None,
        "after": "40 ms",
    }]


def test_removed_constraint(states):
    _, candidate, target, _ = states

    del candidate.topics[target].constraints["ram_limit"]

    assert delta(states)["changes"] == [{
        "section": "constraints",
        "key": "ram_limit",
        "operation": "removed",
        "before": "128 MB",
        "after": None,
    }]


def test_unchanged_state_has_no_delta(states):
    result = delta(states)

    assert result["changes"] == []
    assert result["topic_switched"] is False


def test_multiple_fact_updates(states):
    _, candidate, target, _ = states

    topic = candidate.topics[target]

    topic.constraints["ram_limit"] = "512 MB"
    topic.constraints["latency"] = "40 ms"
    topic.requirements["deployment"] = "Offline"

    changes = delta(states)["changes"]

    assert len(changes) == 3

    assert {item["key"] for item in changes} == {
        "ram_limit",
        "latency",
        "deployment",
    }


def test_project_title_update(states):
    _, candidate, target, _ = states

    candidate.topics[target].title = "Industrial acoustic monitoring"

    assert delta(states)["changes"] == [{
        "section": "title",
        "key": None,
        "operation": "updated",
        "before": "Acoustic anomaly detection",
        "after": "Industrial acoustic monitoring",
    }]


def test_navigation_without_fact_changes(states):
    original, candidate, target, other = states

    original.active_topic_id = other

    result = delta(states)

    assert result["topic_switched"] is True
    assert result["changes"] == []
    assert candidate.active_topic_id == target


def test_unrelated_project_mutation_rejected(states):
    _, candidate, _, other = states

    candidate.topics[other].constraints["device"] = "changed"

    with pytest.raises(
        StateDeltaError,
        match="Unrelated project modified",
    ):
        delta(states)


def test_unrelated_project_removed_rejected(states):
    _, candidate, _, other = states

    del candidate.topics[other]

    with pytest.raises(
        StateDeltaError,
        match="Unexpected topic inventory change",
    ):
        delta(states)


def test_unexpected_new_project_rejected(states):
    _, candidate, _, _ = states

    new = ProjectTopic(title="Unexpected project")
    candidate.topics[new.topic_id] = new

    with pytest.raises(
        StateDeltaError,
        match="Unexpected topic inventory change",
    ):
        delta(states)


def test_wrong_active_topic_rejected(states):
    _, candidate, _, other = states

    candidate.active_topic_id = other

    with pytest.raises(
        StateDeltaError,
        match="Active topic mismatch",
    ):
        delta(states)


def test_session_mismatch_rejected(states):
    _, candidate, _, _ = states

    candidate.session_id = KarenSessionState().session_id

    with pytest.raises(
        StateDeltaError,
        match="Session identity mismatch",
    ):
        delta(states)


def test_revision_mismatch_rejected(states):
    _, candidate, _, _ = states

    candidate.revision += 1

    with pytest.raises(
        StateDeltaError,
        match="Session revision mismatch",
    ):
        delta(states)


def test_delta_never_claims_persistence(states):
    _, candidate, target, _ = states

    candidate.topics[target].constraints["ram_limit"] = "512 MB"

    assert delta(states)["persistence_status"] == "not_committed"


def test_delta_does_not_mutate_states(states):
    original, candidate, _, _ = states

    before_original = original.model_dump_json()
    before_candidate = candidate.model_dump_json()

    delta(states)

    assert original.model_dump_json() == before_original
    assert candidate.model_dump_json() == before_candidate


def test_delta_excludes_unrelated_project_data(states):
    import json

    _, candidate, target, _ = states

    candidate.topics[target].constraints["ram_limit"] = "512 MB"

    serialized = json.dumps(delta(states))

    assert "PRIVATE_OTHER_" not in serialized
    assert "Healthy recordings only" not in serialized
