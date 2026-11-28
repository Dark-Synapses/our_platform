"""Cross-context isolation and qualification failure boundaries."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
    UnresolvedEvidence,
)
from app.modules.karen.execution import build_execution_graph
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import (
    ContextResolver,
    build_resolution_payload,
)


def make_state(marker="ALPHA"):
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        constraints={
            "device": f"PRIVATE_DEVICE_{marker}",
        },
    )

    second = ProjectTopic(
        title="Synthetic media detection",
        constraints={
            "latency": f"PRIVATE_LATENCY_{marker}",
        },
    )

    return KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
        conversation_focus=ConversationFocus(
            domain="technical",
            subject=first.title,
            related_topic_id=first.topic_id,
        ),
        unresolved_evidence=[
            UnresolvedEvidence(
                topic_id=first.topic_id,
                text=f"PRIVATE_EVIDENCE_FIRST_{marker}",
            ),
            UnresolvedEvidence(
                topic_id=second.topic_id,
                text=f"PRIVATE_EVIDENCE_SECOND_{marker}",
            ),
        ],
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


def technical_response():
    return response(
        intent="technical_consultation",
        topic_relation="continue",
        target_topic_id="T1",
        retrieval_query="Acoustic anomaly detection deployment",
        requires_technical_analysis=True,
    )


def make_graph(*responses, **kwargs):
    llm = SimpleNamespace(
        generate=AsyncMock(side_effect=list(responses))
    )

    graph = build_execution_graph(
        ContextResolver(llm),
        enable_focus_lifecycle=True,
        **kwargs,
    )

    return graph, llm


@pytest.mark.asyncio
@pytest.mark.parametrize("scope,assessment,expected", [
    (
        "NEEDS_CLARIFICATION",
        "INSUFFICIENT_REQUIREMENTS",
        "clarification",
    ),
    (
        "OUT_OF_SCOPE",
        "NOT_APPLICABLE",
        "out_of_scope",
    ),
])
async def test_qualification_focus_contract(
    monkeypatch, scope, assessment, expected,
):
    state = make_state()

    # Focus and stored active project deliberately differ.
    second_id = list(state.topics)[1]

    state.conversation_focus = ConversationFocus(
        domain="technical",
        subject="Synthetic media detection",
        related_topic_id=second_id,
    )

    before = state.model_dump_json()

    qualification = SimpleNamespace(
        qualification=SimpleNamespace(
            scope=scope,
            assessment=assessment,
        )
    )

    monkeypatch.setattr(
        "app.modules.karen.execution.qualify",
        AsyncMock(return_value=qualification),
    )

    graph, llm = make_graph(
        technical_response_with_relation("return"),
        technical_response(),
        qualification_llm=object(),
    )

    result = await graph.ainvoke({
        "original": state,
        "message": "Return to acoustic deployment.",
    })

    assert result["qualification_route"] == expected

    if expected == "clarification":
        selected = result["candidate"].active_topic
        assert selected is not None
        assert selected.topic_id == state.active_topic_id
        assert result["candidate"].conversation_focus == ConversationFocus(
            domain="technical",
            subject=selected.title,
            related_topic_id=selected.topic_id,
        )
    else:
        assert (
            result["candidate"].conversation_focus
            == state.conversation_focus
        )

    assert state.model_dump_json() == before
    assert llm.generate.await_count == 2


def technical_response_with_relation(relation):
    result = technical_response()
    payload = json.loads(result.text)
    payload["topic_relation"] = relation

    return LLMResult(
        json.dumps(payload),
        100, 50, 150, "test",
    )


@pytest.mark.asyncio
async def test_qualification_failure_is_atomic(monkeypatch):
    state = make_state()
    before = state.model_dump_json()

    monkeypatch.setattr(
        "app.modules.karen.execution.qualify",
        AsyncMock(
            side_effect=RuntimeError("Qualification unavailable")
        ),
    )

    graph, _ = make_graph(
        technical_response(),
        qualification_llm=object(),
    )

    with pytest.raises(
        RuntimeError,
        match="Qualification unavailable",
    ):
        await graph.ainvoke({
            "original": state,
            "message": "What about deployment?",
        })

    assert state.model_dump_json() == before


@pytest.mark.asyncio
async def test_concurrent_focus_isolation():
    first = make_state("ALPHA")
    second = make_state("BETA")

    first_before = first.model_dump_json()
    second_before = second.model_dump_json()

    async def generate(messages, **kwargs):
        payload = json.loads(messages[1]["content"])

        await asyncio.sleep(0)

        query = (
            "Dark Synapses digital forensics"
            if payload["message"] == "Forensics services"
            else "Dark Synapses cybersecurity"
        )

        return response(retrieval_query=query)

    llm = SimpleNamespace(
        generate=AsyncMock(side_effect=generate)
    )

    graph = build_execution_graph(
        ContextResolver(llm),
        enable_focus_lifecycle=True,
    )

    a, b = await asyncio.gather(
        graph.ainvoke({
            "original": first,
            "message": "Forensics services",
        }),
        graph.ainvoke({
            "original": second,
            "message": "Cybersecurity services",
        }),
    )

    assert a["candidate"].conversation_focus.subject == (
        "Dark Synapses digital forensics"
    )

    assert b["candidate"].conversation_focus.subject == (
        "Dark Synapses cybersecurity"
    )

    assert a["candidate"].topics == first.topics
    assert b["candidate"].topics == second.topics

    assert "PRIVATE_DEVICE_BETA" not in (
        a["candidate"].model_dump_json()
    )

    assert "PRIVATE_DEVICE_ALPHA" not in (
        b["candidate"].model_dump_json()
    )

    assert first.model_dump_json() == first_before
    assert second.model_dump_json() == second_before
    assert llm.generate.await_count == 2


def test_technical_payload_filters_unrelated_evidence():
    state = make_state()

    aliases = {
        f"T{i}": topic_id
        for i, topic_id in enumerate(state.topics, 1)
    }

    payload = build_resolution_payload(
        state,
        "What about deployment?",
        aliases,
    )

    serialized = json.dumps(payload)

    assert "PRIVATE_EVIDENCE_FIRST_ALPHA" in serialized
    assert "PRIVATE_EVIDENCE_SECOND_ALPHA" not in serialized
    assert "PRIVATE_LATENCY_ALPHA" not in serialized


@pytest.mark.parametrize("domain", ["company", "general", "action"])
def test_nontechnical_payload_excludes_project_evidence(domain):
    state = make_state()

    state.conversation_focus = ConversationFocus(
        domain=domain,
        subject="Current nontechnical discussion",
    )

    aliases = {
        f"T{i}": topic_id
        for i, topic_id in enumerate(state.topics, 1)
    }

    payload = build_resolution_payload(
        state,
        "What about audio?",
        aliases,
    )

    serialized = json.dumps(payload)

    assert "PRIVATE_" not in serialized
    assert "unresolved_evidence" not in payload
    assert payload["active_topic_id"] is None


@pytest.mark.asyncio
async def test_failed_expansion_does_not_advance_focus():
    state = make_state()

    state.conversation_focus = ConversationFocus(
        domain="company",
        subject="Dark Synapses digital forensics",
    )

    before = state.model_dump_json()

    graph, llm = make_graph(
        technical_response_with_relation("return"),
        RuntimeError("Expansion unavailable"),
    )

    with pytest.raises(
        RuntimeError,
        match="Expansion unavailable",
    ):
        await graph.ainvoke({
            "original": state,
            "message": "Return to my acoustic project.",
        })

    assert state.model_dump_json() == before
    assert llm.generate.await_count == 2


@pytest.mark.asyncio
async def test_ambiguous_resolution_preserves_project_state():
    state = make_state()
    before = state.model_dump_json()

    graph, llm = make_graph(
        response(
            intent="unclear",
            topic_relation="unclear",
            target_topic_id=None,
            retrieval_query="",
            requires_clarification=True,
            requires_technical_analysis=False,
        )
    )

    result = await graph.ainvoke({
        "original": state,
        "message": "What about the other one?",
    })

    assert result["route"] == "clarify"
    assert result["candidate"].model_dump_json() == before
    assert state.model_dump_json() == before
    assert llm.generate.await_count == 1
