"""At most N failed sign-ins per account and per address in a window (security-requirements.md).

Counted in Redis, so every API process shares it. An attempt is counted *before* the password is checked,
so parallel guesses cannot slip past, and a successful sign-in gives it back. nginx limits the request
rate as well; this is the limit on guesses.
"""

from __future__ import annotations

import hashlib
import logging

from fastapi import HTTPException, Request, status
from redis import asyncio as redis

from app.core.config import Settings

logger = logging.getLogger(__name__)

MESSAGE = "Too many sign-in attempts. Please try again in {minutes} minutes."


def client_address(request: Request) -> str:
    """The caller's address as nginx saw it. It overwrites X-Real-IP; X-Forwarded-For the caller can forge."""
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def _keys(settings: Settings, email: str, address: str) -> tuple[str, str | None]:
    account = email.strip().lower()
    # The public demo's viewer password is shared by invitation and generated: one visitor's typos must not
    # lock everyone out. The per-address limit still applies to it.
    if account == settings.demo_viewer_email.strip().lower():
        return f"mm:login:ip:{address}", None
    return f"mm:login:ip:{address}", f"mm:login:account:{hashlib.sha256(account.encode()).hexdigest()}"


async def count_login_attempt(settings: Settings, request: Request, email: str) -> None:
    """Refuse with 429 once the account or the address has used up its attempts."""
    if not settings.login_attempt_limit:
        return
    wait = 0
    try:
        async with redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2) as client:
            for key in _keys(settings, email, client_address(request)):
                if key is None:
                    continue
                await client.set(key, 0, ex=settings.login_attempt_window_seconds, nx=True)
                if await client.incr(key) > settings.login_attempt_limit:
                    wait = max(wait, await client.ttl(key), 1)
    except Exception:
        # Without Redis nobody could be counted. Signing in still works; nginx's rate limit remains.
        logger.warning("Could not count a sign-in attempt", exc_info=True)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=MESSAGE.format(minutes=-(-wait // 60)),
            headers={"Retry-After": str(wait)},
        )


async def forgive_login_attempt(settings: Settings, request: Request, email: str) -> None:
    """After a successful sign-in: forget the account's failures and give the address its attempt back."""
    if not settings.login_attempt_limit:
        return
    address_key, account_key = _keys(settings, email, client_address(request))
    try:
        async with redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2) as client:
            await client.set(address_key, 1, ex=settings.login_attempt_window_seconds, nx=True)
            await client.decr(address_key)
            if account_key:
                await client.delete(account_key)
    except Exception:
        logger.warning("Could not reset the sign-in count", exc_info=True)
