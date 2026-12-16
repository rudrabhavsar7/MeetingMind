from __future__ import annotations

from app.models.enums import MeetingStatus, SummaryKind


def test_status_values_match_the_data_dictionary() -> None:
    """04-backend/data-dictionary.md; Postgres rejects any value the migrations did not create."""
    assert {s.value for s in MeetingStatus} == {
        "scheduled",
        "recording",
        "paused",
        "transcribing",
        "analyzing",
        "completed",
        "failed",
    }
    assert {k.value for k in SummaryKind} == {"rolling", "final", "user_edited"}
