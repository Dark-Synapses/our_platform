import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import Settings
from app.modules.karen.router import (
    CHAT_COOKIE,
    router,
)
from app.modules.karen.session import SessionStore

pytestmark = pytest.mark.skipif(
    os.getenv("DS_TEST_KAREN_REDIS") != "1",
    reason="Redis integration requires explicit opt-in",
)


@pytest.mark.asyncio
async def test_chat_http_lifecycle(monkeypatch):

    config = Settings()
    sessions = SessionStore(config)

    # Isolate test keys from real conversations.
    sessions.PREFIX = (
        "karen:test:chat:" + uuid4().hex + ":"
    )

    app = FastAPI()

    app.state.karen = object()
    app.state.karen_llm = object()
    app.state.karen_sessions = sessions
    app.state.cookie_secure = False
    app.state.allowed_origins = {
        "http://testserver"
    }

    app.include_router(router, prefix="/api/v1")

    rate_limit = AsyncMock()

    monkeypatch.setattr(
        "app.modules.karen.router.enforce_rate_limit",
        rate_limit,
    )

    async def execute(payload):

        original = payload["original"]

        return {
            "candidate": original.model_copy(deep=True),
            "route": "general",
            "generated_response": SimpleNamespace(
                response=SimpleNamespace(
                    answer="Welcome to Dark Synapses."
                )
            ),
        }

    graph = SimpleNamespace(
        ainvoke=AsyncMock(side_effect=execute)
    )

    monkeypatch.setattr(
        "app.modules.karen.router.build_execution_graph",
        lambda *args, **kwargs: graph,
    )

    transport = httpx.ASGITransport(app=app)

    headers = {"Origin": "http://testserver"}

    endpoint = "/api/v1/karen/chat"

    try:

        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers=headers,
            ) as client_a,

            httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers=headers,
            ) as client_b,
        ):

            # First conversation.
            response = await client_a.post(
                endpoint,
                json={"message": "Hello Karen"},
            )

            assert response.status_code == 200, response.text

            assert response.json() == {
                "answer": "Welcome to Dark Synapses.",
                "suggested_action": None,
            }

            cookie = response.headers["set-cookie"].lower()

            assert "httponly" in cookie
            assert "samesite=strict" in cookie
            assert "path=/api/v1/karen" in cookie

            assert response.headers["cache-control"] == "no-store"

            session_a = client_a.cookies.get(CHAT_COOKIE)

            saved = await sessions.load(session_a)

            assert saved.revision == 1
            assert len(saved.recent_messages) == 2

            # Continue the same conversation.
            response = await client_a.post(
                endpoint,
                json={"message": "Tell me more"},
            )

            assert response.status_code == 200

            assert client_a.cookies.get(CHAT_COOKIE) == session_a

            saved = await sessions.load(session_a)

            assert saved.revision == 2
            assert len(saved.recent_messages) == 4

            # Independent visitor.
            response = await client_b.post(
                endpoint,
                json={"message": "Independent visitor"},
            )

            assert response.status_code == 200

            session_b = client_b.cookies.get(CHAT_COOKIE)

            assert session_a != session_b

            saved_b = await sessions.load(session_b)

            assert saved_b.revision == 1
            assert len(saved_b.recent_messages) == 2

            assert (
                saved_b.recent_messages[0].content
                == "Independent visitor"
            )

            # Invalid origin.
            response = await client_a.post(
                endpoint,
                headers={"Origin": "https://untrusted.example"},
                json={"message": "Invalid origin"},
            )

            assert response.status_code == 403

            # Invalid input.
            for message in ["", "   ", "x" * 2001]:

                response = await client_a.post(
                    endpoint,
                    json={"message": message},
                )

                assert response.status_code == 422

            # Failed generation must not commit state.
            graph.ainvoke.side_effect = RuntimeError(
                "Simulated generation failure"
            )

            response = await client_a.post(
                endpoint,
                json={"message": "Failed message"},
            )

            assert response.status_code == 503

            saved = await sessions.load(session_a)

            assert saved.revision == 2
            assert len(saved.recent_messages) == 4

            assert "Simulated generation failure" not in response.text

            # Disabled assistant.
            app.state.karen = None

            response = await client_a.post(
                endpoint,
                json={"message": "Disabled assistant"},
            )

            assert response.status_code == 503

    finally:

        redis = sessions._redis()

        async for key in redis.scan_iter(
            match=sessions.PREFIX + "*"
        ):
            await redis.delete(key)

        await sessions.close()


@pytest.mark.asyncio
async def test_chat_rate_limit(monkeypatch):

    from fastapi import HTTPException

    from app.modules.karen.router import (
        RATE_LIMIT,
        enforce_rate_limit,
    )

    redis = SimpleNamespace(
        eval=AsyncMock(
            side_effect=[RATE_LIMIT, RATE_LIMIT + 1]
        )
    )

    sessions = SimpleNamespace(
        _redis=lambda: redis
    )

    request = SimpleNamespace(
        client=SimpleNamespace(
            host="127.0.0.1"
        )
    )

    await enforce_rate_limit(request, sessions)

    with pytest.raises(HTTPException) as exc:

        await enforce_rate_limit(request, sessions)

    assert exc.value.status_code == 429
    assert "Retry-After" in exc.value.headers
