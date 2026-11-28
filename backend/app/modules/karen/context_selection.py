"""Select effective project context without mutating session memory."""

from dataclasses import dataclass
from typing import Literal

from app.modules.karen.context import KarenSessionState

SelectionMode = Literal[
    "legacy",
    "conversation_only",
    "selected_project",
]


@dataclass(frozen=True)
class ContextSelection:
    mode: SelectionMode
    reference_topic_ids: tuple[str, ...]
    detailed_topic_ids: tuple[str, ...]
    effective_active_topic_id: str | None


def select_context(
    state: KarenSessionState,
    *,
    requested_topic_id: str | None = None,
) -> ContextSelection:
    """Select context using validated conversational focus.

    requested_topic_id must come from a trusted,
    validated topic resolution step, not raw user input.
    """

    references = tuple(state.topics)

    if requested_topic_id is not None:
        if requested_topic_id not in state.topics:
            raise ValueError("Unknown requested topic")

        return ContextSelection(
            mode="selected_project",
            reference_topic_ids=references,
            detailed_topic_ids=(requested_topic_id,),
            effective_active_topic_id=requested_topic_id,
        )

    focus = state.conversation_focus

    if focus is None:
        return ContextSelection(
            mode="legacy",
            reference_topic_ids=references,
            detailed_topic_ids=references,
            effective_active_topic_id=state.active_topic_id,
        )

    if focus.domain == "technical":
        topic_id = focus.related_topic_id

        if topic_id is None or topic_id not in state.topics:
            raise ValueError("Invalid technical focus")

        return ContextSelection(
            mode="selected_project",
            reference_topic_ids=references,
            detailed_topic_ids=(topic_id,),
            effective_active_topic_id=topic_id,
        )

    return ContextSelection(
        mode="conversation_only",
        reference_topic_ids=references,
        detailed_topic_ids=(),
        effective_active_topic_id=None,
    )
