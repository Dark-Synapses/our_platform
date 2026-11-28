"""Graph-level conversational focus lifecycle."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.execution import build_execution_graph
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import ContextResolver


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


def response(**overrides):
    payload = {
        "intent": "company_information",
        "topic_relation": "none",
        "target_topic_id": None,
        "retrieval_query": "Dark Synapses digital forensics",
        "requires_clarification": False,
        "requires_technical_analysis": False,
        "topic_update": {
            "title": None,
            "problem": None,
            "changes": [],
        },
        **overrides,
    }


    if "response_objective" not in payload:
        eligible = (
            payload["intent"] == "technical_consultation"
            and payload["requires_technical_analysis"] is True
            and not payload["requires_clarification"]
            and payload["topic_relation"] in {"new", "continue", "return"}
        )
        payload["response_objective"] = (
            "technical_guidance" if eligible else None
        )

    return LLMResult(
        json.dumps(payload),
        100, 50, 150, "test",
    )


def make_graph(*responses, enabled=True, **kwargs):
    llm = SimpleNamespace(
        generate=AsyncMock(side_effect=list(responses))
    )

    graph = build_execution_graph(
        ContextResolver(llm),
        enable_focus_lifecycle=enabled,
        **kwargs,
    )

    return graph, llm


@pytest.mark.asyncio
async def test_company_graph_updates_focus():
    state = make_state()
    before = state.model_dump_json()

    graph, llm = make_graph(response())

    result = await graph.ainvoke({
        "original": state,
        "message": "What digital forensics services do you offer?",
    })

    candidate = result["candidate"]

    assert result["route"] == "company"
    assert candidate.conversation_focus.domain == "company"
    assert candidate.topics == state.topics
    assert candidate.active_topic_id == state.active_topic_id
    assert state.model_dump_json() == before
    assert llm.generate.await_count == 1


@pytest.mark.asyncio
async def test_company_focus_is_used_on_next_turn():
    state = make_state()

    graph, llm = make_graph(
        response(),
        response(
            retrieval_query="Dark Synapses audio forensic services"
        ),
    )

    first = await graph.ainvoke({
        "original": state,
        "message": "Tell me about your digital forensics services.",
    })

    second = await graph.ainvoke({
        "original": first["candidate"],
        "message": "What about audio?",
    })

    calls = llm.generate.await_args_list

    payload = json.loads(
        calls[1].args[0][1]["content"]
    )

    assert payload["conversation_focus"]["domain"] == "company"
    assert payload["active_topic_id"] is None
    assert all(t["reference_only"] for t in payload["topics"])

    assert "137 MB" not in json.dumps(payload)
    assert "healthy recordings only" not in json.dumps(payload)

    assert second["candidate"].conversation_focus.subject == (
        "Dark Synapses audio forensic services"
    )

    assert second["candidate"].topics == state.topics
    assert llm.generate.await_count == 2


@pytest.mark.asyncio
async def test_return_to_project_restores_technical_focus():
    state = make_state()

    graph, llm = make_graph(
        response(),
        response(
            intent="technical_consultation",
            topic_relation="return",
            target_topic_id="T1",
            retrieval_query="",
        ),
        response(
            intent="technical_consultation",
            topic_relation="continue",
            target_topic_id="T1",
            retrieval_query="",
        ),
    )

    company = await graph.ainvoke({
        "original": state,
        "message": "Tell me about digital forensics.",
    })

    technical = await graph.ainvoke({
        "original": company["candidate"],
        "message": "Return to my acoustic project.",
    })

    candidate = technical["candidate"]

    assert technical["route"] == "fact_update"
    assert candidate.conversation_focus.domain == "technical"

    assert (
        candidate.conversation_focus.related_topic_id
        == state.active_topic_id
    )

    assert candidate.topics == state.topics
    assert llm.generate.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("intent,relation,clarify,route", [
    ("general_conversation", "none", False, "general"),
    ("unclear", "unclear", True, "clarify"),
])
async def test_nontransition_routes_preserve_focus(
    intent, relation, clarify, route
):
    state = make_state()

    graph, _ = make_graph(response(
        intent=intent,
        topic_relation=relation,
        requires_clarification=clarify,
        retrieval_query="",
    ))

    result = await graph.ainvoke({
        "original": state,
        "message": "Current message",
    })

    assert result["route"] == route
    assert result["candidate"] == state


@pytest.mark.asyncio
async def test_legacy_graph_contract_preserved():
    state = make_state()

    graph, _ = make_graph(
        response(),
        enabled=False,
    )

    result = await graph.ainvoke({
        "original": state,
        "message": "What services do you offer?",
    })

    assert result["candidate"] == state


@pytest.mark.asyncio
async def test_retrieval_failure_does_not_mutate_state(
    monkeypatch,
):
    state = make_state()
    before = state.model_dump_json()

    retrieve = AsyncMock(
        side_effect=RuntimeError("Retrieval unavailable")
    )

    monkeypatch.setattr(
        "app.modules.karen.execution.retrieve",
        retrieve,
    )

    graph, _ = make_graph(
        response(),
        retrieval_runtime=object(),
    )

    with pytest.raises(
        RuntimeError,
        match="Retrieval unavailable",
    ):
        await graph.ainvoke({
            "original": state,
            "message": "What services do you offer?",
        })

    assert state.model_dump_json() == before
    assert retrieve.await_count == 1


@pytest.mark.asyncio
async def test_retrieval_success_finalizes_focus(
    monkeypatch,
):
    state = make_state()

    retrieve = AsyncMock(return_value=[])

    monkeypatch.setattr(
        "app.modules.karen.execution.retrieve",
        retrieve,
    )

    graph, _ = make_graph(
        response(),
        retrieval_runtime=object(),
    )

    result = await graph.ainvoke({
        "original": state,
        "message": "Tell me about digital forensics.",
    })

    assert result["company_evidence"] == []
    assert result["candidate"].conversation_focus.domain == "company"
    assert retrieve.await_count == 1
    assert state.conversation_focus.domain == "technical"
