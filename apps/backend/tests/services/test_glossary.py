"""The experimental per-workspace glossary: off by default, and passed to speech-to-text when set."""

from __future__ import annotations

import uuid
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.models import Workspace
from app.schemas.workspace import WorkspaceUpdate
from app.services import transcription
from app.services.glossary import glossary_prompt
from app.services.storage import StorageService
from app.services.transcription import HostedSTTService
from app.tasks.transcription import process_audio
from tests.database import Database
from tests.services.test_providers import GROQ, serve


def test_there_is_no_prompt_unless_terms_are_saved() -> None:
    assert glossary_prompt(None) is None
    assert glossary_prompt({}) is None
    assert glossary_prompt({"stt_glossary": []}) is None
    assert glossary_prompt({"stt_glossary": "not a list"}) is None
    assert glossary_prompt({"stt_glossary": [" Rudra ", "Rudra", "", "pgvector", "README"]}) == (
        "In today's meeting we talk about Rudra, pgvector and README."
    )


@pytest.mark.parametrize("bad", ["Rudra", [1], ["x" * 41], [f"term{n}" for n in range(31)]])
def test_an_unusable_glossary_is_refused_when_saved(bad: object) -> None:
    with pytest.raises(ValueError, match="stt_glossary"):
        WorkspaceUpdate(settings={"stt_glossary": bad})


@pytest.mark.parametrize("prompt", [None, "In today's meeting we talk about Rudra."])
async def test_hosted_speech_to_text_gets_the_prompt_only_when_there_is_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, prompt: str | None
) -> None:
    requests = serve(monkeypatch, lambda _: httpx.Response(200, json={"segments": []}))
    path = tmp_path / "audio.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(b"\x00\x00" * 16000)
    stt = HostedSTTService("whisper", GROQ)
    stt.prompt = prompt

    await stt.transcribe_batch(uuid.uuid4(), str(path))

    assert (b'name="prompt"' in requests[0].content) == bool(prompt)
    assert prompt is None or prompt.encode() in requests[0].content


def test_the_worker_uses_the_meeting_workspace_glossary(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    meeting = db.add_meeting()

    async def _save(session: Any) -> None:
        (await session.get(Workspace, meeting.workspace_id)).settings = {"stt_glossary": ["MeetingMind"]}

    db.run(_save)
    prompts: list[str | None] = []

    class Heard(transcription.MockSTTService):
        async def transcribe_batch(self, meeting_id: uuid.UUID, file_path: str) -> list[Any]:
            prompts.append(self.prompt)
            raise ConnectionError("enough seen")

    async def download(self: StorageService, key: str, path: str) -> None:
        return None

    class Stop(Exception):
        pass

    monkeypatch.setattr(transcription, "build_stt_and_diarization", lambda _: (Heard(), transcription.MockDiarizationService()))
    monkeypatch.setattr(StorageService, "download_to_path", download)
    monkeypatch.setattr(process_audio, "retry", lambda **_: Stop())
    with pytest.raises(Stop):
        process_audio.run(str(meeting.id), str(meeting.workspace_id), "some/audio.wav")

    assert prompts == ["In today's meeting we talk about MeetingMind."]
