import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

# Tests never touch real AI providers.
os.environ.setdefault("MEETINGMIND_USE_MOCK_AI", "true")
os.environ.setdefault("MEETINGMIND_LLM_PROVIDER", "mock")
os.environ.setdefault("MEETINGMIND_EMBEDDING_PROVIDER", "mock")

from app.main import create_app  # noqa: E402
from tests.database import db  # noqa: E402, F401


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(create_app()) as test_client:
        yield test_client
