from __future__ import annotations

from typing import Annotated

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.services.embedding import MockEmbeddingService, OllamaEmbeddingService, OpenAIEmbeddingService


def get_embedding_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> MockEmbeddingService | OllamaEmbeddingService | OpenAIEmbeddingService:
    if settings.use_mock_ai or settings.embedding_provider == "mock":
        return MockEmbeddingService(dimensions=settings.embedding_dimensions)
    if settings.embedding_provider == "ollama":
        return OllamaEmbeddingService(
            model=settings.embedding_model,
            base_url=settings.embedding_base_url or "http://localhost:11434",
            dimensions=settings.embedding_dimensions,
        )
    assert settings.embedding_base_url  # enforced by Settings
    api_key = settings.embedding_api_key.get_secret_value() if settings.embedding_api_key else None
    return OpenAIEmbeddingService(
        model=settings.embedding_model,
        base_url=settings.embedding_base_url,
        api_key=api_key,
        dimensions=settings.embedding_dimensions,
    )
