from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def pipeline_channel(meeting_id: str) -> str:
    return f"pipeline:{meeting_id}"


class RedisSubscription:
    """One WebSocket client's view of a meeting's events; ``get()`` mirrors ``asyncio.Queue.get``."""

    def __init__(self, pubsub: Any) -> None:
        self._pubsub = pubsub

    async def get(self) -> dict[str, Any]:
        while True:
            message = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None:
                continue
            try:
                event = json.loads(message["data"])
            except (ValueError, TypeError):
                continue
            if isinstance(event, dict):
                return event

    async def close(self) -> None:
        try:
            await self._pubsub.unsubscribe()
            await self._pubsub.aclose()
        except Exception:  # connection already gone
            logger.debug("pubsub close failed", exc_info=True)


class PipelineEventBroadcaster:
    """Redis pub/sub fan-out, so events published by Celery workers reach any API process."""

    def __init__(self, redis_url: str = "redis://localhost:6379/0") -> None:
        self.redis_url = redis_url
        self._redis: Any = None

    async def _get_redis(self) -> Any:
        if self._redis is None:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
        return self._redis

    async def publish(self, meeting_id: str, event: dict[str, Any]) -> None:
        redis = await self._get_redis()
        event["meeting_id"] = meeting_id
        await redis.publish(pipeline_channel(meeting_id), json.dumps(event, default=str))

    async def subscribe(self, meeting_id: str) -> RedisSubscription:
        redis = await self._get_redis()
        pubsub = redis.pubsub()
        await pubsub.subscribe(pipeline_channel(meeting_id))
        return RedisSubscription(pubsub)

    async def unsubscribe(self, meeting_id: str, subscription: RedisSubscription) -> None:
        await subscription.close()

    async def close(self) -> None:
        if self._redis:
            await self._redis.aclose()
            self._redis = None


def publish_pipeline_event_sync(redis_url: str, meeting_id: str, event_type: str, **fields: Any) -> None:
    """Best-effort publish from synchronous Celery tasks. Never raises: progress events are not worth failing a job."""
    try:
        import redis

        client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            payload = {"type": event_type, "meeting_id": meeting_id, **fields}
            client.publish(pipeline_channel(meeting_id), json.dumps(payload, default=str))
        finally:
            client.close()
    except Exception:
        logger.warning("Could not publish pipeline event %s for meeting %s", event_type, meeting_id, exc_info=True)


class InMemoryPipelineBroadcaster:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}

    async def publish(self, meeting_id: str, event: dict[str, Any]) -> None:
        event["meeting_id"] = meeting_id
        for queue in self._subscribers.get(meeting_id, []):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(self, meeting_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(meeting_id, []).append(queue)
        return queue

    async def unsubscribe(self, meeting_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        if meeting_id in self._subscribers:
            self._subscribers[meeting_id] = [q for q in self._subscribers[meeting_id] if q is not queue]


_broadcaster: PipelineEventBroadcaster | None = None


def get_pipeline_broadcaster() -> PipelineEventBroadcaster:
    global _broadcaster
    if _broadcaster is None:
        from app.core.config import get_settings

        _broadcaster = PipelineEventBroadcaster(get_settings().redis_url)
    return _broadcaster
