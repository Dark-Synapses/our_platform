"""Bounded asynchronous Groq transport; no conversation storage."""

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass

karen_logger = logging.getLogger("app.modules.karen")
karen_logger.setLevel(logging.INFO)

if not karen_logger.handlers:
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s"
        )
    )
    karen_logger.addHandler(handler)

karen_logger.propagate = False

logger = logging.getLogger(__name__)


class LLMUnavailable(Exception):
    pass


class LLMJSONValidationFailed(LLMUnavailable):
    code = "provider_json_validate_failed"


class LLMBusy(LLMUnavailable):
    def __init__(self, message="LLM busy", retry_after=30):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    model: str
    reasoning_tokens: int | None = None


class KarenLLM:
    def __init__(self, config, factory=None, cooldown_redis=None):
        self.config = config
        self.factory = factory or self._create_client
        self.client = None
        self.pending = 0
        self.closed = False
        self.tasks = set()
        self.cooldown_redis = cooldown_redis
        self.cooldown_key = f"karen:provider:groq:v1:{config.karen_llm_model}"
        self.cooldown_until = 0.0

    async def check_cooldown(self):
        remaining = self.cooldown_until - time.monotonic()
        if remaining > 0:
            raise LLMBusy("Provider cooldown", math.ceil(remaining))
        if self.cooldown_redis is not None:
            try:
                async with asyncio.timeout(3):
                    ttl = await self.cooldown_redis().pttl(self.cooldown_key)
            except Exception:
                raise LLMUnavailable("Provider admission unavailable") from None
            if ttl > 0:
                raise LLMBusy("Provider cooldown", math.ceil(ttl / 1000))
            if ttl == -1:
                raise LLMUnavailable("Invalid provider cooldown")

    async def record_cooldown(self, delay):
        self.cooldown_until = max(
            self.cooldown_until, time.monotonic() + delay,
        )
        if self.cooldown_redis is not None:
            try:
                async with asyncio.timeout(3):
                    await self.cooldown_redis().eval(
                        """
                        local ttl = redis.call('PTTL', KEYS[1])
                        if ttl < tonumber(ARGV[1]) then
                            redis.call('PSETEX', KEYS[1], ARGV[1], '1')
                        end
                        return 1
                        """,
                        1, self.cooldown_key, math.ceil(delay * 1000),
                    )
            except Exception:
                logger.warning("KAREN_COOLDOWN_PUBLISH_FAILED")


    def _create_client(self):
        from groq import AsyncGroq

        key = self.config.karen_groq_api_key
        if not key or not key.get_secret_value().strip():
            raise LLMUnavailable("LLM not configured")
        return AsyncGroq(
            api_key=key.get_secret_value(), timeout=30, max_retries=0
        )

    async def generate(
        self, messages, *, response_format=None, reasoning_effort=None
    ):
        if self.closed:
            raise LLMUnavailable("LLM closed")
        if self.pending >= self.config.karen_llm_concurrency:
            raise LLMBusy("LLM busy")
        started = time.monotonic()

        schema = (
            response_format.get("json_schema", {})
            if isinstance(response_format, dict)
            else {}
        )

        stage = schema.get("name", "unstructured")
        completion_budget = 1536 if stage == "karen_assistant_response" else 768

        self.pending += 1
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            await self.check_cooldown()
            if self.client is None:
                self.client = self.factory()
            options = {}
            if response_format is not None:
                options["response_format"] = response_format

            if reasoning_effort is not None:
                options["reasoning_effort"] = reasoning_effort

            async with asyncio.timeout(30):
                for attempt in range(2):
                    try:
                        response = await self.client.chat.completions.create(
                            model=self.config.karen_llm_model,
                            messages=messages,
                            temperature=0.2,
                            max_completion_tokens=completion_budget,
                            **options,
                        )
                        break
                    except Exception as exc:
                        status = getattr(exc, "status_code", None)
                        body = getattr(exc, "body", None)
                        error = (
                            body.get("error", body)
                            if isinstance(body, dict) else None
                        )
                        if (
                            status == 400
                            and isinstance(error, dict)
                            and error.get("code") == "json_validate_failed"
                        ):
                            logger.warning(
                                "KAREN_JSON_FAILURE stage=%s attempt=%s",
                                stage, attempt + 1,
                            )
                            if (
                                attempt == 0
                                and isinstance(response_format, dict)
                                and response_format.get("type") == "json_schema"
                                and isinstance(schema.get("schema"), dict)
                            ):
                                await self.check_cooldown()
                                messages = [
                                    {
                                        "role": "system",
                                        "content": (
                                            "Return only one JSON object matching "
                                            "this schema. No markdown fences.\n"
                                            + json.dumps(schema["schema"])
                                        ),
                                    },
                                    *messages,
                                ]
                                options["response_format"] = {
                                    "type": "json_object"
                                }
                                logger.warning(
                                    "KAREN_JSON_RECOVERY stage=%s", stage
                                )
                                continue
                            raise LLMJSONValidationFailed(
                                "Provider JSON validation failed"
                            ) from None
                        if status != 429:
                            raise

                        headers = getattr(
                            getattr(exc, "response", None),
                            "headers", {},
                        ) or {}

                        raw = headers.get("retry-after")

                        body = getattr(exc, "body", None)

                        if isinstance(body, dict):
                            error = body.get("error", body)

                            if isinstance(error, dict):
                                logger.warning(
                                    "KAREN_PROVIDER_ERROR "
                                    "type=%s code=%s",
                                    error.get("type"),
                                    error.get("code"),
                                )


                        logger.warning(
                            "KAREN_RATE_LIMIT stage=%s "
                            "retry_after=%s "
                            "remaining_requests=%s "
                            "remaining_tokens=%s "
                            "reset_requests=%s "
                            "reset_tokens=%s",
                            stage,
                            raw,
                            headers.get(
                                "x-ratelimit-remaining-requests"
                            ),
                            headers.get(
                                "x-ratelimit-remaining-tokens"
                            ),
                            headers.get(
                                "x-ratelimit-reset-requests"
                            ),
                            headers.get(
                                "x-ratelimit-reset-tokens"
                            ),
                        )

                        try:
                            delay = float(raw)
                            if not 0 <= delay < float("inf"):
                                delay = 30
                        except (ValueError, TypeError):
                            delay = 30

                        delay = max(1, delay)

                        delay = min(86400, delay)
                        # Shared deployments reject rather than retry in place.
                        if self.cooldown_redis is not None or delay > 5 or attempt:
                            await self.record_cooldown(delay)

                        if (
                            self.cooldown_redis is None
                            and attempt == 0 and delay <= 5
                        ):
                            await asyncio.sleep(delay)
                            continue

                        raise LLMBusy(
                            "Provider rate limit",
                            retry_after=min(
                                86400,
                                math.ceil(delay),
                            ),
                        ) from None
            text = response.choices[0].message.content
            usage = response.usage
            if not text or not text.strip() or usage is None:
                raise LLMUnavailable("Incomplete LLM response")
            if response.choices[0].finish_reason != "stop":
                raise LLMUnavailable("Incomplete LLM completion")
            details = getattr(usage, "completion_tokens_details", None)
            reasoning = getattr(details, "reasoning_tokens", None)
            logger.info(
                "KAREN_USAGE stage=%s model=%s "
                "input=%s output=%s total=%s "
                "reasoning=%s latency_ms=%.2f",
                stage,
                response.model,
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.total_tokens,
                reasoning,
                (time.monotonic() - started) * 1000,
            )

            return LLMResult(
                text, usage.prompt_tokens, usage.completion_tokens,
                usage.total_tokens, response.model, reasoning,
            )
        except LLMUnavailable:
            raise
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            body = getattr(exc, "body", None)
            error = body.get("error", body) if isinstance(body, dict) else None
            if (
                status == 400
                and isinstance(error, dict)
                and error.get("code") == "json_validate_failed"
            ):
                raise LLMJSONValidationFailed(
                    "Provider JSON validation failed"
                ) from None
            logger.warning(
                "KAREN_PROVIDER_FAILURE stage=%s status=%s", stage, status
            )
            if status == 429:
                raise LLMBusy("Provider rate limit") from None
            raise LLMUnavailable("LLM request failed") from None
        finally:
            self.pending -= 1
            self.tasks.discard(task)

    async def close(self):
        self.closed = True
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.client is not None:
            await self.client.close()
            self.client = None
