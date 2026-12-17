from __future__ import annotations

import struct
import uuid
import wave
from pathlib import Path

import pytest

from app.services.live_audio import (
    BYTES_PER_MS,
    HEADER,
    Frame,
    FrameError,
    LiveAudioWriter,
    assemble_wav,
    parse_frame,
    part_key,
    start_ms_from_key,
)
from app.services.storage import StorageError

WS, MT = uuid.uuid4(), uuid.uuid4()


def make_frame(sequence: int, start_ms: int, ms: int = 500) -> Frame:
    return Frame(sequence=sequence, start_ms=start_ms, duration_ms=ms, flags=0, pcm=b"\x01\x00" * (ms * BYTES_PER_MS // 2))


class FakeSink:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail = False

    async def put_object_bytes(self, object_key: str, data: bytes, content_type: str = "") -> None:
        if self.fail:
            raise StorageError("down")
        self.objects[object_key] = data


def raw(sequence: int, start_ms: int, pcm: bytes, magic: bytes = b"MM01") -> bytes:
    return HEADER.pack(magic, sequence, start_ms, len(pcm) // BYTES_PER_MS, 0) + pcm


def test_parse_frame_roundtrip() -> None:
    frame = parse_frame(raw(7, 3500, b"\x02\x00" * 8000))
    assert (frame.sequence, frame.start_ms, frame.duration_ms) == (7, 3500, 500)
    assert len(frame.pcm) == 16000


@pytest.mark.parametrize(
    "message",
    [b"MM01", raw(0, 0, b"\x00\x00", magic=b"XXXX"), raw(0, 0, b""), raw(0, 0, b"\x00" * 16002), raw(0, 0, b"\x00\x00\x00")],
)
def test_parse_frame_rejects_malformed(message: bytes) -> None:
    with pytest.raises(FrameError):
        parse_frame(message)


def test_part_key_roundtrip() -> None:
    assert start_ms_from_key(part_key(WS, MT, 123456)) == 123456


async def test_frames_are_acked_only_after_they_are_stored() -> None:
    sink = FakeSink()
    writer = LiveAudioWriter(sink, WS, MT)
    writer.add(make_frame(0, 0))
    writer.add(make_frame(1, 500))
    assert writer.highest_contiguous == -1 and not sink.objects

    assert await writer.flush() == 1
    assert len(sink.objects) == 1  # contiguous frames share one part
    assert next(iter(sink.objects.values())) == make_frame(0, 0).pcm + make_frame(1, 500).pcm


async def test_storage_failure_keeps_frames_buffered_and_unacked() -> None:
    sink = FakeSink()
    writer = LiveAudioWriter(sink, WS, MT)
    writer.add(make_frame(0, 0))
    sink.fail = True
    with pytest.raises(StorageError):
        await writer.flush()
    assert writer.highest_contiguous == -1 and writer.pending_bytes > 0

    sink.fail = False
    assert await writer.flush() == 0
    assert writer.pending_bytes == 0


async def test_out_of_order_and_duplicate_frames() -> None:
    sink = FakeSink()
    writer = LiveAudioWriter(sink, WS, MT)
    assert writer.add(make_frame(1, 500))
    assert not writer.add(make_frame(1, 500))  # duplicate while buffered
    assert await writer.flush() == -1  # sequence 0 still missing: nothing contiguous yet
    assert writer.add(make_frame(0, 0))
    assert await writer.flush() == 1
    assert not writer.add(make_frame(0, 0))  # duplicate of stored audio


async def test_gap_in_time_creates_separate_parts() -> None:
    sink = FakeSink()
    writer = LiveAudioWriter(sink, WS, MT)
    writer.add(make_frame(0, 0))
    writer.add(make_frame(1, 5000))  # 4.5 s dropped by the client
    await writer.flush()
    assert sorted(start_ms_from_key(k) for k in sink.objects) == [0, 5000]


async def test_resume_from_sequence_starts_ack_window_there() -> None:
    writer = LiveAudioWriter(FakeSink(), WS, MT, resume_from_sequence=120)
    assert writer.highest_contiguous == 119
    writer.add(make_frame(120, 60000))
    assert await writer.flush() == 120


def test_assemble_zero_fills_gaps_and_trims_overlap(tmp_path: Path) -> None:
    one_second = b"\x01\x00" * (1000 * BYTES_PER_MS // 2)
    out = tmp_path / "a.wav"
    written = assemble_wav([(0, one_second), (500, one_second), (3000, one_second)], str(out))

    # 0-1000 ms, overlap 500-1000 trimmed -> 1500 ms, gap to 3000 ms, then 1000 ms => 4000 ms total
    assert written == 4000 * BYTES_PER_MS
    with wave.open(str(out), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
        assert wav.getnframes() == 4000 * 16
        data = wav.readframes(wav.getnframes())
    gap = data[1500 * BYTES_PER_MS : 3000 * BYTES_PER_MS]
    assert set(gap) == {0}
    assert struct.unpack("<h", data[:2])[0] == 1


async def test_reported_gap_lets_the_ack_move_past_lost_frames() -> None:
    writer = LiveAudioWriter(FakeSink(), uuid.uuid4(), uuid.uuid4())
    writer.add(make_frame(0, 0))
    writer.add(make_frame(3, 1500))
    assert await writer.flush() == 0

    assert writer.skip(1, 2)
    assert await writer.flush() == 3


async def test_gap_reported_before_earlier_frames_are_stored() -> None:
    writer = LiveAudioWriter(FakeSink(), uuid.uuid4(), uuid.uuid4())
    assert writer.skip(1, 2)
    assert await writer.flush() == -1  # frame 0 is still outstanding
    writer.add(make_frame(0, 0))
    assert await writer.flush() == 2


@pytest.mark.parametrize("bounds", [(3, 1), (-1, 2), ("1", 2), (None, None), (0, 2**32)])
async def test_invalid_gap_is_ignored(bounds: tuple[object, object]) -> None:
    writer = LiveAudioWriter(FakeSink(), uuid.uuid4(), uuid.uuid4())
    assert not writer.skip(*bounds)
    assert await writer.flush() == -1
