"""Parse explicit displayed job references such as ``Job #2`` or ``the third job``.

The ``Job #N`` label is a presentation label shared with the frontend: jobs are
numbered in the owner-scoped, canonical document order returned by the catalog.
Parsing deliberately requires an explicit reference cue (a ``job`` label, a
number, or ``the <ordinal> job``) so ordinary career-history phrases such as
"my first job" or "I left my job two years ago" do not silently select a
document.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .models import Document, DocumentType

_ORDINAL_WORDS: dict[str, int] = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "eleventh": 11,
    "twelfth": 12,
    "thirteenth": 13,
    "fourteenth": 14,
    "fifteenth": 15,
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
}
_ORDINAL_TOKEN = rf"(?:{'|'.join(_ORDINAL_WORDS)}|\d+(?:st|nd|rd|th))"
_POSSESSIVE_BEFORE_JOB = re.compile(
    r"\b(?:my|your|his|her|their|our|its)\s*$",
    re.IGNORECASE,
)
_DURATION_UNIT = (
    r"(?:years?|yrs?|months?|mos?|weeks?|wks?|days?|hours?|hrs?|"
    r"minutes?|mins?|seconds?|secs?)"
)

# Job #2, job number 2
_JOB_LABEL_REF = re.compile(
    r"\bjob\s*(?:#|number)\s*(?P<number>\d+)\b",
    re.IGNORECASE,
)
# Job #1 and #2, Job #1, #2, and #3
_JOB_HASH_LIST_REF = re.compile(
    r"\bjob\s*#\s*(?P<first>\d+)"
    r"(?P<rest>(?:\s*(?:(?:,|and|or|&|/)\s*)+#\s*\d+)+)",
    re.IGNORECASE,
)
# Job 2 (but not "my job 2" or "job 2 years ago")
_JOB_BARE_NUMBER_REF = re.compile(
    rf"\bjob\s+(?P<number>\d+)\b(?!\s*{_DURATION_UNIT}\b)",
    re.IGNORECASE,
)
# the second job, the 3rd job, the first and second job
_ORDINAL_LIST_REF = re.compile(
    rf"\bthe\s+(?P<list>{_ORDINAL_TOKEN}"
    rf"(?:\s*(?:(?:,|and|or|&|/)\s*)+(?:the\s+)?{_ORDINAL_TOKEN})*)\s+job\b"
    # "the second job interview" is a career-history question, not a request
    # to switch to the uploaded job with that ordinal.
    r"(?!\s+(?:interview|offer|onboarding)\b)",
    re.IGNORECASE,
)
_ORDINAL_TOKEN_REF = re.compile(rf"\b(?P<token>{_ORDINAL_TOKEN})\b", re.IGNORECASE)


def ordered_jobs(documents: Sequence[Document]) -> tuple[Document, ...]:
    """Return job documents in the catalog's deterministic display order."""
    return tuple(
        document for document in documents
        if document.document_type == DocumentType.JOB
    )


def _ordinal_value(token: str) -> int | None:
    folded = token.casefold()
    if folded in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[folded]
    digits = re.match(r"(\d+)", folded)
    return int(digits.group(1)) if digits else None


def parse_job_reference_ordinals(question: str) -> tuple[int, ...]:
    """Return sorted, unique 1-based job ordinals explicitly named in a question.

    Career-history phrases such as "my first job" are intentionally excluded;
    an explicit displayed label (``Job #2``) or an article-marked ordinal
    reference (``the second job``) is required.
    """
    ordinals: set[int] = set()
    for match in _JOB_LABEL_REF.finditer(question):
        ordinals.add(int(match.group("number")))
    for match in _JOB_HASH_LIST_REF.finditer(question):
        ordinals.add(int(match.group("first")))
        ordinals.update(int(value) for value in re.findall(r"#\s*(\d+)", match.group("rest")))
    for match in _JOB_BARE_NUMBER_REF.finditer(question):
        if _POSSESSIVE_BEFORE_JOB.search(question[:match.start()]):
            continue
        ordinals.add(int(match.group("number")))
    for match in _ORDINAL_LIST_REF.finditer(question):
        for token_match in _ORDINAL_TOKEN_REF.finditer(match.group("list")):
            value = _ordinal_value(token_match.group("token"))
            if value is not None:
                ordinals.add(value)
    return tuple(sorted(ordinals))


def format_job_label(ordinal: int, job: Document) -> str:
    return f"Job #{ordinal} ({job.filename})"
