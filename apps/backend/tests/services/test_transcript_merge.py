"""Joining overlapping pieces: each word once, in time order. One piece per 100 s, 5 s of overlap."""

from __future__ import annotations

from app.services.transcript_merge import Span, merge_pieces


def merge(*pieces: list[Span]) -> list[Span]:
    cuts = [100.0 * n for n in range(1, len(pieces))]
    merged = merge_pieces(list(pieces), cuts, overlap=5)
    assert all(a.start <= a.end for a in merged)
    assert all(a.end <= b.start for a, b in zip(merged, merged[1:], strict=False)), merged
    return merged


def text(spans: list[Span]) -> str:
    return " ".join(span.text for span in spans)


def test_words_heard_by_both_pieces_appear_once() -> None:
    # The earlier piece's segment has its middle before the cut and the later one's after it, so
    # choosing whole segments by their middle would keep this sentence twice.
    merged = merge(
        [Span(80, 92, "it was a forgery"), Span(92, 105, "my own seal imitated my photograph bought")],
        [Span(95, 106, "seal imitated my photograph bought"), Span(106, 110, "oh dear")],
    )
    assert text(merged) == "it was a forgery my own seal imitated my photograph bought oh dear"


def test_words_the_two_pieces_split_differently_are_not_lost() -> None:
    # Choosing by segment middles would lose "one two": the earlier segment's middle is past the cut
    # and the later piece's first segment's middle is before it.
    merged = merge(
        [Span(90, 96, "before the cut"), Span(96, 105, "one two three four five six")],
        [Span(95, 99, "cut one two"), Span(99, 108, "three four five six seven")],
    )
    assert text(merged) == "before the cut one two three four five six seven"


def test_case_and_punctuation_do_not_hide_a_match() -> None:
    merged = merge(
        [Span(94, 105, "his monogram, rather not at all")],
        [Span(95, 103, "monogram rather."), Span(103, 109, "Not at all. The G")],
    )
    assert [w.lower().strip(".,") for w in text(merged).split()] == "his monogram rather not at all the g".split()


def test_a_phrase_repeated_far_from_the_cut_is_left_alone() -> None:
    phrase = "we will ship on friday"
    merged = merge(
        [Span(10, 14, phrase), Span(96, 104, "and that is settled")],
        [Span(96, 104, "and that is settled"), Span(150, 154, phrase)],
    )
    assert text(merged) == f"{phrase} and that is settled {phrase}"


def test_without_a_shared_run_the_cut_decides() -> None:
    merged = merge([Span(96, 99, "alpha beta gamma")], [Span(101, 104, "delta epsilon zeta")])
    assert text(merged) == "alpha beta gamma delta epsilon zeta"


def test_overlapping_and_unordered_provider_times_come_out_in_order() -> None:
    merge([Span(0, 6, "a b c"), Span(4, 9, "d e f")], [Span(95, 99, "g h"), Span(98, 120, "i j")])


def test_silent_pieces_and_a_single_piece() -> None:
    assert text(merge([Span(1, 2, "hello there")])) == "hello there"
    assert text(merge([Span(1, 2, "hello")], [], [Span(205, 206, "again")])) == "hello again"
    assert merge([], []) == []


def test_a_segment_left_without_length_joins_its_neighbour() -> None:
    # The second segment lies inside the first, so clamping it to the first's end leaves no time.
    merged = merge_pieces([[Span(0.0, 5.0, "all in favour"), Span(4.0, 5.0, "saying aye."), Span(6.0, 7.0, "carried")]], [], 5.0)

    assert [(s.start, s.end, s.text) for s in merged] == [(0.0, 5.0, "all in favour saying aye."), (6.0, 7.0, "carried")]


def test_an_instant_first_segment_is_not_lost() -> None:
    merged = merge_pieces([[Span(1.0, 1.0, "um"), Span(2.0, 3.0, "hello")]], [], 5.0)
    only = merge_pieces([[Span(1.0, 1.0, "um")]], [], 5.0)

    assert [(s.start, s.end, s.text) for s in merged] == [(2.0, 3.0, "um hello")]
    assert only[0].text == "um" and only[0].end > only[0].start
