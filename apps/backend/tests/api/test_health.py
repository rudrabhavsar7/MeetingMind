from fastapi.testclient import TestClient


def test_root_health(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "X-Request-ID" in response.headers


def test_v1_health(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "MeetingMind API"}


def test_docs_are_available(client: TestClient) -> None:
    response = client.get("/docs")

    assert response.status_code == 200


def test_configured_frontend_origin_is_allowed(client: TestClient) -> None:
    response = client.options(
        "/api/v1/auth/bootstrap-status",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert response.headers["Access-Control-Allow-Credentials"] == "true"


def test_unconfigured_origin_is_not_allowed(client: TestClient) -> None:
    response = client.get(
        "/health",
        headers={"Origin": "https://untrusted.example"},
    )

    assert "Access-Control-Allow-Origin" not in response.headers


def test_ready_reports_ok_when_dependencies_are_up(client: TestClient) -> None:
    from unittest.mock import patch

    with patch("app.api.v1.health.check_readiness", return_value={"database": "ok", "redis": "ok", "storage": "ok"}):
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "MeetingMind API", "checks": {"database": "ok", "redis": "ok", "storage": "ok"}}


def test_ready_returns_503_and_names_the_failing_dependency(client: TestClient) -> None:
    from unittest.mock import patch

    with patch("app.api.v1.health.check_readiness", return_value={"database": "ok", "redis": "error", "storage": "ok"}):
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["redis"] == "error"


async def test_probe_errors_do_not_leak_details() -> None:
    from app.services.readiness import _run

    async def boom() -> bool:
        raise ConnectionError("password=hunter2@db.internal:5432")

    assert await _run("database", boom) == ("database", "error")


async def test_probe_timeout_counts_as_error(monkeypatch) -> None:
    import asyncio

    from app.services import readiness

    monkeypatch.setattr(readiness, "PROBE_TIMEOUT_SECONDS", 0.01)

    async def slow() -> bool:
        await asyncio.sleep(1)
        return True

    assert await readiness._run("redis", slow) == ("redis", "error")
