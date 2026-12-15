import uuid

import pytest


@pytest.mark.asyncio
async def test_mock_stt_returns_empty():
    from app.services.transcription import MockSTTService

    stt = MockSTTService()
    result = await stt.transcribe_chunk(uuid.uuid4(), b"\x00\x00", 0.0)
    assert result == []


@pytest.mark.asyncio
async def test_mock_stt_batch_returns_empty():
    from app.services.transcription import MockSTTService

    stt = MockSTTService()
    result = await stt.transcribe_batch(uuid.uuid4(), "/tmp/fake.wav")
    assert result == []


@pytest.mark.asyncio
async def test_mock_diarization_returns_empty():
    from app.services.transcription import MockDiarizationService

    diar = MockDiarizationService()
    result = await diar.diarize_chunk(uuid.uuid4(), b"\x00\x00")
    assert result == {}


@pytest.mark.asyncio
async def test_mock_diarization_batch_returns_empty():
    from app.services.transcription import MockDiarizationService

    diar = MockDiarizationService()
    result = await diar.diarize_batch(uuid.uuid4(), "/tmp/fake.wav")
    assert result == {}


@pytest.mark.asyncio
async def test_config_use_mock_ai_default():
    from app.core.config import Settings

    s = Settings(jwt_secret="test-secret-32-bytes-long!!!!!!!!!")
    assert s.use_mock_ai is True


def test_ai_deps_returns_mock_when_use_mock_ai():
    from app.core.config import Settings
    from app.services.ai_deps import get_diarization_service, get_stt_service
    from app.services.transcription import MockDiarizationService, MockSTTService

    settings = Settings(jwt_secret="test-secret-32-bytes-long!!!!!!!!")
    stt = get_stt_service(settings)
    diar = get_diarization_service(settings)
    assert isinstance(stt, MockSTTService)
    assert isinstance(diar, MockDiarizationService)


def test_factory_uses_mocks_when_mock_ai_enabled():
    from app.core.config import Settings
    from app.services.transcription import MockDiarizationService, MockSTTService, build_stt_and_diarization

    stt, diar = build_stt_and_diarization(Settings(use_mock_ai=True))
    assert isinstance(stt, MockSTTService)
    assert isinstance(diar, MockDiarizationService)


def test_factory_skips_pyannote_when_diarization_disabled():
    from app.core.config import Settings
    from app.services.transcription import DisabledDiarizationService, FasterWhisperSTTService, build_stt_and_diarization

    stt, diar = build_stt_and_diarization(Settings(use_mock_ai=False, diarization_enabled=False, stt_model_size="tiny"))
    assert isinstance(stt, FasterWhisperSTTService)
    assert stt.model_size == "tiny"
    assert isinstance(diar, DisabledDiarizationService)


@pytest.mark.asyncio
async def test_disabled_diarization_returns_no_segments():
    from app.services.transcription import DisabledDiarizationService

    assert await DisabledDiarizationService().diarize_batch(uuid.uuid4(), "/tmp/x.wav") == {"segments": [], "speaker_count": 0}


def test_factory_enables_pyannote_by_default():
    from app.core.config import Settings
    from app.services.transcription import PyannoteDiarizationService, build_stt_and_diarization

    _, diar = build_stt_and_diarization(Settings(use_mock_ai=False, diarization_huggingface_token="hf_test"))
    assert isinstance(diar, PyannoteDiarizationService)


def test_factory_degrades_gracefully_without_a_huggingface_token():
    from app.core.config import Settings
    from app.services.transcription import DisabledDiarizationService, build_stt_and_diarization

    _, diar = build_stt_and_diarization(Settings(use_mock_ai=False, diarization_enabled=True, diarization_huggingface_token=None))
    assert isinstance(diar, DisabledDiarizationService)


def test_defaults_use_real_local_ai(monkeypatch):
    from app.core.config import Settings

    # conftest forces mock providers for the suite; the shipped defaults must be the real ones.
    for name in ("USE_MOCK_AI", "LLM_PROVIDER", "EMBEDDING_PROVIDER"):
        monkeypatch.delenv(f"MEETINGMIND_{name}", raising=False)

    s = Settings(_env_file=None)
    assert (s.use_mock_ai, s.llm_provider, s.embedding_provider) == (False, "ollama", "ollama")
    assert s.stt_device == "cpu" and s.stt_model_size in {"tiny", "base"}
