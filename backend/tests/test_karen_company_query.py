"""Company retrieval query semantic preservation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import (
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import (
    ContextResolver,
    normalize_company_query,
)


@pytest.mark.parametrize("query", [
    "",
    "   ",
    "Dark Synapses company information",
    "DARK SYNAPSES COMPANY INFORMATION.",
    "Dark Synapses",
    "Company information",
    "Dark Synapses information",
])
def test_generic_query_preserves_original(query):
    message = "Do you develop AI agents and RAG systems?"

    result = normalize_company_query(query, message)

    assert result == f"Dark Synapses: {message}"


@pytest.mark.parametrize("query,message", [
    (
        "Dark Synapses AI agents and RAG capabilities",
        "Do you develop AI agents?",
    ),
    (
        "Dark Synapses digital forensics services",
        "What about forensics?",
    ),
    (
        "Dark Synapses office address",
        "Where is your office?",
    ),
    (
        "Dark Synapses service portfolio",
        "What services do you provide?",
    ),
    (
        "Dark Synapses voice cloning detection capabilities",
        "What about audio?",
    ),
    (
        "Dark Synapses managed SOC availability",
        "Do you offer that as a managed service?",
    ),
])
def test_specific_rewrite_preserved(query, message):
    assert normalize_company_query(query, message) == query


def test_arabic_fallback_preserves_original():
    message = "هل بتقدموا خدمات اكتشاف التزييف العميق؟"

    result = normalize_company_query("", message)

    assert message in result


def test_fallback_query_length_bounded():
    message = "AI services " + "x" * 1988

    result = normalize_company_query("", message)

    assert len(result) == 1000
    assert result.startswith("Dark Synapses: AI services")


def test_clarification_does_not_generate_query():
    result = normalize_company_query(
        "Dark Synapses company information",
        "What about that?",
        requires_clarification=True,
    )

    assert result == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("extract_updates", [False, True])
@pytest.mark.parametrize("query", [
    "",
    "Dark Synapses company information",
    "Dark Synapses digital forensics services",
])
async def test_resolver_preserves_company_query(
    extract_updates, query
):
    topic = ProjectTopic(
        title="PRIVATE_PROJECT_ALPHA",
        constraints={"ram": "512 MB"},
    )

    state = KarenSessionState(
        topics={topic.topic_id: topic},
        active_topic_id=topic.topic_id,
    )

    before = state.model_dump_json()

    payload = {
        "intent": "company_information",
        "topic_relation": "none",
        "target_topic_id": None,
        "retrieval_query": query,
        "requires_clarification": False,
        "requires_technical_analysis": False,
        "response_objective": None,
    }

    if extract_updates:
        payload["topic_update"] = {
            "title": None,
            "problem": None,
            "changes": [],
        }

    llm = SimpleNamespace(
        generate=AsyncMock(
            return_value=LLMResult(
                json.dumps(payload),
                100, 50, 150, "fake",
            )
        )
    )

    message = "What digital forensics services do you offer?"

    result = await ContextResolver(llm).resolve(
        state,
        message,
        extract_updates=extract_updates,
    )

    resolved = result.resolution

    assert "digital forensics" in resolved.retrieval_query
    assert "PRIVATE_PROJECT_ALPHA" not in resolved.retrieval_query
    assert "512 MB" not in resolved.retrieval_query

    assert resolved.intent == "company_information"
    assert resolved.topic_relation == "none"
    assert resolved.target_topic_id is None
    assert resolved.requires_technical_analysis is False

    assert state.model_dump_json() == before

    llm.generate.assert_awaited_once()
