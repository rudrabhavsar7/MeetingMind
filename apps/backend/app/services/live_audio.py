"""Live-capture audio handling shared by the API (writer) and the worker (assembler).

Frames arrive over the WebSocket as ``MM01`` binary messages (04-backend/realtime-protocol.md §3).
The API persists them to object storage in short *parts*, keyed by their start offset, and only
acknowledges a frame once its part is stored. Because parts are addressed by time offset, replayed
frames, reconnects to a different API process and restarts all converge on the same audio. The
worker later stitches the parts into one WAV (zero-filling any gap) and transcribes that.
"""

from __future__ import annotations

import struct
import uuid
import wave
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

MAGIC = b"MM01"
HEADER = struct.Struct(">4sIQHH")  # magic, sequence, start_ms, duration_ms, flags
HEADER_BYTES = HEADER.size  # 20
MAX_PCM_BYTES = 16_000  # 500 ms of 16 kHz mono s16le
MAX_SEQUENCE = 0xFFFF_FFFF
MAX_TRACKED_GAPS = 1_000  # bounds memory if a client floods audio_gap messages
SAMPLE_RATE_HZ = 16_000
BYTES_PER_MS = SAMPLE_RATE_HZ * 2 // 1000  # 32


class FrameError(ValueError):
    """The binary message is not a valid MM01 audio frame."""


@dataclass(frozen=True)
class Frame:
    sequence: int
    start_ms: int
    duration_ms: int
    flags: int
    pcm: bytes


def parse_frame(message: bytes) -> Frame:
    if len(message) < HEADER_BYTES:
        raise FrameError("frame shorter than the 20-byte header")
    magic, sequence, start_ms, duration_ms, flags = HEADER.unpack_from(message)
    if magic != MAGIC:
        raise FrameError("bad magic")
    pcm = message[HEADER_BYTES:]
    if not pcm or len(pcm) > MAX_PCM_BYTES or len(pcm) % 2:
        raise FrameError("invalid PCM payload size")
    return Frame(sequence=sequence, start_ms=start_ms, duration_ms=duration_ms, flags=flags, pcm=pcm)


def live_prefix(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    """Everything captured live for a meeting: the parts and the assembled WAV."""
    return f"workspaces/{workspace_id}/meetings/{meeting_id}/live/"


def import_prefix(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    """Recordings uploaded for a meeting."""
    return f"workspaces/{workspace_id}/meetings/{meeting_id}/imports/"


def raw_audio_prefixes(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> tuple[str, str]:
    """Where a meeting's raw audio lives: all of it is subject to the retention setting."""
    return live_prefix(workspace_id, meeting_id), import_prefix(workspace_id, meeting_id)


def parts_prefix(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    return f"workspaces/{workspace_id}/meetings/{meeting_id}/live/parts/"


def part_key(workspace_id: uuid.UUID, meeting_id: uuid.UUID, start_ms: int) -> str:
    return f"{parts_prefix(workspace_id, meeting_id)}{start_ms:012d}.pcm"


def assembled_key(workspace_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    return f"workspaces/{workspace_id}/meetings/{meeting_id}/live/audio.wav"


def start_ms_from_key(key: str) -> int:
    return int(key.rsplit("/", 1)[-1].removesuffix(".pcm"))


class PartSink(Protocol):
    async def put_object_bytes(self, object_key: str, data: bytes, content_type: str = ...) -> None: ...


class LiveAudioWriter:
    """Buffers frames briefly and persists them as contiguous-in-time parts."""

    def __init__(self, sink: PartSink, workspace_id: uuid.UUID, meeting_id: uuid.UUID, resume_from_sequence: int = 0) -> None:
        self._sink = sink
        self._workspace_id = workspace_id
        self._meeting_id = meeting_id
        self._pending: list[Frame] = []
        self._seen: set[int] = set()
        self._durable: set[int] = set()
        self._gaps: list[tuple[int, int]] = []  # sequence ranges the client says it will never send
        self.highest_contiguous = resume_from_sequence - 1

    @property
    def pending_bytes(self) -> int:
        return sum(len(frame.pcm) for frame in self._pending)

    def add(self, frame: Frame) -> bool:
        """Queue a frame. Returns False for a duplicate (already queued or stored)."""
        if frame.sequence in self._seen or frame.sequence <= self.highest_contiguous:
            return False
        self._seen.add(frame.sequence)
        self._pending.append(frame)
        return True

    def skip(self, from_sequence: object, to_sequence: object) -> bool:
        """Record an ``audio_gap`` so acknowledgement can move past frames that will never arrive."""
        if not isinstance(from_sequence, int) or not isinstance(to_sequence, int):
            return False
        if not 0 <= from_sequence <= to_sequence <= MAX_SEQUENCE:
            return False
        if to_sequence <= self.highest_contiguous or len(self._gaps) >= MAX_TRACKED_GAPS:
            return False
        self._gaps.append((from_sequence, to_sequence))
        return True

    def _advance(self) -> None:
        while True:
            next_sequence = self.highest_contiguous + 1
            gap_end = max((end for start, end in self._gaps if start <= next_sequence <= end), default=None)
            if next_sequence in self._durable:
                self.highest_contiguous = next_sequence
                self._durable.discard(next_sequence)
            elif gap_end is not None:
                self.highest_contiguous = gap_end
            else:
                return

    async def flush(self) -> int:
        """Persist buffered frames; returns ``highest_contiguous_sequence`` of durable frames.

        On a storage error the frames stay buffered and the exception propagates so the caller can
        retry; nothing is acknowledged that is not stored.
        """
        if self._pending:
            frames = sorted(self._pending, key=lambda f: f.start_ms)
            for run in _contiguous_runs(frames):
                key = part_key(self._workspace_id, self._meeting_id, run[0].start_ms)
                await self._sink.put_object_bytes(key, b"".join(f.pcm for f in run), "application/octet-stream")
                self._durable.update(f.sequence for f in run)
                # Drop only what is stored, so a failure on a later run keeps the rest buffered.
                stored = {f.sequence for f in run}
                self._pending = [f for f in self._pending if f.sequence not in stored]
        self._advance()
        return self.highest_contiguous


def _contiguous_runs(frames: list[Frame]) -> list[list[Frame]]:
    runs: list[list[Frame]] = []
    for frame in frames:
        if runs and runs[-1][-1].start_ms + len(runs[-1][-1].pcm) // BYTES_PER_MS == frame.start_ms:
            runs[-1].append(frame)
        else:
            runs.append([frame])
    return runs


class WavAssembler:
    """Incrementally writes ``(start_ms, pcm)`` parts, in start order, to a 16 kHz mono WAV.

    Gaps are zero-filled and overlapping audio (replayed frames) is trimmed, so only one part is
    ever held in memory.
    """

    def __init__(self, destination: str) -> None:
        self._wav = wave.open(destination, "wb")  # noqa: SIM115 - closed in close()
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(SAMPLE_RATE_HZ)
        self.bytes_written = 0

    def add(self, start_ms: int, pcm: bytes) -> None:
        offset = start_ms * BYTES_PER_MS
        if offset > self.bytes_written:
            self._wav.writeframes(b"\x00" * (offset - self.bytes_written))
            self.bytes_written = offset
        elif offset < self.bytes_written:
            skip = self.bytes_written - offset
            if skip >= len(pcm):
                return
            pcm = pcm[skip:]
        self._wav.writeframes(pcm)
        self.bytes_written += len(pcm)

    def close(self) -> None:
        self._wav.close()


def assemble_wav(parts: Iterable[tuple[int, bytes]], destination: str) -> int:
    """Convenience wrapper over :class:`WavAssembler` for already-loaded parts."""
    assembler = WavAssembler(destination)
    try:
        for start_ms, pcm in parts:
            assembler.add(start_ms, pcm)
    finally:
        assembler.close()
    return assembler.bytes_written
