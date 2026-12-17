from __future__ import annotations

import pytest

from app.cli import seed
from app.core.config import Settings


async def test_no_password_means_no_account_is_created() -> None:
    settings = Settings(seed_admin_email="owner@example.com", seed_admin_password=None)
    assert await seed._bootstrap_owner(settings) is None


async def test_no_email_means_no_account_is_created() -> None:
    settings = Settings(seed_admin_email=None, seed_admin_password="a-long-enough-password")
    assert await seed._bootstrap_owner(settings) is None


async def test_short_password_is_rejected_before_touching_the_database() -> None:
    settings = Settings(seed_admin_email="owner@example.com", seed_admin_password="short")
    with pytest.raises(SystemExit, match="at least 12"):
        await seed._bootstrap_owner(settings)


def test_sample_transcript_has_multiple_speakers_and_is_nonempty() -> None:
    speakers = {speaker for speaker, _ in seed.SAMPLE_TRANSCRIPT}
    assert len(speakers) >= 3
    assert all(text.strip() for _, text in seed.SAMPLE_TRANSCRIPT)


def test_seed_password_is_not_exposed_in_settings_repr() -> None:
    settings = Settings(seed_admin_password="super-secret-password")
    assert "super-secret-password" not in repr(settings)
