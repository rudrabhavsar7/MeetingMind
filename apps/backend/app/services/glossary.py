"""EXPERIMENTAL: a workspace's names and project terms, given to speech-to-text as a prompt.

Off unless an admin saves a list in the workspace settings. It recovers some misheard terms, but in the
one measurement so far (issue #52) Whisper also produced about two sentences that are missing without
the prompt, so check transcripts before relying on it.
"""

from __future__ import annotations

from collections.abc import Mapping

SETTING = "stt_glossary"
MAX_TERMS = 30
MAX_TERM_CHARS = 40
MAX_TOTAL_CHARS = 600  # well inside Whisper's prompt limit of 224 tokens


def clean_terms(value: object) -> list[str]:
    """The list as it is stored: trimmed, without blanks or repeats. Raises ValueError if it is unusable."""
    if not isinstance(value, list) or not all(isinstance(term, str) for term in value):
        raise ValueError(f"{SETTING} must be a list of strings")
    terms = list(dict.fromkeys(cleaned for term in value if (cleaned := " ".join(term.split()))))
    if len(terms) > MAX_TERMS:
        raise ValueError(f"{SETTING} takes at most {MAX_TERMS} terms")
    if any(len(term) > MAX_TERM_CHARS for term in terms) or sum(map(len, terms)) > MAX_TOTAL_CHARS:
        raise ValueError(f"{SETTING} terms are too long (each up to {MAX_TERM_CHARS} characters, {MAX_TOTAL_CHARS} in all)")
    return terms


def glossary_prompt(settings: Mapping[str, object] | None) -> str | None:
    """The prompt for these workspace settings, or None when there is no glossary."""
    try:
        terms = clean_terms((settings or {}).get(SETTING, []))
    except ValueError:
        return None
    if not terms:
        return None
    # A sentence worked in the measurement; "Glossary: a, b, c." did not.
    listed = terms[0] if len(terms) == 1 else f"{', '.join(terms[:-1])} and {terms[-1]}"
    return f"In today's meeting we talk about {listed}."
