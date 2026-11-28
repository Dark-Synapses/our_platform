import json

import pytest
from pydantic import BaseModel, ConfigDict, Field
from test_karen_response_context import make_execution

from app.modules.karen.llm import LLMResult
from app.modules.karen.response_context import (
    ResponseContextError,
)
from app.modules.karen.response_generation import (
    GeneratedResponse,
    ResponseGenerationError,
    generate_response,
)


class ExampleResponse(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    answer: str = Field(
        min_length=1,
        max_length=2000,
    )


class FakeLLM:

    def __init__(self, text=None, error=None):
        self.text = text or '{"answer":"Example answer"}'
        self.error = error
        self.calls = []

    async def generate(self, **kwargs):
        self.calls.append(kwargs)

        if self.error is not None:
            raise self.error

        return LLMResult(
            self.text,
            100,
            50,
            150,
            "test-model",
        )


async def run_generation(
    llm,
    execution=None,
    **overrides,
):
    if execution is None:
        execution = make_execution()

    options = {
        "response_model": ExampleResponse,
        "schema_name": "test_response",
        "mode_prompt": "Answer the current company question.",
    }

    options.update(overrides)

    return await generate_response(
        llm,
        execution,
        **options,
    )


@pytest.mark.asyncio
async def test_generation_returns_structured_response():
    llm = FakeLLM()

    result = await run_generation(llm)

    assert isinstance(result, GeneratedResponse)
    assert isinstance(result.response, ExampleResponse)
    assert result.response.answer == "Example answer"
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_generation_preserves_usage():
    result = await run_generation(FakeLLM())

    assert result.usage.input_tokens == 100
    assert result.usage.output_tokens == 50
    assert result.usage.total_tokens == 150
    assert result.usage.model == "test-model"


@pytest.mark.asyncio
async def test_generation_uses_strict_schema():
    llm = FakeLLM()

    await run_generation(llm)

    call = llm.calls[0]
    response_format = call["response_format"]

    assert response_format["type"] == "json_schema"

    schema = response_format["json_schema"]

    assert schema["strict"] is True
    assert schema["name"] == "test_response"

    assert schema["schema"] == (
        ExampleResponse.model_json_schema()
    )


@pytest.mark.asyncio
async def test_generation_isolates_company_context():
    llm = FakeLLM()

    await run_generation(llm)

    messages = llm.calls[0]["messages"]

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"

    payload = json.loads(messages[1]["content"])

    assert payload["mode"] == "company"
    assert "PRIVATE_" not in messages[1]["content"]
    assert "project" not in payload


@pytest.mark.asyncio
async def test_generation_isolates_technical_context():
    llm = FakeLLM()

    await run_generation(
        llm,
        make_execution("technical"),
    )

    payload = json.loads(
        llm.calls[0]["messages"][1]["content"]
    )

    assert payload["mode"] == "technical"
    assert payload["reasoning_basis"] == "preliminary_llm_reasoning"
    assert "technical_evidence" not in payload
    assert "company_evidence" not in payload
    assert "PRIVATE_PROJECT_ZEBRA" not in json.dumps(payload)


@pytest.mark.asyncio
async def test_generation_preserves_arabic_input():
    llm = FakeLLM(
        '{"answer":"إجابة تجريبية"}'
    )

    execution = make_execution()
    execution["message"] = "إيه الخدمات اللي بتقدموها؟"

    result = await run_generation(llm, execution)

    payload = json.loads(
        llm.calls[0]["messages"][1]["content"]
    )

    assert payload["message"] == execution["message"]
    assert result.response.answer == "إجابة تجريبية"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "not JSON",
        "{}",
        '{"answer":123}',
        '{"answer":""}',
        '{"answer":"valid","extra":"unexpected"}',
        "[]",
    ],
)
async def test_generation_rejects_invalid_output(text):
    llm = FakeLLM(text)

    with pytest.raises(
        ResponseGenerationError,
        match="Invalid structured response",
    ):
        await run_generation(llm)

    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_invalid_context_prevents_provider_call():
    llm = FakeLLM()

    execution = make_execution()
    del execution["company_evidence"]

    with pytest.raises(ResponseContextError):
        await run_generation(llm, execution)

    assert llm.calls == []


@pytest.mark.asyncio
async def test_provider_error_is_not_hidden():
    error = RuntimeError("Provider failure")
    llm = FakeLLM(error=error)

    with pytest.raises(RuntimeError) as exc:
        await run_generation(llm)

    assert exc.value is error
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_generation_does_not_mutate_session():
    llm = FakeLLM()

    execution = make_execution("technical")

    original = execution["original"].model_dump_json()
    candidate = execution["candidate"].model_dump_json()

    await run_generation(llm, execution)

    assert execution["original"].model_dump_json() == original
    assert execution["candidate"].model_dump_json() == candidate


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "schema_name",
    ["", "invalid name", "x" * 65],
)
async def test_invalid_schema_name(schema_name):
    llm = FakeLLM()

    with pytest.raises(
        ResponseGenerationError,
        match="Invalid response schema name",
    ):
        await run_generation(
            llm,
            schema_name=schema_name,
        )

    assert llm.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prompt",
    ["", "   "],
)
async def test_missing_mode_prompt(prompt):
    llm = FakeLLM()

    with pytest.raises(
        ResponseGenerationError,
        match="Missing response mode prompt",
    ):
        await run_generation(
            llm,
            mode_prompt=prompt,
        )

    assert llm.calls == []


@pytest.mark.asyncio
async def test_prompt_budget():
    llm = FakeLLM()

    with pytest.raises(
        ResponseGenerationError,
        match="Response prompt budget exceeded",
    ):
        await run_generation(
            llm,
            mode_prompt="x" * 16001,
        )

    assert llm.calls == []


@pytest.mark.asyncio
async def test_invalid_response_model():
    llm = FakeLLM()

    with pytest.raises(
        ResponseGenerationError,
        match="Invalid response model",
    ):
        await run_generation(
            llm,
            response_model=dict,
        )

    assert llm.calls == []


@pytest.mark.asyncio
async def test_provider_json_failure_is_not_retried_by_response_layer():
    from app.modules.karen.llm import LLMJSONValidationFailed

    llm = FakeLLM(error=LLMJSONValidationFailed("Provider JSON validation failed"))
    with pytest.raises(LLMJSONValidationFailed):
        await run_generation(llm)
    assert len(llm.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("payload,error_type,field,answer_chars", [
    ({"answer": "PRIVATE_" + "x" * 2000}, "string_too_long", "answer", 2008),
    ({"answer": "PRIVATE_", "PRIVATE_FIELD": "PRIVATE_VALUE"},
     "extra_forbidden", "<unknown>", 8),
    ({}, "missing", "answer", None),
    ({"answer": 123}, "string_type", "answer", None),
])
async def test_validation_diagnostics_are_sanitized(
    caplog, payload, error_type, field, answer_chars,
):
    llm = FakeLLM(json.dumps(payload))
    with pytest.raises(ResponseGenerationError) as exc:
        await run_generation(llm)
    assert exc.value.code == "invalid_structured_response"
    assert len(llm.calls) == 1
    assert "KAREN_RESPONSE_VALIDATION schema=test_response" in caplog.text
    assert f"answer_chars={answer_chars}" in caplog.text
    assert f"'type': '{error_type}'" in caplog.text
    assert f"'field': '{field}'" in caplog.text
    assert "PRIVATE_" not in caplog.text


@pytest.mark.asyncio
async def test_invalid_json_diagnostics_are_sanitized(caplog):
    llm = FakeLLM("PRIVATE_INVALID_JSON")
    with pytest.raises(ResponseGenerationError):
        await run_generation(llm)
    assert "json_invalid" in caplog.text
    assert "<root>" in caplog.text
    assert "PRIVATE_INVALID_JSON" not in caplog.text
    assert len(llm.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [3999, 4000])
async def test_bounded_answer_shortening_preserves_valid(length):
    from app.modules.karen.assistant_response import AnswerOnly

    answer = "x" * length
    llm = FakeLLM(json.dumps({"answer": answer}))

    result = await run_generation(
        llm,
        response_model=AnswerOnly,
        allow_answer_shortening=True,
    )

    assert result.response.answer == answer
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_bounded_answer_shortening_recovers(caplog):
    from app.modules.karen.assistant_response import AnswerOnly

    paragraph = "Technical guidance. " * 20
    answer = "\n\n".join([paragraph] * 12)

    assert len(answer) > 4000

    llm = FakeLLM(json.dumps({"answer": answer}))

    result = await run_generation(
        llm,
        response_model=AnswerOnly,
        allow_answer_shortening=True,
    )

    shortened = result.response.answer

    assert len(shortened) <= 4000
    assert shortened.endswith("[…]")
    assert answer.startswith(shortened.removesuffix("\n\n[…]"))
    assert result.usage.total_tokens == 150
    assert len(llm.calls) == 1
    assert "KAREN_RESPONSE_LENGTH_RECOVERY" in caplog.text

    AnswerOnly.model_validate(
        result.response.model_dump(),
        strict=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"answer": "x" * 4100},
    {"answer": ("guidance\\n\\n" * 500), "extra": "invalid"},
    {},
    {"answer": 123},
    {"answer": " "},
])
async def test_bounded_answer_shortening_rejects_invalid(payload):
    from app.modules.karen.assistant_response import AnswerOnly

    llm = FakeLLM(json.dumps(payload))

    with pytest.raises(ResponseGenerationError) as exc:
        await run_generation(
            llm,
            response_model=AnswerOnly,
            allow_answer_shortening=True,
        )

    assert exc.value.code == "invalid_structured_response"
    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_bounded_answer_shortening_disabled_by_default():
    from app.modules.karen.assistant_response import AnswerOnly

    answer = "Technical guidance.\\n\\n" * 250
    llm = FakeLLM(json.dumps({"answer": answer}))

    with pytest.raises(ResponseGenerationError):
        await run_generation(
            llm,
            response_model=AnswerOnly,
        )

    assert len(llm.calls) == 1


@pytest.mark.asyncio
async def test_bounded_answer_shortening_excludes_company():
    from app.modules.karen.assistant_response import AssistantResponse

    llm = FakeLLM(json.dumps({
        "answer": "Company information.\\n\\n" * 250,
        "evidence_ids": ["source-1"],
        "evidence_status": "supported",
    }))

    with pytest.raises(ResponseGenerationError):
        await run_generation(
            llm,
            response_model=AssistantResponse,
            allow_answer_shortening=True,
        )

    assert len(llm.calls) == 1
