from __future__ import annotations

import asyncio
import io
import logging
import os
import subprocess
import tempfile
import uuid
import wave
from importlib.util import find_spec
from typing import Any, cast

from app.core.config import Settings
from app.models.meeting import TranscriptSegment
from app.services.providers import ProviderRejected, bearer, post

logger = logging.getLogger(__name__)


class STTModelConfig:
    def __init__(self, model_size: str = "base", device: str = "cpu"):
        self.model_size = model_size
        self.device = device


class STTService:
    async def transcribe_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes, start_time: float) -> list[TranscriptSegment]:
        raise NotImplementedError

    async def transcribe_batch(self, meeting_id: uuid.UUID, file_path: str) -> list[TranscriptSegment]:
        raise NotImplementedError


class DiarizationService:
    async def diarize_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes) -> dict[str, Any]:
        raise NotImplementedError

    async def diarize_batch(self, meeting_id: uuid.UUID, file_path: str) -> dict[str, Any]:
        raise NotImplementedError


class FasterWhisperSTTService(STTService):
    def __init__(self, model_size: str = "base", device: str = "cpu", language: str | None = None):
        self.model_size = model_size
        self.device = device
        self.language = language
        self._model = None

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_size, device=self.device, compute_type="int8" if self.device == "cpu" else "float16")
        return self._model

    async def transcribe_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes, start_time: float) -> list[TranscriptSegment]:
        import numpy as np

        model = self._get_model()
        audio_np = np.frombuffer(audio_pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segments, info = model.transcribe(audio_np, language=self.language, beam_size=5, vad_filter=True)
        results: list[TranscriptSegment] = []
        for seg in segments:
            results.append(
                TranscriptSegment(
                    workspace_id=uuid.uuid4(),
                    meeting_id=meeting_id,
                    client_instance_id=uuid.uuid4(),
                    speaker_label="SPEAKER_00",
                    start_time=start_time + seg.start,
                    end_time=start_time + seg.end,
                    sequence_number=0,
                    text=seg.text.strip(),
                    is_final=True,
                    stt_confidence=seg.no_speech_prob if hasattr(seg, "no_speech_prob") else None,
                    language=info.language,
                )
            )
        return results

    async def transcribe_batch(self, meeting_id: uuid.UUID, file_path: str) -> list[TranscriptSegment]:
        model = self._get_model()
        segments, info = model.transcribe(file_path, language=self.language, beam_size=5, vad_filter=True)
        results: list[TranscriptSegment] = []
        for idx, seg in enumerate(segments):
            results.append(
                TranscriptSegment(
                    workspace_id=uuid.uuid4(),
                    meeting_id=meeting_id,
                    client_instance_id=uuid.uuid4(),
                    speaker_label="SPEAKER_00",
                    start_time=seg.start,
                    end_time=seg.end,
                    sequence_number=idx,
                    text=seg.text.strip(),
                    is_final=True,
                    stt_confidence=seg.no_speech_prob if hasattr(seg, "no_speech_prob") else None,
                    language=info.language,
                )
            )
        return results


class HostedSTTService(STTService):
    """An OpenAI-compatible ``/audio/transcriptions`` API, such as Groq's.

    Audio is converted to 16 kHz mono WAV and sent in pieces, so a long recording stays under the
    provider's upload limit (25 MB on Groq's free tier; 10 minutes of this WAV is about 19 MB). Each
    piece overlaps its neighbours, so no word is cut at a boundary, and a segment is kept by the piece
    its midpoint belongs to.
    """

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None = None,
        language: str | None = None,
        chunk_seconds: float = 600,
        overlap_seconds: float = 5,
    ):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.language = language
        self.chunk_seconds = chunk_seconds
        self.overlap_seconds = overlap_seconds

    async def transcribe_batch(self, meeting_id: uuid.UUID, file_path: str) -> list[TranscriptSegment]:
        with tempfile.TemporaryDirectory(prefix="mm-stt-") as directory:
            wav_path = os.path.join(directory, "audio.wav")
            await asyncio.to_thread(_to_wav, file_path, wav_path)
            return await self._transcribe_wav(meeting_id, wav_path)

    async def _transcribe_wav(self, meeting_id: uuid.UUID, wav_path: str) -> list[TranscriptSegment]:
        import httpx

        results: list[TranscriptSegment] = []
        async with httpx.AsyncClient(timeout=300) as client:
            with wave.open(wav_path, "rb") as audio:
                rate = audio.getframerate()
                duration = audio.getnframes() / rate
                start = 0.0
                while start < duration:
                    end = start + self.chunk_seconds
                    offset = max(0.0, start - self.overlap_seconds)
                    audio.setpos(int(offset * rate))
                    frames = audio.readframes(int((end + self.overlap_seconds - offset) * rate))
                    data = await self._request(client, _wav_bytes(audio.getparams(), frames))
                    for seg in data.get("segments") or []:
                        begins, ends = offset + float(seg["start"]), min(offset + float(seg["end"]), duration)
                        middle = (begins + ends) / 2
                        # The last piece keeps everything after its start.
                        if middle < start or (middle >= end and end < duration):
                            continue
                        text = str(seg.get("text", "")).strip()
                        # Whisper's own silence rule; without it, silence comes back as invented phrases.
                        silent = seg.get("no_speech_prob", 0) > 0.6 and seg.get("avg_logprob", 0) < -1
                        if not text or silent:
                            continue
                        results.append(
                            TranscriptSegment(
                                workspace_id=uuid.uuid4(),
                                meeting_id=meeting_id,
                                client_instance_id=uuid.uuid4(),
                                speaker_label="SPEAKER_00",
                                start_time=begins,
                                end_time=ends,
                                sequence_number=len(results),
                                text=text,
                                is_final=True,
                                language=self.language,
                            )
                        )
                    start = end
        return results

    async def _request(self, client: Any, wav: bytes) -> dict[str, Any]:
        form = {"model": self.model, "response_format": "verbose_json", "temperature": "0"}
        if self.language:
            form["language"] = self.language
        response = await post(
            client,
            f"{self.base_url}/audio/transcriptions",
            waits=3,
            headers=bearer(self.api_key),
            data=form,
            files={"file": ("audio.wav", wav, "audio/wav")},
        )
        return cast(dict[str, Any], response.json())


def _to_wav(source: str, destination: str) -> None:
    command = ["ffmpeg", "-v", "error", "-i", source, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", destination]
    try:
        subprocess.run(command, check=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        raise ProviderRejected("The audio could not be decoded") from exc


def _wav_bytes(params: Any, frames: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as piece:
        piece.setparams(params)
        piece.writeframes(frames)
    return buffer.getvalue()


class PyannoteDiarizationService(DiarizationService):
    def __init__(self, model_name: str = "pyannote/speaker-diarization-3.1", hf_token: str | None = None):
        self.model_name = model_name
        self.hf_token = hf_token
        self._pipeline = None

    def _get_pipeline(self):
        if self._pipeline is None:
            from pyannote.audio import Pipeline

            self._pipeline = Pipeline.from_pretrained(self.model_name, use_auth_token=self.hf_token)
        return self._pipeline

    async def diarize_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes) -> dict[str, Any]:
        return {"segments": [], "speaker_count": 0}

    async def diarize_batch(self, meeting_id: uuid.UUID, file_path: str) -> dict[str, Any]:
        pipeline = self._get_pipeline()
        try:
            diarization = pipeline(file_path)
            segments: list[dict[str, Any]] = []
            for turn, _, speaker in diarization.itertracks(yield_label=True):
                segments.append(
                    {
                        "start": turn.start,
                        "end": turn.end,
                        "speaker": speaker,
                    }
                )
            speakers = {s["speaker"] for s in segments}
            return {"segments": segments, "speaker_count": len(speakers)}
        except Exception as e:
            logger.warning("Diarization failed, returning empty: %s", e)
            return {"segments": [], "speaker_count": 0}


class DisabledDiarizationService(DiarizationService):
    """Used when MEETINGMIND_DIARIZATION_ENABLED=false: no speaker separation, no model download."""

    async def diarize_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes) -> dict[str, Any]:
        return {"segments": [], "speaker_count": 0}

    async def diarize_batch(self, meeting_id: uuid.UUID, file_path: str) -> dict[str, Any]:
        return {"segments": [], "speaker_count": 0}


class MockSTTService(STTService):
    async def transcribe_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes, start_time: float) -> list[TranscriptSegment]:
        return []

    async def transcribe_batch(self, meeting_id: uuid.UUID, file_path: str) -> list[TranscriptSegment]:
        return []


class MockDiarizationService(DiarizationService):
    async def diarize_chunk(self, meeting_id: uuid.UUID, audio_pcm: bytes) -> dict[str, Any]:
        return {}

    async def diarize_batch(self, meeting_id: uuid.UUID, file_path: str) -> dict[str, Any]:
        return {}


def build_stt_and_diarization(settings: Settings) -> tuple[STTService, DiarizationService]:
    """Choose speech-to-text and diarization implementations from settings."""
    if settings.use_mock_ai:
        return MockSTTService(), MockDiarizationService()

    stt: STTService
    if settings.stt_provider == "mock":
        stt = MockSTTService()
    elif settings.stt_provider == "openai":
        assert settings.stt_base_url  # enforced by Settings
        stt = HostedSTTService(
            model=settings.stt_model,
            base_url=settings.stt_base_url,
            api_key=settings.stt_api_key.get_secret_value() if settings.stt_api_key else None,
            language=settings.stt_language,
        )
    else:
        stt = FasterWhisperSTTService(
            model_size=settings.stt_model_size,
            device=settings.stt_device,
            language=settings.stt_language,
        )
    if not settings.diarization_enabled:
        return stt, DisabledDiarizationService()
    token = settings.diarization_huggingface_token.get_secret_value() if settings.diarization_huggingface_token else None
    if find_spec("pyannote") is None:
        logger.warning("This image has no diarization (pyannote); running without speaker separation")
        return stt, DisabledDiarizationService()
    if token is None:
        # The pyannote model is gated on Hugging Face; without a token loading it would fail the whole job.
        logger.warning(
            "Diarization is enabled but MEETINGMIND_DIARIZATION_HUGGINGFACE_TOKEN is not set; running without speaker separation"
        )
        return stt, DisabledDiarizationService()
    return stt, PyannoteDiarizationService(model_name=settings.diarization_model, hf_token=token)
