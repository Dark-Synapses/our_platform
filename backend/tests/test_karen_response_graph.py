import json
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import KarenSessionState
from app.modules.karen.execution import build_execution_graph
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import (
    QueryResolution,
    ResolutionResult,
)
from app.modules.karen.response_generation import (
    ResponseGenerationError,
)
from app.modules.karen.retrieval import Evidence


def usage(payload):

    return LLMResult(
        text=json.dumps(payload),
        input_tokens=100,
        output_tokens=50,
        total_tokens=150,
        model="test-model",
    )


def make_resolver(intent, query):

    resolver = AsyncMock()

    resolver.resolve.return_value = ResolutionResult(
        resolution=QueryResolution(
            intent=intent,
            topic_relation="none",
            target_topic_id=None,
            retrieval_query=query,
            requires_clarification=False,
            requires_technical_analysis=False,
        ),
        usage=usage({}),
    )

    return resolver


def make_llm(answer, status, ids):

    llm = AsyncMock()

    payload = {"answer": answer}
    if status != "not_applicable":
        payload.update(evidence_status=status, evidence_ids=ids)
    llm.generate.return_value = usage(payload)

    return llm


def company_evidence():

    return Evidence(
        point_id="company-ai-1",
        source_id="ai-services",
        title="AI Services",
        text="Dark Synapses provides AI development services.",
        source_path="/services",
        revision="test-revision",
        dense_score=0.9,
        fusion_score=0.03,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "intent,query,route,answer",
    [
        (
            "general_conversation",
            "",
            "general",
            "Hello, I am Karen.",
        ),
        (
            "contact",
            "Contact Dark Synapses",
            "action",
            "You can use our contact workflow.",
        ),
        (
            "service_request",
            "Request AI services",
            "action",
            "You can proceed through the service request workflow.",
        ),
    ],
)
async def test_nontechnical_response_graph(
    intent, query, route, answer,
):

    original = KarenSessionState()
    snapshot = original.model_dump_json()

    resolver = make_resolver(intent, query)
    llm = make_llm(answer, "not_applicable", [])

    graph = build_execution_graph(
        resolver,
        qualification_llm=llm,
        retrieval_runtime=object(),
        enable_focus_lifecycle=True,
        response_llm=llm,
    )

    result = await graph.ainvoke({
        "original": original,
        "message": "Example client message",
    })

    assert result["route"] == route

    assert (
        result["generated_response"].response.answer
        == answer
    )

    assert llm.generate.await_count == 1
    schema = llm.generate.call_args.kwargs["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {"answer"}
    assert result["generated_response"].response.evidence_ids == []
    assert result["generated_response"].response.evidence_status == "not_applicable"
    assert resolver.resolve.await_count == 1

    assert original.model_dump_json() == snapshot
    assert result["candidate"].pending_action is None


@pytest.mark.asyncio
async def test_company_response_graph(monkeypatch):

    retrieval = AsyncMock(
        return_value=[company_evidence()]
    )

    monkeypatch.setattr(
        "app.modules.karen.execution.retrieve",
        retrieval,
    )

    original = KarenSessionState()
    snapshot = original.model_dump_json()

    resolver = make_resolver(
        "company_information",
        "Dark Synapses AI services",
    )

    llm = make_llm(
        "Dark Synapses provides AI development services.",
        "supported",
        ["company-ai-1"],
    )

    graph = build_execution_graph(
        resolver,
        qualification_llm=llm,
        retrieval_runtime=object(),
        enable_focus_lifecycle=True,
        response_llm=llm,
    )

    result = await graph.ainvoke({
        "original": original,
        "message": "What AI services do you provide?",
    })

    response = result["generated_response"].response

    assert result["route"] == "company"
    assert response.evidence_status == "supported"
    assert response.evidence_ids == ["company-ai-1"]

    assert retrieval.await_count == 1
    assert llm.generate.await_count == 1

    assert original.model_dump_json() == snapshot

    assert (
        result["candidate"].conversation_focus.domain
        == "company"
    )


@pytest.mark.asyncio
async def test_invalid_evidence_fails_closed(monkeypatch):

    monkeypatch.setattr(
        "app.modules.karen.execution.retrieve",
        AsyncMock(return_value=[company_evidence()]),
    )

    original = KarenSessionState()
    snapshot = original.model_dump_json()

    resolver = make_resolver(
        "company_information",
        "Dark Synapses services",
    )

    llm = make_llm(
        "Unsupported company claim.",
        "supported",
        ["invented-source"],
    )

    graph = build_execution_graph(
        resolver,
        qualification_llm=llm,
        retrieval_runtime=object(),
        enable_focus_lifecycle=True,
        response_llm=llm,
    )

    with pytest.raises(ResponseGenerationError):

        await graph.ainvoke({
            "original": original,
            "message": "Tell me about your services",
        })

    assert original.model_dump_json() == snapshot


def test_missing_response_dependencies():

    resolver = AsyncMock()
    llm = AsyncMock()

    with pytest.raises(ValueError):

        build_execution_graph(
            resolver,
            response_llm=llm,
        )
