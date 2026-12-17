"""The sample meeting is opt-in: on for the dev profile, off for production."""

from app.core.config import Settings


def test_settings_do_not_seed_sample_data_unless_asked(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("MEETINGMIND_SEED_SAMPLE_MEETING", raising=False)

    assert Settings(_env_file=None).seed_sample_meeting is False
