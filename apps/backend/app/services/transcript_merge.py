"""Join the transcripts of overlapping pieces of one recording.

Neighbouring pieces both hear the audio around a cut, but split it into segments differently, so
choosing whole segments either repeats words or loses them. The pieces are joined word by word
instead: at each cut, the longest run of words both heard marks the same moment in both, and the
transcript switches from one piece to the next in the middle of that run, away from either piece's
ragged edge.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import groupby


@dataclass(frozen=True)
class Span:
    """A segment as the provider returned it, with times measured from the start of the recording."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class _Word:
    text: str
    start: float
    end: float
    segment: tuple[int, int]  # (piece, segment in the piece)

    @property
    def key(self) -> str:
        return "".join(c for c in self.text.lower() if c.isalnum())

    @property
    def middle(self) -> float:
        return (self.start + self.end) / 2


def _words(piece: int, spans: list[Span]) -> list[_Word]:
    """Each segment's words, with its time shared out by their length (the API times segments only)."""
    words: list[_Word] = []
    for index, span in enumerate(spans):
        tokens = span.text.split()
        total = sum(len(token) + 1 for token in tokens)
        at = span.start
        for token in tokens:
            end = at + (span.end - span.start) * (len(token) + 1) / total
            words.append(_Word(token, at, end, (piece, index)))
            at = end
    return words


def _join(earlier: list[_Word], later: list[_Word], cut: float, overlap: float) -> list[_Word]:
    # Only words around the cut can be the same speech; a phrase repeated elsewhere must not match.
    # The extra second allows for the estimated word times.
    first = next((i for i, word in enumerate(earlier) if word.middle >= cut - overlap - 1), len(earlier))
    last = next((i for i, word in enumerate(later) if word.middle > cut + overlap + 1), len(later))
    tail = [word.key for word in earlier[first:]]
    head = [word.key for word in later[:last]]
    match = SequenceMatcher(None, tail, head, autojunk=False).find_longest_match()
    # One or two shared words ("the", "and the") prove nothing unless that is all there is to share.
    if match.size and match.size >= min(3, len(tail), len(head)):
        half = match.size // 2
        return earlier[: first + match.a + half] + later[match.b + half :]
    return [word for word in earlier if word.middle < cut] + [word for word in later if word.middle >= cut]


def merge_pieces(pieces: list[list[Span]], cuts: list[float], overlap: float) -> list[Span]:
    """One transcript from ``pieces``; ``cuts[i]`` is where ``pieces[i + 1]`` takes over from ``pieces[i]``.

    The result is in time order, its segments do not overlap and each one ends after it starts.
    """
    words: list[_Word] = []
    for index, spans in enumerate(pieces):
        piece = _words(index, spans)
        words = _join(words, piece, cuts[index - 1], overlap) if index else piece

    merged: list[Span] = []
    previous_end = 0.0
    carried = ""  # words with no time of their own, waiting for a segment to join
    for _, group in groupby(words, key=lambda word: word.segment):
        run = list(group)
        start = round(max(run[0].start, previous_end), 3)
        end = round(run[-1].end, 3)
        text = " ".join(word.text for word in run)
        # Providers return instant segments, and clamping to the previous end can create one. The database
        # requires a length, so the words join a neighbour instead.
        if end <= start:
            if merged:
                merged[-1] = Span(merged[-1].start, merged[-1].end, f"{merged[-1].text} {text}")
            else:
                carried = f"{carried} {text}".strip()
            continue
        merged.append(Span(start, end, f"{carried} {text}".strip()))
        carried, previous_end = "", end
    if carried:  # nothing in the whole recording had a length
        merged.append(Span(previous_end, previous_end + 0.01, carried))
    return merged
