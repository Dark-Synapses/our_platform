"""Continuous topic switching with automatic focus transitions."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.context import KarenSessionState
from app.modules.karen.execution import build_execution_graph
from app.modules.karen.llm import LLMResult
from app.modules.karen.resolver import ContextResolver


def response(
    intent="technical_consultation",
    relation="new",
    target=None,
    query="",
    analysis=True,
    clarify=False,
    title=None,
    problem=None,
    changes=None,
):
    return LLMResult(
        json.dumps({
            "intent": intent,
            "topic_relation": relation,
            "target_topic_id": target,
            "retrieval_query": query,
            "requires_clarification": clarify,
            "requires_technical_analysis": analysis,
            "response_objective": (
                "technical_guidance"
                if intent == "technical_consultation"
                and analysis and not clarify
                and relation in {"new", "continue", "return"}
                else None
            ),
            "topic_update": {
                "title": title,
                "problem": problem,
                "changes": changes or [],
            },
        }),
        100, 50, 150, "test",
    )


@pytest.mark.asyncio
async def test_continuous_multitopic_lifecycle():
    acoustic_message = (
        "Build acoustic anomaly detection using healthy recordings only."
    )

    media_message = (
        "Build a synthetic media detection system."
    )

    correction_message = (
        "For the acoustic project, RAM is now 512 MB."
    )

    responses = [
        # Turn 1: create project A.
        response(
            title="Acoustic anomaly detection",
            problem="Detect industrial acoustic anomalies",
            query="Acoustic anomaly detection healthy recordings",
            changes=[{
                "section": "requirements",
                "key": "training_data",
                "value": "healthy recordings only",
                "evidence": acoustic_message,
            }],
        ),

        # Turn 2: create independent project B.
        response(
            title="Synthetic media detection",
            problem="Detect synthetic media",
            query="Synthetic media detection approaches",
        ),

        # Turn 3: switch to company discussion.
        response(
            intent="company_information",
            relation="none",
            query="Dark Synapses digital forensics services",
            analysis=False,
        ),

        # Turn 4: contextual company follow-up.
        response(
            intent="company_information",
            relation="none",
            query="Dark Synapses audio forensic services",
            analysis=False,
        ),

        # Turn 5: identify unloaded project A.
        response(
            relation="return",
            target="T1",
            analysis=False,
        ),

        # Turn 5: expand A and extract correction.
        response(
            relation="continue",
            target="T1",
            analysis=False,
            changes=[{
                "section": "constraints",
                "key": "ram",
                "value": "512 MB",
                "evidence": correction_message,
            }],
        ),

        # Turn 6: continue loaded project A.
        response(
            relation="continue",
            target="T1",
            query=(
                "Acoustic anomaly detection using healthy "
                "recordings with 512 MB RAM"
            ),
        ),

        # Turn 7: identify unloaded project B.
        response(
            relation="return",
            target="T2",
            analysis=False,
        ),

        # Turn 7: expanded navigation to B.
        response(
            relation="continue",
            target="T2",
            analysis=False,
        ),

        # Turn 8: ambiguous reference.
        response(
            intent="unclear",
            relation="unclear",
            analysis=False,
            clarify=True,
        ),
    ]

    llm = SimpleNamespace(
        generate=AsyncMock(side_effect=responses)
    )

    graph = build_execution_graph(
        ContextResolver(llm),
        enable_focus_lifecycle=True,
    )

    state = KarenSessionState()

    async def turn(message, route, domain, expected_calls):
        nonlocal state

        before = state.model_dump_json()
        original = state
        calls_before = llm.generate.await_count

        result = await graph.ainvoke({
            "original": state,
            "message": message,
        })

        assert result["route"] == route

        candidate = result["candidate"]

        assert candidate.conversation_focus.domain == domain
        assert original.model_dump_json() == before

        assert (
            llm.generate.await_count - calls_before
            == expected_calls
        )

        state = candidate

        return result

    await turn(
        acoustic_message,
        "technical", "technical", 1,
    )

    acoustic_id = state.active_topic_id

    await turn(
        media_message,
        "technical", "technical", 1,
    )

    media_id = state.active_topic_id

    assert acoustic_id != media_id
    assert len(state.topics) == 2

    await turn(
        "What digital forensics services do you offer?",
        "company", "company", 1,
    )

    assert state.active_topic_id == media_id

    await turn(
        "What about audio?",
        "company", "company", 1,
    )

    assert state.conversation_focus.subject == (
        "Dark Synapses audio forensic services"
    )

    await turn(
        correction_message,
        "fact_update", "technical", 2,
    )

    assert state.active_topic_id == acoustic_id

    assert state.active_topic.constraints["ram"] == "512 MB"

    assert state.active_topic.requirements["training_data"] == (
        "healthy recordings only"
    )

    assert "ram" not in state.topics[media_id].constraints

    await turn(
        "Which approach fits these constraints?",
        "technical", "technical", 1,
    )

    await turn(
        "Return to the synthetic media project.",
        "fact_update", "technical", 2,
    )

    assert state.active_topic_id == media_id

    previous_focus = state.conversation_focus.model_copy()

    await turn(
        "What about the other one?",
        "clarify", "technical", 1,
    )

    assert state.conversation_focus == previous_focus

    assert len(state.topics) == 2
    assert llm.generate.await_count == 10

    # Inspect actual resolver payloads.
    calls = llm.generate.await_args_list

    company_followup = json.loads(
        calls[3].args[0][1]["content"]
    )

    assert company_followup["active_topic_id"] is None

    assert all(
        t["reference_only"]
        for t in company_followup["topics"]
    )

    assert "healthy recordings only" not in (
        json.dumps(company_followup)
    )

    expanded_acoustic = json.loads(
        calls[5].args[0][1]["content"]
    )

    assert expanded_acoustic["active_topic_id"] == "T1"

    assert expanded_acoustic["topics"][1]["reference_only"]

    technical_followup = json.loads(
        calls[6].args[0][1]["content"]
    )

    assert technical_followup["topics"][0]["constraints"] == {
        "ram": "512 MB",
    }

    expanded_media = json.loads(
        calls[8].args[0][1]["content"]
    )

    assert expanded_media["active_topic_id"] == "T2"

    assert expanded_media["topics"][0]["reference_only"]

    assert "512 MB" not in json.dumps(expanded_media)


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "Return to the missing project.",
    "ارجع للمشروع التاني",
    "Continue project T99.",
])
async def test_unknown_topic_cannot_trigger_expansion(message):
    from app.modules.karen.resolver import ResolutionError

    llm = SimpleNamespace(
        generate=AsyncMock(return_value=response(
            relation="return",
            target="T99",
            analysis=False,
        ))
    )

    graph = build_execution_graph(
        ContextResolver(llm),
        enable_focus_lifecycle=True,
    )

    state = KarenSessionState()
    before = state.model_dump_json()

    with pytest.raises(
        ResolutionError,
        match="Unknown topic alias",
    ):
        await graph.ainvoke({
            "original": state,
            "message": message,
        })

    assert llm.generate.await_count == 1
    assert state.model_dump_json() == before
