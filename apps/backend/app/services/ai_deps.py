from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.services.ai import LLMService, MockLLMService, OllamaLLMService, OpenAILLMService
from app.services.transcription import DiarizationService, STTService, build_stt_and_diarization


def secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() or None if value else None


def get_stt_service(settings: Annotated[Settings, Depends(get_settings)]) -> STTService:
    return build_stt_and_diarization(settings)[0]


def get_diarization_service(settings: Annotated[Settings, Depends(get_settings)]) -> DiarizationService:
    return build_stt_and_diarization(settings)[1]


def get_llm_service(settings: Annotated[Settings, Depends(get_settings)]) -> LLMService:
    if settings.use_mock_ai or settings.llm_provider == "mock":
        return MockLLMService()
    if settings.llm_provider == "ollama":
        return OllamaLLMService(
            model=settings.llm_model,
            base_url=settings.llm_base_url or "http://localhost:11434",
            max_input_chars=settings.llm_max_input_chars or 8000,
        )
    assert settings.llm_base_url  # enforced by Settings
    return OpenAILLMService(
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        api_key=secret(settings.llm_api_key),
        reasoning_effort=settings.llm_reasoning_effort or None,
        max_input_chars=settings.llm_max_input_chars or 16000,
    )
