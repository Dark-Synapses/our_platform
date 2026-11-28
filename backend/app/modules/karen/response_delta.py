"""Deterministic project state comparison.

A candidate delta does not imply successful persistence.
"""

from app.modules.karen.context import KarenSessionState


class StateDeltaError(Exception):
    pass


def build_fact_delta(
    original: KarenSessionState,
    candidate: KarenSessionState,
    *,
    target_topic_id: str,
) -> dict:

    if original.session_id != candidate.session_id:
        raise StateDeltaError("Session identity mismatch")

    if original.revision != candidate.revision:
        raise StateDeltaError("Session revision mismatch")

    if not target_topic_id:
        raise StateDeltaError("Missing target topic")

    if candidate.active_topic_id != target_topic_id:
        raise StateDeltaError("Active topic mismatch")

    if target_topic_id not in original.topics:
        raise StateDeltaError("Unknown original topic")

    if set(original.topics) != set(candidate.topics):
        raise StateDeltaError("Unexpected topic inventory change")

    for topic_id in original.topics:
        if topic_id == target_topic_id:
            continue

        if original.topics[topic_id] != candidate.topics[topic_id]:
            raise StateDeltaError("Unrelated project modified")

    before = original.topics[target_topic_id].model_dump(
        mode="json"
    )

    after = candidate.topics[target_topic_id].model_dump(
        mode="json"
    )

    changes = []

    for section in (
        "title",
        "problem",
        "requirements",
        "constraints",
        "decisions",
        "open_questions",
    ):
        previous = before[section]
        current = after[section]

        if previous == current:
            continue

        if isinstance(previous, dict) and isinstance(current, dict):

            for key in sorted(set(previous) | set(current)):

                if key not in previous:
                    operation = "added"

                elif key not in current:
                    operation = "removed"

                elif previous[key] != current[key]:
                    operation = "updated"

                else:
                    continue

                changes.append({
                    "section": section,
                    "key": key,
                    "operation": operation,
                    "before": previous.get(key),
                    "after": current.get(key),
                })

        else:
            changes.append({
                "section": section,
                "key": None,
                "operation": "updated",
                "before": previous,
                "after": current,
            })

    return {
        "project_title": after["title"],
        "topic_switched": (
            original.active_topic_id != target_topic_id
        ),
        "changes": changes,
        "persistence_status": "not_committed",
    }
