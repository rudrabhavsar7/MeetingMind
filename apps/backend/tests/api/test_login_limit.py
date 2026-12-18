"""Five failed sign-ins per account and per address, then 429 (01-product/security-requirements.md)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import login_limit
from app.core.config import get_settings
from app.core.security import hash_password
from app.main import create_app
from app.models import User
from tests.database import Database

PASSWORD = "a-long-enough-password"


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, int] = {}

    async def __aenter__(self) -> FakeRedis:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def set(self, key: str, value: int, ex: int, nx: bool) -> None:
        self.values.setdefault(key, value)

    async def incr(self, key: str) -> int:
        self.values[key] += 1
        return self.values[key]

    async def decr(self, key: str) -> None:
        self.values[key] -= 1

    async def ttl(self, key: str) -> int:
        return 600

    async def delete(self, key: str) -> None:
        self.values.pop(key, None)


@pytest.fixture
def counts(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(login_limit.redis, "from_url", lambda *_, **__: fake)
    return fake


@pytest.fixture
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def account(db: Database, email: str | None = None) -> str:
    address = email or f"{uuid.uuid4().hex}@example.com"

    async def _add(session: Any) -> None:
        session.add(User(email=address, full_name="t", password_hash=hash_password(PASSWORD)))

    db.run(_add)
    return address


def sign_in(client: TestClient, email: str, password: str, address: str = "198.51.100.1", **headers: str) -> Any:
    body = {"email": email, "password": password}
    return client.post("/api/v1/auth/login", json=body, headers={"X-Real-IP": address} | headers)


def test_the_sixth_attempt_is_refused_even_with_the_right_password(db: Database, client: TestClient, counts: FakeRedis) -> None:
    email = account(db)
    assert [sign_in(client, email, "wrong-password-x").status_code for _ in range(5)] == [401] * 5

    refused = sign_in(client, email, PASSWORD)
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "600"
    assert refused.json()["detail"] == "Too many sign-in attempts. Please try again in 10 minutes."


def test_an_account_stays_limited_from_another_address(db: Database, client: TestClient, counts: FakeRedis) -> None:
    email = account(db)
    for attempt in range(5):
        sign_in(client, email, "wrong-password-x", address=f"198.51.100.{attempt}")

    assert sign_in(client, email.upper(), PASSWORD, address="203.0.113.9").status_code == 429


def test_an_address_stays_limited_for_other_accounts_and_cannot_forge_its_way_out(
    db: Database, client: TestClient, counts: FakeRedis
) -> None:
    other = account(db)
    for attempt in range(5):
        sign_in(client, f"nobody{attempt}@example.com", "wrong-password-x", **{"X-Forwarded-For": f"192.0.2.{attempt}"})

    assert sign_in(client, other, PASSWORD, **{"X-Forwarded-For": "192.0.2.99"}).status_code == 429
    assert sign_in(client, other, PASSWORD, address="203.0.113.9").status_code == 200


def test_successful_sign_ins_are_not_counted(db: Database, client: TestClient, counts: FakeRedis) -> None:
    email = account(db)
    for _ in range(4):
        sign_in(client, email, "wrong-password-x")

    assert [sign_in(client, email, PASSWORD).status_code for _ in range(8)] == [200] * 8


def test_the_shared_demo_viewer_is_limited_by_address_only(
    db: Database, client: TestClient, counts: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = account(db, "viewer@example.com")
    monkeypatch.setattr(get_settings(), "demo_viewer_email", email)
    for _ in range(5):
        sign_in(client, email, "wrong-password-x")

    assert sign_in(client, email, PASSWORD).status_code == 429
    assert sign_in(client, email, PASSWORD, address="203.0.113.9").status_code == 200


def test_signing_in_works_when_the_count_cannot_be_kept(db: Database, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_: Any, **__: Any) -> None:
        raise ConnectionError("no redis")

    monkeypatch.setattr(login_limit.redis, "from_url", unreachable)

    assert sign_in(client, account(db), PASSWORD).status_code == 200
