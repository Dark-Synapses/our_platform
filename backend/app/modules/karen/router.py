import asyncio
import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.auth.router import check_origin
from app.modules.karen.context import (
    ConversationTurn,
    KarenSessionState,
)
from app.modules.karen.execution import build_execution_graph
from app.modules.karen.llm import LLMBusy
from app.modules.karen.resolver import ContextResolver
from app.modules.karen.session import (
    SessionConflict,
    SessionExpired,
    SessionUnavailable,
)

router = APIRouter(prefix="/karen", tags=["karen"])


@router.get("/health", include_in_schema=False)
async def health(request: Request):
    runtime = getattr(request.app.state, "karen", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Karen disabled")
    # Passive public probe: never trigger expensive model work from HTTP.
    return {"status": "initialized" if runtime.resources else "idle"}


# Public conversational API.




logger = logging.getLogger(__name__)

CHAT_COOKIE = "ds_karen_session"
CHAT_COOKIE_PATH = "/api/v1/karen"

RATE_LIMIT = 12
RATE_WINDOW = 60

RATE_SCRIPT = """
local count = redis.call("INCR", KEYS[1])
if count == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
return count
"""


class ChatRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    message: str = Field(
        min_length=1,
        max_length=2000,
    )

    @field_validator("message")
    @classmethod
    def validate_message(cls, value):
        value = value.strip()

        if not value:
            raise ValueError("Empty message")

        return value


class ChatResponse(BaseModel):
    answer: str

    suggested_action: Literal[
        "contact",
        "service_request",
    ] | None = None


async def enforce_rate_limit(request, sessions):

    import hashlib

    address = (
        request.client.host
        if request.client
        else "unknown"
    )

    digest = hashlib.sha256(
        address.encode()
    ).hexdigest()

    count = await sessions._redis().eval(
        RATE_SCRIPT,
        1,
        "karen:rate:v1:" + digest,
        RATE_WINDOW,
    )

    if count > RATE_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="Too many messages. Please try again shortly.",
            headers={"Retry-After": str(RATE_WINDOW)},
        )


def valid_session_id(value):

    if not value:
        return False

    try:
        parsed = UUID(value)
        return parsed.version == 4 and parsed.hex == value
    except (ValueError, TypeError):
        return False


def append_conversation(candidate, message, answer):

    updated = candidate.model_copy(deep=True)

    updated.recent_messages = (
        updated.recent_messages + [
            ConversationTurn(
                role="user",
                content=message,
            ),
            ConversationTurn(
                role="assistant",
                content=answer,
            ),
        ]
    )[-8:]

    return KarenSessionState.model_validate_json(
        updated.model_dump_json()
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    data: ChatRequest,
    request: Request,
    response: Response,
):

    check_origin(request)

    state = request.app.state

    runtime = getattr(state, "karen", None)
    llm = getattr(state, "karen_llm", None)
    sessions = getattr(state, "karen_sessions", None)

    if any(
        item is None
        for item in (runtime, llm, sessions)
    ):
        raise HTTPException(
            status_code=503,
            detail="Karen is currently unavailable.",
        )

    created = False
    committed = False
    original = None

    try:

        await enforce_rate_limit(request, sessions)

        session_id = request.cookies.get(CHAT_COOKIE)

        if valid_session_id(session_id):

            try:
                original = await sessions.load(session_id)
            except SessionExpired:
                original = None

        if original is None:
            original = await sessions.create()
            created = True

        graph = build_execution_graph(
            ContextResolver(llm),
            qualification_llm=llm,
            retrieval_runtime=runtime,
            enable_focus_lifecycle=True,
            response_llm=llm,
        )

        result = await asyncio.wait_for(
            graph.ainvoke({
                "original": original,
                "message": data.message,
            }),
            timeout=120,
        )

        generated = result["generated_response"].response

        candidate = result["candidate"]

        if result.get("qualification_route") == "out_of_scope":
            candidate = original

        candidate = append_conversation(
            candidate,
            data.message,
            generated.answer,
        )

        saved = await sessions.save(candidate)
        committed = True

        response.set_cookie(
            key=CHAT_COOKIE,
            value=saved.session_id,
            httponly=True,
            secure=state.cookie_secure,
            samesite="strict",
            max_age=sessions.ttl,
            path=CHAT_COOKIE_PATH,
        )

        response.headers["Cache-Control"] = "no-store"

        suggested_action = None

        if result["route"] == "action":
            intent = result["resolved"].resolution.intent

            if intent in {"contact", "service_request"}:
                suggested_action = intent

        return ChatResponse(
            answer=generated.answer,
            suggested_action=suggested_action,
        )

    except HTTPException:
        raise

    except SessionConflict:
        raise HTTPException(
            status_code=409,
            detail="Another message is being processed. Please retry.",
        ) from None

    except SessionExpired:
        raise HTTPException(
            status_code=409,
            detail="Conversation expired. Please retry.",
        ) from None

    except LLMBusy as exc:
        raise HTTPException(
            status_code=503,
            detail="Karen is busy. Please try again shortly.",
            headers={
                "Retry-After": str(exc.retry_after),
                "Cache-Control": "no-store",
            },
        ) from None

    except (SessionUnavailable, TimeoutError):
        raise HTTPException(
            status_code=503,
            detail="Karen is temporarily unavailable.",
        ) from None

    except Exception as exc:

        logger.warning(
            "Karen chat failed: %s code=%s",
            type(exc).__name__,
            getattr(exc, "code", "unclassified")
            if type(exc).__name__ in {
                "ResolutionError", "ResponseGenerationError", "LLMJSONValidationFailed"
            }
            else "unclassified",
        )

        raise HTTPException(
            status_code=503,
            detail="Karen could not complete this message. Please retry.",
        ) from None

    finally:

        if created and not committed and original is not None:

            try:
                await sessions.delete(original.session_id)
            except Exception:
                logger.warning("Karen session cleanup failed")
