"""Redis compatibility and persistence of conversational focus."""

import json
import os

import pytest
import pytest_asyncio

from app.core.config import Settings
from app.modules.karen.context import (
    ConversationFocus,
    ProjectTopic,
)
from app.modules.karen.session import (
    SessionConflict,
    SessionExpired,
    SessionStore,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("DS_TEST_KAREN_REDIS") != "1",
        reason="Redis integration disabled",
    ),
]


@pytest_asyncio.fixture
async def sessions():
    store = SessionStore(Settings())
    created = []

    async def create():
        state = await store.create()
        created.append(state.session_id)
        return state

    try:
        yield store, create
    finally:
        try:
            for session_id in created:
                await store.delete(session_id)
        finally:
            await store.close()


async def write_legacy(store, state):
    payload = state.model_dump(mode="json")
    payload.pop("conversation_focus", None)

    await store._redis().set(
        store._key(state.session_id),
        json.dumps(payload),
        xx=True,
        keepttl=True,
    )


async def test_legacy_session_without_focus(sessions):
    store, create = sessions
    state = await create()

    await write_legacy(store, state)

    loaded = await store.load(state.session_id)

    assert loaded.conversation_focus is None
    assert loaded.schema_version == 1
    assert loaded == state


async def test_company_focus_roundtrip(sessions):
    store, create = sessions
    state = await create()

    state.conversation_focus = ConversationFocus(
        domain="company",
        subject="Dark Synapses digital forensics",
    )

    saved = await store.save(state)
    loaded = await store.load(state.session_id)

    assert loaded == saved
    assert loaded.revision == state.revision + 1
    assert loaded.conversation_focus.domain == "company"


async def test_technical_focus_roundtrip(sessions):
    store, create = sessions
    state = await create()

    topic = ProjectTopic(
        title="Acoustic anomaly detection",
        constraints={"ram": "512 MB"},
    )

    state.topics[topic.topic_id] = topic
    state.active_topic_id = topic.topic_id

    state.conversation_focus = ConversationFocus(
        domain="technical",
        subject=topic.title,
        related_topic_id=topic.topic_id,
    )

    saved = await store.save(state)
    loaded = await store.load(state.session_id)

    assert loaded == saved
    assert loaded.active_topic == topic

    assert (
        loaded.conversation_focus.related_topic_id
        == topic.topic_id
    )


async def test_legacy_upgrade_preserves_project(sessions):
    store, create = sessions
    state = await create()

    topic = ProjectTopic(
        title="Acoustic anomaly detection",
        requirements={"data": "healthy recordings only"},
    )

    state.topics[topic.topic_id] = topic
    state.active_topic_id = topic.topic_id

    saved = await store.save(state)
    await write_legacy(store, saved)

    legacy = await store.load(state.session_id)

    assert legacy.conversation_focus is None

    legacy.conversation_focus = ConversationFocus(
        domain="company",
        subject="Dark Synapses AI services",
    )

    upgraded = await store.save(legacy)
    loaded = await store.load(state.session_id)

    assert loaded == upgraded
    assert loaded.topics == saved.topics
    assert loaded.active_topic_id == saved.active_topic_id
    assert loaded.schema_version == 1


async def test_stale_focus_update_rejected(sessions):
    store, create = sessions
    state = await create()

    first = await store.load(state.session_id)
    second = await store.load(state.session_id)

    first.conversation_focus = ConversationFocus(
        domain="company",
        subject="Digital forensics",
    )

    second.conversation_focus = ConversationFocus(
        domain="company",
        subject="Cybersecurity",
    )

    saved = await store.save(first)

    with pytest.raises(SessionConflict):
        await store.save(second)

    assert await store.load(state.session_id) == saved


async def test_invalid_focus_reference_rejected(sessions):
    store, create = sessions
    state = await create()

    state.conversation_focus = ConversationFocus(
        domain="technical",
        subject="Unknown project",
        related_topic_id="missing-project",
    )

    with pytest.raises(ValueError):
        await store.save(state)

    loaded = await store.load(state.session_id)

    assert loaded.conversation_focus is None
    assert loaded.revision == 0


async def test_focus_update_preserves_absolute_lifetime(sessions):
    store, create = sessions
    state = await create()

    state.conversation_focus = ConversationFocus(
        domain="company",
        subject="AI services",
    )

    saved = await store.save(state)

    assert saved.created_at == state.created_at

    key = store._key(state.session_id)
    expiry = await store._redis().pexpiretime(key)

    absolute_deadline = int(
        (state.created_at.timestamp() + store.MAX_AGE)
        * 1000
    )

    assert 0 < expiry <= absolute_deadline

    # Expire only this test-owned session.
    await store._redis().pexpire(key, 0)

    with pytest.raises(SessionExpired):
        await store.load(state.session_id)


async def test_focus_session_isolation(sessions):
    store, create = sessions

    first = await create()
    second = await create()

    first.conversation_focus = ConversationFocus(
        domain="company",
        subject="PRIVATE_SESSION_ALPHA",
    )

    second.conversation_focus = ConversationFocus(
        domain="company",
        subject="PRIVATE_SESSION_BETA",
    )

    await store.save(first)
    await store.save(second)

    loaded_first = await store.load(first.session_id)
    loaded_second = await store.load(second.session_id)

    assert loaded_first.conversation_focus.subject == (
        "PRIVATE_SESSION_ALPHA"
    )

    assert loaded_second.conversation_focus.subject == (
        "PRIVATE_SESSION_BETA"
    )

    assert "PRIVATE_SESSION_BETA" not in (
        loaded_first.model_dump_json()
    )

    assert "PRIVATE_SESSION_ALPHA" not in (
        loaded_second.model_dump_json()
    )
