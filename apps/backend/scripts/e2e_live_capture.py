"""Drive a running MeetingMind stack the way the Chrome extension does, and prove the whole flow.

login -> extension session -> live meeting -> stream token -> WebSocket audio -> object-storage parts
-> /end -> finalize -> transcript -> summary -> embeddings -> cited search result.

    MM_EMAIL=... MM_PASSWORD=... python scripts/e2e_live_capture.py --audio clip.mp3 --expect nation,liberty

Optional: --drop-after / --gap exercise reconnect and lost audio; MM_S3_ENDPOINT, MM_S3_ACCESS_KEY,
MM_S3_SECRET_KEY, MM_S3_BUCKET additionally verify the stored parts. Needs ffmpeg, httpx and websockets.
Exits non-zero on the first failed check.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import struct
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import websockets

HEADER = struct.Struct(">4sIQHH")
FRAME_MS = 500
FRAME_BYTES = 16_000  # 500 ms of 16 kHz mono s16le, the extension's chunk size

started = time.monotonic()


def log(message: str) -> None:
    print(f"[{time.monotonic() - started:7.1f}s] {message}", flush=True)


def check(condition: object, message: str) -> None:
    if not condition:
        log(f"FAIL  {message}")
        sys.exit(1)
    log(f"ok    {message}")


def load_pcm(path: str, seconds: float) -> bytes:
    command = ["ffmpeg", "-v", "error", "-i", path, "-t", str(seconds), "-ar", "16000", "-ac", "1", "-f", "s16le", "-"]
    return subprocess.run(command, check=True, capture_output=True).stdout


def build_frames(pcm: bytes) -> list[bytes]:
    frames = []
    for sequence, offset in enumerate(range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)):
        header = HEADER.pack(b"MM01", sequence, sequence * FRAME_MS, FRAME_MS, 0)
        frames.append(header + pcm[offset : offset + FRAME_BYTES])
    return frames


def as_replay(frame: bytes) -> bytes:
    magic, sequence, start_ms, duration_ms, flags = HEADER.unpack_from(frame)
    return HEADER.pack(magic, sequence, start_ms, duration_ms, flags | 1) + frame[HEADER.size :]


class Stream:
    """One /stream socket, tracking the highest acknowledged sequence."""

    def __init__(self, url: str, token: str, client_id: str) -> None:
        self.url, self.token, self.client_id = url, token, client_id
        self.acked = -1
        self.pong = asyncio.Event()

    async def open(self, resume_from_sequence: int) -> dict[str, Any]:
        self.ws = await websockets.connect(self.url, subprotocols=["meetingmind.v1", self.token])  # type: ignore[list-item]
        await self.ws.send(
            json.dumps(
                {
                    "type": "stream_hello",
                    "protocol_version": "1.0",
                    "client_instance_id": self.client_id,
                    "resume_from_sequence": resume_from_sequence,
                    "audio": {"encoding": "pcm_s16le", "sample_rate_hz": 16000, "channels": 1, "recommended_chunk_ms": FRAME_MS},
                }
            )
        )
        ready: dict[str, Any] = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
        self.reader = asyncio.create_task(self._read())
        return ready

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                message = json.loads(raw)
                if message.get("type") == "audio_ack":
                    self.acked = max(self.acked, int(message["highest_contiguous_sequence"]))
                elif message.get("type") == "pong":
                    self.pong.set()
        except websockets.ConnectionClosed:
            pass

    async def wait_ack(self, sequence: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.acked < sequence and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        return self.acked >= sequence


async def list_parts(prefix: str) -> list[str]:
    from aiobotocore.session import get_session

    async with get_session().create_client(
        "s3",
        endpoint_url=os.environ["MM_S3_ENDPOINT"],
        aws_access_key_id=os.environ["MM_S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["MM_S3_SECRET_KEY"],
        region_name="us-east-1",
    ) as s3:
        keys: list[str] = []
        async for page in s3.get_paginator("list_objects_v2").paginate(Bucket=os.environ["MM_S3_BUCKET"], Prefix=prefix):
            keys += [item["Key"] for item in page.get("Contents", [])]
        return keys


async def collect_events(url: str, access_token: str, events: list[dict[str, Any]], subscribed: asyncio.Event) -> None:
    async with websockets.connect(url, subprotocols=["meetingmind.auth.v1", access_token]) as ws:  # type: ignore[list-item]
        async for raw in ws:
            event = json.loads(raw)
            if event.get("type") == "connected":
                subscribed.set()
            elif event.get("type") != "heartbeat":
                events.append(event)
                log(f"event {event.get('type')}")
                if event.get("type") in ("meeting_completed", "meeting_failed"):
                    return


async def run(args: argparse.Namespace) -> None:
    base = args.base.rstrip("/")
    api = f"{base}/api/v1"
    pcm = load_pcm(args.audio, args.seconds)
    frames = build_frames(pcm)
    check(len(frames) > 4, f"audio decoded: {len(frames)} frames ({len(frames) * FRAME_MS / 1000:.1f} s)")

    async with httpx.AsyncClient(timeout=180) as http:
        response = await http.post(f"{api}/auth/login", json={"email": os.environ["MM_EMAIL"], "password": os.environ["MM_PASSWORD"]})
        check(response.status_code == 200, f"login -> {response.status_code}")
        data = response.json()["data"]
        access, workspace = data["access_token"], data["user"]["workspaces"][0]["id"]
        user_auth = {"Authorization": f"Bearer {access}"}

        response = await http.post(
            f"{api}/extension/connect",
            headers=user_auth,
            json={"workspace_id": workspace, "extension_version": "1.0.0", "browser": "chrome", "permissions_granted": ["tabCapture"]},
        )
        check(response.status_code == 200, f"extension session -> {response.status_code}")
        extension_auth = {"Authorization": f"Bearer {response.json()['data']['extension_token']}"}

        client_id = str(uuid.uuid4())
        meetings = f"{api}/workspaces/{workspace}/meetings"
        response = await http.post(
            f"{meetings}/live",
            headers=extension_auth,
            json={
                "client_type": "chrome_extension",
                "source_type": "extension_capture",
                "source_app": "google_meet",
                "source_url": "https://meet.google.com/abc-defg-hij",
                "source_title": "E2E simulated capture",
                "visible_participants": [],
                "client_instance_id": client_id,
                "started_at": datetime.now(UTC).isoformat(),
            },
        )
        check(response.status_code == 201, f"live meeting -> {response.status_code}")
        live = response.json()["data"]
        meeting = live["meeting"]["id"]
        log(f"meeting {meeting}")
        log(f"stream_url {live['stream_url']}")

        events: list[dict[str, Any]] = []
        subscribed = asyncio.Event()
        events_url = f"{meetings}/{meeting}/pipeline-events".replace("http", "ws", 1)
        listener = asyncio.create_task(collect_events(events_url, access, events, subscribed))
        await asyncio.wait_for(subscribed.wait(), 10)

        stream = Stream(live["stream_url"], live["stream_token"], client_id)
        ready = await stream.open(-1)
        check(ready["type"] == "stream_ready", "stream_ready over the single-use stream token")
        await stream.ws.send(json.dumps({"type": "ping", "nonce": "e2e"}))
        await asyncio.wait_for(stream.pong.wait(), 10)
        log("ok    ping/pong")

        try:
            reuse = Stream(live["stream_url"], live["stream_token"], client_id)
            await reuse.open(-1)
            check(False, "a used stream token must be rejected")
        except (websockets.InvalidStatus, websockets.ConnectionClosed):
            log("ok    used stream token is rejected")

        gap_from, gap_to = (int(x) for x in args.gap.split(":")) if args.gap else (-1, -1)
        drop_at = int(args.drop_after * 1000 / FRAME_MS) if args.drop_after else -1
        stream_start = time.monotonic()
        for sequence, frame in enumerate(frames):
            if sequence == drop_at:
                stream.ws.transport.abort()  # network loss: no close handshake
                await stream.reader
                acked = stream.acked
                log(f"dropped the connection at frame {sequence}, last ack {acked}")
                response = await http.post(
                    f"{meetings}/{meeting}/stream-token",
                    headers=extension_auth,
                    json={"client_instance_id": client_id, "last_acknowledged_sequence": acked},
                )
                check(response.status_code == 200, f"new stream token -> {response.status_code}")
                token = response.json()["data"]
                stream = Stream(token["stream_url"], token["stream_token"], client_id)
                stream.acked = acked
                # The protocol wants the next sequence; "last-ack" reproduces the old extension bug.
                await stream.open(acked if args.resume == "last-ack" else acked + 1)
                for old in frames[acked + 1 : sequence]:
                    await stream.ws.send(as_replay(old))
                log(f"reconnected, replayed {max(0, sequence - acked - 1)} frames")
            if gap_from <= sequence <= gap_to:
                if sequence == gap_to:
                    await stream.ws.send(
                        json.dumps(
                            {
                                "type": "audio_gap",
                                "from_sequence": gap_from,
                                "to_sequence": gap_to,
                                "start_offset_ms": gap_from * FRAME_MS,
                                "end_offset_ms": (gap_to + 1) * FRAME_MS,
                            }
                        )
                    )
            else:
                await stream.ws.send(frame)
            delay = stream_start + (sequence + 1) * FRAME_MS / 1000 / args.speed - time.monotonic()
            await asyncio.sleep(max(0.0, delay))

        last = len(frames) - 1
        check(await stream.wait_ack(last, 5), f"all audio acknowledged within 5 s (ack {stream.acked}, last {last})")
        await stream.ws.close(1000, "Stopped")

        if os.environ.get("MM_S3_ENDPOINT"):
            parts = await list_parts(f"workspaces/{workspace}/meetings/{meeting}/live/parts/")
            check(parts, f"{len(parts)} audio parts in object storage")

        end_body = {"ended_at": datetime.now(UTC).isoformat(), "reason": "user_stopped"}
        ended = time.monotonic()
        response = await http.post(f"{meetings}/{meeting}/end", headers=extension_auth, json=end_body)
        check(response.status_code == 200 and response.json()["data"]["queued_task_id"], f"/end queued processing ({response.status_code})")
        response = await http.post(f"{meetings}/{meeting}/end", headers=extension_auth, json=end_body)
        check(response.status_code == 200 and response.json()["data"]["queued_task_id"] is None, "second /end queues nothing")

        try:
            await asyncio.wait_for(listener, args.timeout)
        except TimeoutError:
            pass
        types = [event["type"] for event in events]
        status = (await http.get(f"{meetings}/{meeting}", headers=user_auth)).json()["data"]["status"]
        check("meeting_completed" in types and status == "completed", f"pipeline completed (status={status}, events={types})")
        log(f"/end to meeting_completed: {time.monotonic() - ended:.1f} s")

        response = await http.get(f"{meetings}/{meeting}", headers=user_auth)
        retained = response.json()["data"]["raw_audio_retained"]
        log(f"raw audio retained: {retained}")
        if os.environ.get("MM_S3_ENDPOINT"):
            prefix = f"workspaces/{workspace}/meetings/{meeting}/live/"
            keys = await list_parts(prefix)
            if retained:
                check(f"{prefix}audio.wav" in keys, "assembled audio.wav is kept in object storage")
            else:
                # The purge task runs after transcription, so give it a moment.
                for _ in range(60):
                    if not keys:
                        break
                    await asyncio.sleep(1)
                    keys = await list_parts(prefix)
                check(not keys, f"no live audio left in object storage ({len(keys)} objects)")

        response = await http.get(f"{meetings}/{meeting}/media-url", headers=user_auth)
        if retained:
            check(response.status_code == 200, f"media-url -> {response.status_code}")
            audio = await http.get(response.json()["media_url"], headers={"Range": "bytes=0-3"})
            check(audio.status_code == 206 and audio.content == b"RIFF", f"recording downloads through nginx ({audio.status_code})")
        else:
            check(response.status_code == 404, f"no recording is offered (media-url -> {response.status_code})")

        response = await http.get(f"{meetings}/{meeting}/transcript", headers=user_auth)
        check(response.status_code == 200, f"transcript -> {response.status_code}")
        transcript = response.text.lower()
        expected = [word.strip().lower() for word in args.expect.split(",") if word.strip()]
        check(all(word in transcript for word in expected), f"transcript contains {expected}")

        response = await http.get(f"{meetings}/{meeting}/summaries", headers=user_auth)
        check(response.status_code == 200 and response.json()["data"], f"summary version stored ({response.status_code})")
        summary = response.json()["data"][0]["executive_summary"]
        log(f"summary: {summary[:300]!r}")
        check(summary.strip() and summary != "Summary generation failed.", "summary was really generated")

        for name in ("action-items", "decisions", "exports/markdown"):
            response = await http.get(f"{meetings}/{meeting}/{name}", headers=user_auth)
            check(response.status_code == 200, f"{name} -> {response.status_code}, {len(response.json().get('data', []))} items")

        rag = f"{api}/workspaces/{workspace}/rag/chat"
        response = await http.post(rag, headers=user_auth, json={"question": args.question})
        check(response.status_code == 200, f"search -> {response.status_code}")
        result = response.json()
        check(result["citations"], f"search returned {len(result['citations'])} citations")
        top = result["citations"][0]
        log(f"top citation score={top['score']} text={top['text'][:120]!r}")
        log(f"answer: {result['answer'][:300]!r}")
        # Earlier runs of the same clip tie on score, so accept this meeting anywhere at the top score.
        best = {c["meeting_id"] for c in result["citations"] if c["score"] >= top["score"]}
        check(meeting in best, "this meeting is a top-scoring citation across the whole workspace")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="http://localhost", help="public URL of the stack (nginx)")
    parser.add_argument("--audio", required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--speed", type=float, default=1.0, help="1.0 streams in real time, like the extension")
    parser.add_argument("--expect", default="", help="comma-separated words the transcript must contain")
    parser.add_argument("--question", default="What was said about the nation and liberty?")
    parser.add_argument("--drop-after", type=float, default=0, help="abort the socket after this many seconds and reconnect")
    parser.add_argument("--resume", choices=["next", "last-ack"], default="next", help="what stream_hello sends on reconnect")
    parser.add_argument("--gap", default="", help="FROM:TO frame sequences to lose and report with audio_gap")
    parser.add_argument("--timeout", type=float, default=600, help="seconds to wait for the pipeline")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
