from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.karen.llm import (
    KarenLLM,
    LLMBusy,
    LLMUnavailable,
)


class ProviderError(Exception):
    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.response = SimpleNamespace(
            headers=(
                {"retry-after": str(retry_after)}
                if retry_after is not None else {}
            )
        )


def make_response():
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="Success"),
                finish_reason="stop",
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
        ),
        model="test-model",
    )


def make_llm(*effects):
    create = AsyncMock(side_effect=list(effects))

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create)
        ),
        close=AsyncMock(),
    )

    config = SimpleNamespace(
        karen_llm_concurrency=4,
        karen_llm_model="test-model",
    )

    llm = KarenLLM(config, factory=lambda: client)

    return llm, create


MESSAGES = [{"role": "user", "content": "Hello"}]


@pytest.mark.asyncio
async def test_short_rate_limit_retry(monkeypatch):
    sleep = AsyncMock()

    monkeypatch.setattr(
        "app.modules.karen.llm.asyncio.sleep", sleep
    )

    llm, create = make_llm(
        ProviderError(429, 2),
        make_response(),
    )

    result = await llm.generate(MESSAGES)

    assert result.text == "Success"
    assert create.await_count == 2
    sleep.assert_awaited_once_with(2)
    assert llm.pending == 0
    await llm.close()


@pytest.mark.asyncio
async def test_long_rate_limit_no_retry():
    llm, create = make_llm(
        ProviderError(429, 60)
    )

    with pytest.raises(LLMBusy) as error:
        await llm.generate(MESSAGES)

    assert error.value.retry_after == 60
    assert create.await_count == 1
    assert llm.pending == 0
    await llm.close()


@pytest.mark.asyncio
async def test_missing_retry_after():
    llm, create = make_llm(
        ProviderError(429)
    )

    with pytest.raises(LLMBusy) as error:
        await llm.generate(MESSAGES)

    assert error.value.retry_after == 30
    assert create.await_count == 1
    assert llm.pending == 0
    await llm.close()


@pytest.mark.asyncio
async def test_retry_exhaustion(monkeypatch):
    sleep = AsyncMock()

    monkeypatch.setattr(
        "app.modules.karen.llm.asyncio.sleep", sleep
    )

    llm, create = make_llm(
        ProviderError(429, 1),
        ProviderError(429, 2),
    )

    with pytest.raises(LLMBusy) as error:
        await llm.generate(MESSAGES)

    assert error.value.retry_after == 2
    assert create.await_count == 2
    assert sleep.await_count == 1
    assert llm.pending == 0
    await llm.close()


@pytest.mark.asyncio
async def test_non_rate_limit_no_retry():
    llm, create = make_llm(
        ProviderError(500)
    )

    with pytest.raises(LLMUnavailable) as error:
        await llm.generate(MESSAGES)

    assert not isinstance(error.value, LLMBusy)
    assert create.await_count == 1
    assert llm.pending == 0
    await llm.close()


@pytest.mark.asyncio
async def test_shared_cooldown_blocks_other_client():
    redis = SimpleNamespace(pttl=AsyncMock(return_value=-2), eval=AsyncMock())
    first, create = make_llm(ProviderError(429, 60))
    first.cooldown_redis = lambda: redis
    with pytest.raises(LLMBusy):
        await first.generate(MESSAGES)
    assert create.await_count == 1
    assert redis.eval.await_args.args[-1] == 60000
    redis.pttl.return_value = 59000
    second, other_create = make_llm(make_response())
    second.cooldown_redis = lambda: redis
    with pytest.raises(LLMBusy) as error:
        await second.generate(MESSAGES)
    assert error.value.retry_after == 59
    assert other_create.await_count == 0
    assert second.pending == 0


@pytest.mark.asyncio
async def test_admission_redis_failure_is_closed():
    llm, create = make_llm(make_response())
    redis = SimpleNamespace(pttl=AsyncMock(side_effect=RuntimeError()))
    llm.cooldown_redis = lambda: redis
    with pytest.raises(LLMUnavailable):
        await llm.generate(MESSAGES)
    assert create.await_count == 0
    assert llm.pending == 0
