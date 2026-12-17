"""HTTP to model providers: which failures are worth retrying, and what to say about the others."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

# A rate-limited call waits this long at most before the error goes to the task's own backoff.
MAX_RETRY_AFTER_SECONDS = 60.0


class ProviderError(Exception):
    """A provider call failed. Messages carry the status only: never a key or an account id."""


class ProviderUnavailable(ProviderError):
    """429, 408 or 5xx: the same request may succeed later."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ProviderRejected(ProviderError):
    """The request is wrong (bad key, unknown model, too large): sending it again cannot help."""


def bearer(api_key: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return None


async def post(client: httpx.AsyncClient, url: str, *, waits: int = 0, **kwargs: Any) -> httpx.Response:
    """POST, waiting out up to ``waits`` rate limits that say how long to wait.

    Waiting here keeps the calls a task has already made: a task retry would repeat them and spend
    the same quota again.
    """
    while True:
        response = await client.post(url, **kwargs)
        status = response.status_code
        if status < 400:
            return response
        retry_after = _retry_after(response)
        if status == 429 and waits > 0 and retry_after is not None and retry_after <= MAX_RETRY_AFTER_SECONDS:
            waits -= 1
            await asyncio.sleep(retry_after)
            continue
        message = f"The model provider at {httpx.URL(url).host} answered HTTP {status}"
        if status in (408, 409, 429) or status >= 500:
            raise ProviderUnavailable(message, retry_after)
        raise ProviderRejected(message)
