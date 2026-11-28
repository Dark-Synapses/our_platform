"""Pure conversational focus transitions."""

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
)
from app.modules.karen.graph import Route
from app.modules.karen.resolver import QueryResolution


def advance_focus(
    state: KarenSessionState,
    resolution: QueryResolution,
    route: Route,
) -> KarenSessionState:
    """Return a validated candidate without persisting changes."""

    candidate = KarenSessionState.model_validate_json(
        state.model_dump_json()
    )

    if resolution.requires_clarification:
        return candidate

    if route in {"general", "clarify"}:
        return candidate

    if route in {"technical", "fact_update"}:
        topic = candidate.active_topic

        if topic is None:
            raise ValueError("Technical focus requires active topic")

        focus = ConversationFocus(
            domain="technical",
            subject=topic.title,
            related_topic_id=topic.topic_id,
        )

    elif route == "company":
        subject = resolution.retrieval_query.strip()

        if not subject:
            raise ValueError("Company focus requires subject")

        focus = ConversationFocus(
            domain="company",
            subject=subject,
        )

    elif route == "action":
        focus = ConversationFocus(
            domain="action",
            subject=(
                resolution.retrieval_query.strip()
                or resolution.intent
            ),
        )

    else:
        raise ValueError("Unknown focus transition route")

    payload = candidate.model_dump()
    payload["conversation_focus"] = focus.model_dump()

    candidate = KarenSessionState.model_validate(payload)

    if len(candidate.model_dump_json().encode()) > 65536:
        raise ValueError("Session state too large")

    return candidate
