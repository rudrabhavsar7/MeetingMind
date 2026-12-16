import asyncio

import pytest


@pytest.mark.asyncio
async def test_in_memory_broadcaster_publish_subscribe():
    from app.services.pipeline_events import InMemoryPipelineBroadcaster

    broadcaster = InMemoryPipelineBroadcaster()
    queue = await broadcaster.subscribe("test-meeting-1")

    await broadcaster.publish("test-meeting-1", {"type": "transcription_started"})

    event = await asyncio.wait_for(queue.get(), timeout=1.0)
    assert event["type"] == "transcription_started"
    assert event["meeting_id"] == "test-meeting-1"

    await broadcaster.unsubscribe("test-meeting-1", queue)


@pytest.mark.asyncio
async def test_in_memory_broadcaster_multiple_subscribers():
    from app.services.pipeline_events import InMemoryPipelineBroadcaster

    broadcaster = InMemoryPipelineBroadcaster()
    q1 = await broadcaster.subscribe("test-meeting-2")
    q2 = await broadcaster.subscribe("test-meeting-2")

    await broadcaster.publish("test-meeting-2", {"type": "summary_generated"})

    e1 = await asyncio.wait_for(q1.get(), timeout=1.0)
    e2 = await asyncio.wait_for(q2.get(), timeout=1.0)
    assert e1["type"] == "summary_generated"
    assert e2["type"] == "summary_generated"


def test_pipeline_events_module_importable():
    from app.api.v1.pipeline_events import router

    assert hasattr(router, "websocket")


def test_pipeline_broadcaster_singleton():
    from app.services.pipeline_events import PipelineEventBroadcaster, get_pipeline_broadcaster

    b1 = get_pipeline_broadcaster()
    b2 = get_pipeline_broadcaster()
    assert b1 is b2
    assert isinstance(b1, PipelineEventBroadcaster)  # Redis-backed: workers publish from other processes


def test_task_events_are_published_to_the_meeting_channel():
    import json
    from unittest.mock import MagicMock, patch

    from app.services.pipeline_events import publish_pipeline_event_sync

    client = MagicMock()
    with patch("redis.Redis.from_url", return_value=client):
        publish_pipeline_event_sync("redis://x", "m-1", "transcription_started", segments=3)

    channel, payload = client.publish.call_args.args
    assert channel == "pipeline:m-1"
    assert json.loads(payload) == {"type": "transcription_started", "meeting_id": "m-1", "segments": 3}


def test_publishing_never_raises_when_redis_is_down():
    from unittest.mock import patch

    from app.services.pipeline_events import publish_pipeline_event_sync

    with patch("redis.Redis.from_url", side_effect=ConnectionError("down")):
        publish_pipeline_event_sync("redis://x", "m-1", "transcription_started")  # must not raise


def test_failure_event_is_only_sent_when_retries_are_exhausted():
    from types import SimpleNamespace
    from unittest.mock import patch

    from app.tasks.events import emit_failure

    with patch("app.tasks.events.emit") as emit:
        emit_failure(SimpleNamespace(request=SimpleNamespace(retries=1), max_retries=3), "m-1", "transcription", "X")
        emit.assert_not_called()
        emit_failure(SimpleNamespace(request=SimpleNamespace(retries=3), max_retries=3), "m-1", "transcription", "X")
        assert [c.args[1] for c in emit.call_args_list] == ["transcription_failed", "meeting_failed"]
