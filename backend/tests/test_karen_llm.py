import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import Settings
from app.modules.karen.llm import KarenLLM, LLMBusy, LLMUnavailable


def fake_client():
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content="Answer"), finish_reason="stop"
        )],
        usage=SimpleNamespace(
            prompt_tokens=10, completion_tokens=5, total_tokens=15
        ),
        model="test-model",
    )
    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(
            create=AsyncMock(return_value=response)
        )),
        close=AsyncMock(),
    )


def test_generate_and_reuse():
    async def scenario():
        client = fake_client()
        llm = KarenLLM(Settings(), factory=lambda: client)
        for _ in range(2):
            result = await llm.generate([])
            assert result.text == "Answer"
            assert result.total_tokens == 15
        assert client.chat.completions.create.await_count == 2
        assert llm.pending == 0
        await llm.close()
        client.close.assert_awaited_once()
        with pytest.raises(LLMUnavailable):
            await llm.generate([])

    asyncio.run(scenario())


def test_missing_key():
    async def scenario():
        llm = KarenLLM(Settings(karen_groq_api_key=None))
        with pytest.raises(LLMUnavailable, match="not configured"):
            await llm.generate([])
        assert llm.pending == 0
        await llm.close()

    asyncio.run(scenario())


def test_rate_limit_and_recovery(monkeypatch):
    from types import SimpleNamespace

    from app.modules.karen import llm as llm_module

    clock = [1000.0]

    monkeypatch.setattr(
        llm_module,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0],
            perf_counter=lambda: clock[0],
        ),
    )

    async def scenario():
        client = fake_client()
        llm = KarenLLM(Settings(), factory=lambda: client)
        error = RuntimeError("private provider details")
        error.status_code = 429
        create = client.chat.completions.create
        create.side_effect = error

        with pytest.raises(LLMBusy, match="Provider rate limit"):
            await llm.generate([])

        assert llm.pending == 0
        calls = create.await_count
        create.side_effect = None

        with pytest.raises(LLMBusy, match="Provider cooldown"):
            await llm.generate([])

        assert create.await_count == calls
        assert llm.pending == 0
        assert llm.cooldown_until > clock[0]

        clock[0] = llm.cooldown_until + 1

        assert (await llm.generate([])).total_tokens == 15
        assert create.await_count == calls + 1
        assert llm.pending == 0

        await llm.close()

    asyncio.run(scenario())


def test_capacity_and_cancellation():
    async def scenario():
        client = fake_client()
        started = asyncio.Event()

        async def blocked(**kwargs):
            started.set()
            await asyncio.Event().wait()

        client.chat.completions.create.side_effect = blocked
        llm = KarenLLM(
            Settings(karen_llm_concurrency=1), factory=lambda: client
        )
        task = asyncio.create_task(llm.generate([]))
        try:
            await asyncio.wait_for(started.wait(), 2)
            with pytest.raises(LLMBusy):
                await llm.generate([])
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert llm.pending == 0
        finally:
            await llm.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("code", ["json_validate_failed", "invalid_schema"])
def test_provider_json_error_classification(code):
    from app.modules.karen.llm import LLMJSONValidationFailed

    async def scenario():
        client = fake_client()
        error = RuntimeError("private provider details")
        error.status_code = 400
        error.body = {"error": {"code": code}}
        client.chat.completions.create.side_effect = error
        llm = KarenLLM(Settings(), factory=lambda: client)
        with pytest.raises(LLMUnavailable) as exc:
            await llm.generate([])
        assert isinstance(exc.value, LLMJSONValidationFailed) == (
            code == "json_validate_failed"
        )
        assert llm.pending == 0
        assert client.chat.completions.create.await_count == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", [
    "karen_query_resolution", "karen_qualification", "karen_assistant_response",
])
@pytest.mark.parametrize("recover", [True, False])
def test_shared_json_recovery(stage, recover):
    from app.modules.karen.llm import LLMJSONValidationFailed

    async def scenario():
        client = fake_client()
        create = client.chat.completions.create
        error = RuntimeError("private provider details")
        error.status_code = 400
        error.body = {"error": {"code": "json_validate_failed"}}
        create.side_effect = [error, create.return_value if recover else error]
        llm = KarenLLM(Settings(), factory=lambda: client)
        messages = [{"role": "user", "content": "original"}]
        fmt = {"type": "json_schema", "json_schema": {
            "name": stage, "strict": True,
            "schema": {"type": "object", "additionalProperties": False},
        }}
        if recover:
            assert (await llm.generate(messages, response_format=fmt)).text
        else:
            with pytest.raises(LLMJSONValidationFailed):
                await llm.generate(messages, response_format=fmt)
        assert create.await_count == 2
        first, second = [call.kwargs for call in create.await_args_list]
        expected_budget = 1536 if stage == "karen_assistant_response" else 768
        assert first["max_completion_tokens"] == expected_budget
        assert second["max_completion_tokens"] == expected_budget
        assert first["response_format"] == fmt
        assert second["response_format"] == {"type": "json_object"}
        assert second["messages"][1:] == messages
        assert '"additionalProperties": false' in second["messages"][0]["content"]
        assert len(messages) == 1
        assert llm.pending == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("stage, budget", [
    (None, 768),
    ("karen_query_resolution", 768),
    ("karen_qualification", 768),
    ("karen_assistant_response", 1536),
    ("other_schema", 768),
])
def test_stage_completion_budget(stage, budget):
    async def scenario():
        client = fake_client()
        llm = KarenLLM(Settings(), factory=lambda: client)
        fmt = None if stage is None else {
            "type": "json_schema", "json_schema": {"name": stage},
        }
        await llm.generate([], response_format=fmt)
        create = client.chat.completions.create
        assert create.await_count == 1
        assert create.await_args.kwargs["max_completion_tokens"] == budget
        assert llm.pending == 0
        await llm.close()

    asyncio.run(scenario())
