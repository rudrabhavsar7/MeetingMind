import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

# Tests never touch real AI providers.
os.environ.setdefault("MEETINGMIND_USE_MOCK_AI", "true")
os.environ.setdefault("MEETINGMIND_LLM_PROVIDER", "mock")
os.environ.setdefault("MEETINGMIND_EMBEDDING_PROVIDER", "mock")
# Nor a real Redis: with one on localhost, repeated wrong passwords across tests would hit the sign-in limit.
os.environ.setdefault("MEETINGMIND_REDIS_URL", "redis://127.0.0.1:1/0")

from app.main import create_app  # noqa: E402
from tests.database import db  # noqa: E402, F401


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(create_app()) as test_client:
        yield test_client
