"""Deterministic refusal rule for CJI-like D20 training and aggregate inputs.

Townlight Safety does not ingest criminal justice information (CJI).  This
module is deliberately small and conservative: it refuses public or private
text in D20 training records and aggregate statistics that looks like CJI,
a police case/incident identifier, or a personal identifier commonly treated
as CJI.  It is a refusal rule, not a full CJI classifier, and it does not
rewrite or strip accepted text.
"""

from __future__ import annotations

import re

from townlight_core.source_approval import InvalidInput

CJI_REFUSAL_PREFIX = "CJI is excluded"

_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        # Explicit criminal-justice terms and record-system names.
        r"\bcji\b",
        r"\bcjis\b",
        r"\bncic\b",
        r"\bciis\b",
        r"\bcriminal[\s-]+justice[\s-]+information\b",
        r"\bcriminal[\s-]+(?:history|record|records|background)\b",
        r"\b(?:arrest|booking|conviction|probation|parole|sex[\s-]+offender|juvenile)"
        r"[\s-]+(?:record|records|history|report|reports)\b",
        r"\b(?:cad[\s/-]*rms|computer[\s-]+aided[\s-]+dispatch|"
        r"records[\s-]+management[\s-]+system|incident[\s-]+narratives?|"
        r"dispatch[\s-]+logs?|police[\s-]+reports?|rap[\s-]+sheets?|fingerprints?|"
        r"booking[\s-]+records?|arrest[\s-]+records?|warrants?)\b",
        r"\bcase[\s-]+(?:notes?|files?|records?)\b",
        # Case/incident/report identifier wording and identifier-like values.
        r"\b(?:case|incident|report|arrest|booking|citation|complaint|offense|warrant)"
        r"[\s-]+(?:number|no\.?|num(?:ber)?|id|identifier|ref(?:erence)?|file)\b",
        r"\b(?:case|incident|booking|arrest|warrant|offense|citation)"
        r"[\s#:/-]*[a-z]{0,6}-?\d[\d-]{2,}\b",
        # Personally identifying data commonly treated as CJI.
        r"\bssn\b",
        r"\bsocial[\s-]+security(?:[\s-]+(?:number|no\.?))?\b",
        r"\bdate[\s-]+of[\s-]+birth\b",
        r"\bdob\b",
        r"\b\d{3}-\d{2}-\d{4}\b",
    )
)


def contains_cji_like_content(value: str) -> bool:
    """Return True when ``value`` matches the conservative CJI-like rule."""

    return any(pattern.search(value) for pattern in _PATTERNS)


def ensure_no_cji_like_content(value: str, field_label: str) -> None:
    """Raise ``InvalidInput`` when a D20 field contains CJI-like content."""

    if contains_cji_like_content(value):
        raise InvalidInput(
            f"{CJI_REFUSAL_PREFIX}: {field_label} must not contain "
            "criminal-justice-information-like content"
        )
