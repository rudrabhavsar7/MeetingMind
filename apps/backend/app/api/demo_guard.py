"""The public demo's viewer account is shared by strangers: it may read and ask, never change anything.

Enforced where the user is authenticated, so it covers every route, including ones added later.
"""

from __future__ import annotations

from fastapi import HTTPException, Request, status

from app.core.config import Settings
from app.models.user import User

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def forbid_demo_viewer_writes(request: Request, user: User, settings: Settings) -> None:
    viewer = settings.demo_viewer_email.strip().lower()
    if not viewer or user.email.lower() != viewer:
        return
    if request.method in READ_METHODS or request.url.path.endswith("/rag/chat"):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This demo account is read-only.")
