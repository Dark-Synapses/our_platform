"""Conditional project loading and transition validation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import (
    ConversationFocus,
    KarenSessionState,
    ProjectTopic,
)
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import (
    ContextResolver,
    ResolutionError,
)
from app.modules.karen.state_manager import apply_topic_update


def make_state(domain="company"):
    first = ProjectTopic(
        title="Acoustic anomaly detection",
        constraints={"ram": "137 MB"},
    )

    second = ProjectTopic(
        title="Synthetic media detection",
        constraints={"latency": "100 ms"},
    )

    state = KarenSessionState(
        topics={
            first.topic_id: first,
            second.topic_id: second,
        },
        active_topic_id=first.topic_id,
        conversation_focus=ConversationFocus(
            domain=domain,
            subject="Current discussion",
            related_topic_id=(
                second.topic_id
                if domain == "technical"
                else None
            ),
        ),
    )

    return state, first, second


def response(**overrides):
    payload = {
        "intent": "technical_consultation",
        "topic_relation": "return",
        "target_topic_id": "T1",
        "retrieval_query": "Acoustic anomaly detection",
        "requires_clarification": False,
        "requires_technical_analysis": True,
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


def fake_llm(*responses):
    return SimpleNamespace(
        generate=AsyncMock(side_effect=list(responses))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["T1", "T2"])
async def test_expand_unloaded_project(alias):
    state, first, second = make_state()

    before = state.model_dump_json()

    llm = fake_llm(
        response(target_topic_id=alias),
        response(
            target_topic_id=alias,
            topic_relation="continue",
        ),
    )

    result = await ContextResolver(llm).resolve(
        state,
        "Return to my project and discuss deployment.",
        extract_updates=True,
    )

    assert llm.generate.await_count == 2
    assert result.usage.total_tokens == 300

    calls = llm.generate.await_args_list

    initial = json.loads(calls[0].args[0][1]["content"])
    expanded = json.loads(calls[1].args[0][1]["content"])

    assert all(
        topic["reference_only"]
        for topic in initial["topics"]
    )

    assert expanded["active_topic_id"] == alias

    selected = first if alias == "T1" else second

    loaded = [
        topic for topic in expanded["topics"]
        if not topic.get("reference_only")
    ]

    assert len(loaded) == 1
    assert loaded[0]["constraints"] == selected.constraints

    assert result.resolution.target_topic_id == selected.topic_id

    assert result.resolution.topic_relation == (
        "continue" if alias == "T1" else "return"
    )

    assert state.model_dump_json() == before


@pytest.mark.asyncio
async def test_loaded_technical_focus_uses_one_call():
    state, first, second = make_state("technical")

    llm = fake_llm(response(
        topic_relation="continue",
        target_topic_id="T2",
    ))

    result = await ContextResolver(llm).resolve(
        state,
        "What about deployment?",
        extract_updates=True,
    )

    assert llm.generate.await_count == 1
    assert result.resolution.target_topic_id == second.topic_id

    # Conversational continue becomes stored-state return.
    assert result.resolution.topic_relation == "return"

    candidate = apply_topic_update(
        state,
        result.resolution,
        result.topic_update,
        "What about deployment?",
    )

    assert candidate.active_topic_id == second.topic_id
    assert state.active_topic_id == first.topic_id


@pytest.mark.asyncio
async def test_company_followup_uses_one_call():
    state, _, _ = make_state()

    llm = fake_llm(response(
        intent="company_information",
        topic_relation="none",
        target_topic_id=None,
        retrieval_query="Dark Synapses audio forensic services",
        requires_technical_analysis=False,
    ))

    result = await ContextResolver(llm).resolve(
        state,
        "What about audio?",
        extract_updates=True,
    )

    assert llm.generate.await_count == 1
    assert result.resolution.intent == "company_information"


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", [
    {"target_topic_id": "T2"},
    {"target_topic_id": "invented"},
    {"topic_relation": "new", "target_topic_id": None},
    {"intent": "company_information"},
])
async def test_expansion_cannot_change_target(overrides):
    state, _, _ = make_state()
    before = state.model_dump_json()

    second = {
        "topic_relation": "continue",
        **overrides,
    }

    llm = fake_llm(
        response(),
        response(**second),
    )

    with pytest.raises(
        ResolutionError,
        match="Expanded resolution changed selected project",
    ):
        await ContextResolver(llm).resolve(
            state,
            "Return to the acoustic project.",
            extract_updates=True,
        )

    assert llm.generate.await_count == 2
    assert state.model_dump_json() == before


@pytest.mark.asyncio
async def test_expansion_can_request_clarification():
    state, _, _ = make_state()

    llm = fake_llm(
        response(),
        response(
            intent="unclear",
            topic_relation="unclear",
            target_topic_id=None,
            retrieval_query="",
            requires_clarification=True,
            requires_technical_analysis=False,
        ),
    )

    result = await ContextResolver(llm).resolve(
        state,
        "Return to my project.",
        extract_updates=True,
    )

    assert result.resolution.requires_clarification
    assert llm.generate.await_count == 2


@pytest.mark.asyncio
async def test_expanded_fact_correction():
    state, first, _ = make_state()

    message = "For the acoustic project, RAM is now 512 MB."

    llm = fake_llm(
        response(),
        response(
            topic_relation="continue",
            retrieval_query="",
            requires_technical_analysis=False,
            topic_update={
                "title": None,
                "problem": None,
                "changes": [{
                    "section": "constraints",
                    "key": "ram",
                    "value": "512 MB",
                    "evidence": message,
                }],
            },
        ),
    )

    result = await ContextResolver(llm).resolve(
        state,
        message,
        extract_updates=True,
    )

    candidate = apply_topic_update(
        state,
        result.resolution,
        result.topic_update,
        message,
    )

    assert candidate.active_topic.constraints["ram"] == "512 MB"
    assert state.topics[first.topic_id].constraints["ram"] == "137 MB"
    assert llm.generate.await_count == 2


@pytest.mark.asyncio
async def test_expansion_provider_failure_is_atomic():
    state, _, _ = make_state()
    before = state.model_dump_json()

    llm = fake_llm(
        response(),
        RuntimeError("Provider unavailable"),
    )

    with pytest.raises(RuntimeError, match="Provider unavailable"):
        await ContextResolver(llm).resolve(
            state,
            "Return to my acoustic project.",
            extract_updates=True,
        )

    assert state.model_dump_json() == before
    assert llm.generate.await_count == 2


@pytest.mark.asyncio
async def test_navigation_to_stored_active_project_from_company():
    state, first, _ = make_state()

    before = state.model_dump_json()

    llm = fake_llm(
        response(
            target_topic_id="T1",
            retrieval_query="",
            requires_technical_analysis=False,
        ),
        response(
            target_topic_id="T1",
            topic_relation="continue",
            retrieval_query="",
            requires_technical_analysis=False,
        ),
    )

    result = await ContextResolver(llm).resolve(
        state,
        "Return to the acoustic project.",
        extract_updates=True,
    )

    assert result.resolution.target_topic_id == first.topic_id
    assert result.resolution.topic_relation == "continue"
    assert result.resolution.retrieval_query == ""
    assert not result.resolution.requires_technical_analysis
    assert llm.generate.await_count == 2
    assert state.model_dump_json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", ["T1", "T2"])
@pytest.mark.parametrize("analysis_required", [False, True])
async def test_expanded_return_relation_normalization(
    alias, analysis_required
):
    from app.modules.karen.graph import select_route

    state, first, second = make_state()

    before = state.model_dump_json()

    selected = first if alias == "T1" else second

    query = (
        f"{selected.title} deployment approaches"
        if analysis_required
        else ""
    )

    message = f"Return to the {selected.title} project."

    if analysis_required:
        message += " Which deployment approach fits?"

    llm = fake_llm(
        response(
            target_topic_id=alias,
            topic_relation="return",
            retrieval_query=query,
            requires_technical_analysis=analysis_required,
        ),
        response(
            target_topic_id=alias,
            topic_relation="return",
            retrieval_query=query,
            requires_technical_analysis=analysis_required,
        ),
    )

    result = await ContextResolver(llm).resolve(
        state,
        message,
        extract_updates=True,
    )

    assert llm.generate.await_count == 2
    assert result.usage.total_tokens == 300

    assert (
        result.resolution.target_topic_id
        == selected.topic_id
    )

    assert result.resolution.topic_relation == (
        "continue" if alias == "T1" else "return"
    )

    assert (
        result.resolution.requires_technical_analysis
        == analysis_required
    )

    assert select_route(result.resolution) == (
        "technical" if analysis_required
        else "fact_update"
    )

    expanded_payload = json.loads(
        llm.generate.await_args_list[1]
        .args[0][1]["content"]
    )

    assert expanded_payload["active_topic_id"] == alias

    loaded = [
        topic for topic in expanded_payload["topics"]
        if not topic.get("reference_only", False)
    ]

    assert len(loaded) == 1
    assert loaded[0]["topic_id"] == alias
    assert loaded[0]["constraints"] == selected.constraints

    candidate = apply_topic_update(
        state,
        result.resolution,
        result.topic_update,
        message,
    )

    assert candidate.active_topic_id == selected.topic_id
    assert candidate.topics == state.topics
    assert state.model_dump_json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_alias", ["T2", "T99"])
async def test_expanded_return_cannot_change_target(
    invalid_alias
):
    state, _, _ = make_state()

    before = state.model_dump_json()

    llm = fake_llm(
        response(
            target_topic_id="T1",
            topic_relation="return",
        ),
        response(
            target_topic_id=invalid_alias,
            topic_relation="return",
        ),
    )

    with pytest.raises(ResolutionError) as error:
        await ContextResolver(llm).resolve(
            state,
            "Return to the acoustic project.",
            extract_updates=True,
        )

    assert error.value.code == "expansion_target_changed"
    assert llm.generate.await_count == 2
    assert state.model_dump_json() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["initial", "expanded"])
async def test_missing_objective_rejected_during_expansion(stage):
    state, _, _ = make_state()
    before = state.model_dump_json()

    invalid = response(response_objective=None)
    valid = response()

    llm = fake_llm(
        invalid if stage == "initial" else valid,
        response(
            topic_relation="continue",
            response_objective=(
                None if stage == "expanded"
                else "technical_guidance"
            ),
        ),
    )

    with pytest.raises(ResolutionError) as caught:
        await ContextResolver(llm).resolve(
            state,
            "Return to my project and discuss deployment.",
            extract_updates=True,
        )

    assert caught.value.code == "missing_response_objective"
    assert llm.generate.await_count == (
        1 if stage == "initial" else 2
    )
    assert state.model_dump_json() == before
