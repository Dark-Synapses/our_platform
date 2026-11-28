import json

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    ConversationTurn,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.graph import select_route
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import (
    ContextResolver,
    build_resolution_payload,
)


def test_bounded_history_preserves_project_memory():
    topic = ProjectTopic(
        title="Industrial defect detection",
        constraints={"deployment": "offline"},
    )

    state = KarenSessionState(
        topics={topic.topic_id: topic},
        active_topic_id=topic.topic_id,
        conversation_focus=ConversationFocus(
            domain="technical",
            subject=topic.title,
            related_topic_id=topic.topic_id,
        ),
        recent_messages=[
            ConversationTurn(
                role="user" if i % 2 == 0 else "assistant",
                content=f"TURN_{i} " + "x" * 5000 + f" END_{i}",
            )
            for i in range(8)
        ],
    )

    before = state.model_dump_json()

    payload = build_resolution_payload(
        state,
        "It must also use CPU inference.",
        {"T1": topic.topic_id},
    )

    history = payload["recent_messages"]

    assert len(history) == 4
    assert history[0]["content"].startswith("TURN_4")
    assert history[-1]["content"].endswith("END_7")

    for turn in history:
        limit = 800 if turn["role"] == "user" else 400
        assert len(turn["content"]) <= limit
        assert "[…]" in turn["content"]

    assert payload["topics"][0]["constraints"] == {
        "deployment": "offline",
    }

    assert state.model_dump_json() == before
    assert len(state.recent_messages) == 8


def test_short_history_preserved_verbatim():
    state = KarenSessionState(
        recent_messages=[
            ConversationTurn(
                role="user",
                content="What is ONNX?",
            ),
            ConversationTurn(
                role="assistant",
                content="ONNX is a model interchange format.",
            ),
        ],
    )

    payload = build_resolution_payload(
        state, "Explain its runtime.", {},
    )

    assert payload["recent_messages"] == [
        turn.model_dump()
        for turn in state.recent_messages
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", ["contact", "service_request"])
async def test_empty_action_query_is_valid(intent):
    class FakeLLM:
        async def generate(self, *args, **kwargs):
            return LLMResult(
                json.dumps({
                    "intent": intent,
                    "topic_relation": "none",
                    "target_topic_id": None,
                    "retrieval_query": "",
                    "requires_clarification": False,
                    "requires_technical_analysis": False,
                    "response_objective": None,
                    "topic_update": {
                        "title": None,
                        "problem": None,
                        "changes": [],
                    },
                }),
                100, 50, 150, "test",
            )

    state = KarenSessionState()
    before = state.model_dump_json()

    result = await ContextResolver(FakeLLM()).resolve(
        state,
        "I want to initiate a request.",
        extract_updates=True,
    )

    assert select_route(result.resolution) == "action"
    assert result.resolution.target_topic_id is None
    assert not result.resolution.requires_technical_analysis
    assert state.model_dump_json() == before
