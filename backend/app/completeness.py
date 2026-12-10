"""Source-aware retrieval completeness for grounded chat.

Lexical retrieval can return evidence from only one of the two selected
documents when the other document does not share the question's terms.  For
job-requirement, candidate-experience and comparison questions this module adds
a deterministic search over the complete selected document, so an absence claim
is never inferred from a top-k miss.  Only matching or representative chunks are
added to the prompt; the complete document is never injected.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
import re

from .models import AnalysisResponse, Chunk, Document, DocumentType
from .store import lexical_query_terms, lexical_tokens

# Question words that describe the task rather than the skill being asked about.
_SCAFFOLDING_TERMS = frozenset({
    "ability", "able", "actual", "actually", "against", "appear", "appears", "ask",
    "asks", "asked", "available", "bonus", "both", "between", "capable",
    "comfortable", "compared", "comparison", "contain", "contained", "contains",
    "current", "describe", "described", "either",
    "document", "documents", "employer", "essential", "exact", "exactly",
    "expert", "expertise", "explicit", "explicitly", "familiar",
    "familiarity", "good", "hands-on", "important", "include", "included",
    "includes", "known", "knowledge", "list", "listed", "listing", "lists",
    "mention", "mentioned", "mentions", "name", "named", "names",
    "necessary", "offer", "offered", "offers", "plus", "posting", "present",
    "presented", "proficiency", "proficient", "profile", "require",
    "required", "requirement", "requiring", "requires", "say", "saying",
    "says", "selected", "show", "showing", "shown", "shows", "state",
    "stated", "states", "strong", "support", "supported", "supports",
    "uploaded", "versus", "vs", "weak", "whole", "by",
    # Apostrophes split into fragments (for example "candidate's" -> "candidate",
    # "s"); these fragments are never skill terms.
    "d", "ll", "m", "re", "s", "t", "ve",
})

_COMPARISON_PATTERN = re.compile(
    r"\b(?:compare|compares|comparing|comparison|align|aligned|alignment|"
    r"match|matched|matching|fit|fits|gap|gaps|missing|versus|vs|both|"
    r"difference|differences|strongest|weakness|weaknesses|prepare|"
    r"preparation|interview|overlap|transferable)\b",
    re.IGNORECASE,
)
_CANDIDATE_PATTERN = re.compile(
    r"\b(?:candidate|candidates|resume|cv|my\s+experience|my\s+skills|"
    r"my\s+background|do\s+i\s+have|have\s+i|worked\s+with)\b",
    re.IGNORECASE,
)
_JOB_PATTERN = re.compile(
    r"\b(?:job|jobs|role|roles|position|positions|employer|posting|"
    r"description|listing|require|requires|required|requirement|"
    r"requirements|qualification|qualifications|looking\s+for|asks?\s+for)\b",
    re.IGNORECASE,
)
_WEAK_JOB_PATTERN = re.compile(
    r"\b(?:list|lists|listed|listing|mention|mentions|mentioned|explicit|"
    r"explicitly|state|states|stated)\b",
    re.IGNORECASE,
)
_REQUIREMENT_WORDS = frozenset({
    "must", "need", "needs", "preferred", "qualification", "qualifications",
    "require", "required", "requirement", "requirements", "responsibility",
    "responsibilities", "skill", "skills",
})
# Comparison questions name a side of the comparison ("candidate's Angular",
# "job's Docker").  Splitting on comparison joiners lets the server search each
# source for only the terms the user asked that source about.
_SIDE_NOUN = r"(?:candidate|candidates|resume|cv|job|jobs|role|roles|position|positions|employer|posting|description|listing)"
# Only split a comparison where the joiner actually introduces a named side.
# Splitting every "and" would move a candidate skill list ("Angular and
# TypeScript experience") into the job search and manufacture false missing
# terms for skills the user never attributed to the job.
_SOURCE_SPLIT_PATTERN = re.compile(
    rf"\b(?:compared\s+to|with|and|to|vs\.?|versus|against)\b"
    rf"(?=\s+(?:the\s+|this\s+|selected\s+|uploaded\s+)?{_SIDE_NOUN}\b)|[;]",
    re.IGNORECASE,
)
_CANDIDATE_SIDE_PATTERN = re.compile(
    r"\b(?:candidate|candidates|resume|cv|my|me|i)\b",
    re.IGNORECASE,
)
_JOB_SIDE_PATTERN = re.compile(
    r"\b(?:job|jobs|role|roles|position|positions|employer|posting|"
    r"description|listing|require|requires|required|requirement|"
    r"requirements|list|lists|listed|mention|mentions|mentioned|"
    r"include|includes|included|qualification|qualifications|"
    r"ask|asks|asked|looking|need|needs|must|preferred|responsibility|"
    r"responsibilities|skill|skills)\b",
    re.IGNORECASE,
)


class QuestionFocus(StrEnum):
    """What kind of source evidence the question needs."""

    JOB_REQUIREMENTS = "job_requirements"
    CANDIDATE_EXPERIENCE = "candidate_experience"
    COMPARISON = "comparison"
    GENERAL = "general"


@dataclass(frozen=True)
class DocumentSearch:
    """Deterministic term coverage over one complete selected document."""

    document_type: DocumentType
    terms: tuple[str, ...]
    found_terms: tuple[str, ...]
    missing_terms: tuple[str, ...]
    related_terms: tuple[str, ...]
    matched_chunks: tuple[Chunk, ...] = field(repr=False, compare=False)
    representative_chunks: tuple[Chunk, ...] = field(repr=False, compare=False)

    def prompt_payload(self) -> dict[str, object]:
        coverage = (*self.matched_chunks, *self.representative_chunks)
        return {
            "document": self.document_type.value,
            "searched_terms": list(self.terms),
            "found_terms": list(self.found_terms),
            "missing_terms": list(self.missing_terms),
            "related_terms": list(self.related_terms),
            "matched_chunk_ids": [chunk.id for chunk in self.matched_chunks],
            "coverage_chunk_ids": list(
                dict.fromkeys(chunk.id for chunk in coverage)
            ),
        }


@dataclass(frozen=True)
class SourceSearch:
    """Server-computed coverage metadata supplied to the chat prompt."""

    focus: QuestionFocus
    terms: tuple[str, ...]
    documents: tuple[DocumentSearch, ...]
    # The only terms an absence claim may name.  It is empty unless the user
    # explicitly asked the selected job about that term, so unrelated top-k or
    # query-expansion misses can never become absence claims.
    absence_terms: tuple[str, ...] = ()

    def prompt_payload(self) -> dict[str, object]:
        return {
            "focus": self.focus.value,
            "searched_terms": list(self.terms),
            "absence_scope_terms": list(self.absence_terms),
            "documents": [document.prompt_payload() for document in self.documents],
        }

    def _job_search(self) -> DocumentSearch | None:
        return next(
            (
                document
                for document in self.documents
                if document.document_type == DocumentType.JOB
            ),
            None,
        )

    @property
    def job_searched_terms(self) -> frozenset[str]:
        job = self._job_search()
        return frozenset(job.terms) if job is not None else frozenset()

    @property
    def absence_term_scope(self) -> frozenset[str]:
        return frozenset(self.absence_terms)

    @property
    def job_found_terms(self) -> frozenset[str]:
        job = self._job_search()
        return frozenset(job.found_terms) if job is not None else frozenset()

    @property
    def job_absence_terms(self) -> frozenset[str]:
        job = self._job_search()
        return frozenset(job.missing_terms) if job is not None else frozenset()

    def job_related_terms_for(self, term: str) -> frozenset[str]:
        job = self._job_search()
        if job is None:
            return frozenset()
        claim_terms = lexical_query_terms(term)
        return frozenset(
            related
            for related in job.related_terms
            if any(
                len(claim) >= 3
                and (related.startswith(claim) or claim.startswith(related))
                for claim in claim_terms
            )
        )


def classify_question(question: str) -> QuestionFocus:
    """Classify the source focus of a chat question deterministically."""
    if _COMPARISON_PATTERN.search(question):
        return QuestionFocus.COMPARISON
    candidate = bool(_CANDIDATE_PATTERN.search(question))
    job = bool(_JOB_PATTERN.search(question))
    if candidate and job:
        return QuestionFocus.COMPARISON
    if candidate:
        return QuestionFocus.CANDIDATE_EXPERIENCE
    if job:
        return QuestionFocus.JOB_REQUIREMENTS
    if _WEAK_JOB_PATTERN.search(question):
        return QuestionFocus.JOB_REQUIREMENTS
    return QuestionFocus.GENERAL


def _skill_terms(terms: set[str]) -> set[str]:
    """Keep searchable skill terms; drop task scaffolding and bare labels.

    Bare digits come from ordinal document labels ("Job 1", "Job 2") and from
    numbered requirement lists, not from skill names.  Searching for them makes
    coverage report false hits or false misses and can turn a document label
    into a bogus absence claim, so they never enter a completeness search.
    """
    return {
        term for term in terms
        if term not in _SCAFFOLDING_TERMS and not term.isdigit()
    }


def question_terms(question: str) -> tuple[str, ...]:
    """Extract the skill-like terms a question asks about."""
    return tuple(sorted(_skill_terms(lexical_query_terms(question))))


def source_question_terms(
    question: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Attribute comparison terms to the candidate side and the job side.

    A clause that names only the candidate belongs to the resume; a clause that
    names only the job belongs to the selected job.  Clauses with no side marker
    (or with both) are conservatively searched in both sources.
    """
    candidate_terms: set[str] = set()
    job_terms: set[str] = set()
    for clause in _SOURCE_SPLIT_PATTERN.split(question):
        terms = set(question_terms(clause))
        if not terms:
            continue
        candidate_side = bool(_CANDIDATE_SIDE_PATTERN.search(clause))
        job_side = bool(_JOB_SIDE_PATTERN.search(clause))
        if candidate_side and not job_side:
            candidate_terms.update(terms)
        elif job_side and not candidate_side:
            job_terms.update(terms)
        else:
            candidate_terms.update(terms)
            job_terms.update(terms)
    return tuple(sorted(candidate_terms)), tuple(sorted(job_terms))


def _analysis_terms(analysis: AnalysisResponse) -> set[str]:
    terms: set[str] = set()
    for requirement in analysis.requirements:
        terms.update(lexical_query_terms(requirement.skill))
        terms.update(lexical_query_terms(requirement.normalized_skill))
    for suggestion in analysis.skills_to_develop:
        terms.update(lexical_query_terms(suggestion.skill))
    return _skill_terms(terms)


def search_terms(
    question: str,
    analysis: AnalysisResponse,
    focus: QuestionFocus,
) -> tuple[str, ...]:
    """Choose the smallest useful per-source search vocabulary."""
    terms = set(question_terms(question))
    if focus == QuestionFocus.COMPARISON and not terms:
        # Generic comparison questions often name no skill at all; the validated
        # analysis requirements are safe query-expansion terms, not evidence.
        terms.update(_analysis_terms(analysis))
    return tuple(sorted(terms))


def _chunk_tokens(chunk: Chunk) -> set[str]:
    return set(lexical_tokens(chunk.text))


def _related_tokens(
    chunks: Sequence[Chunk], missing_terms: Sequence[str]
) -> tuple[str, ...]:
    related: set[str] = set()
    for chunk in chunks:
        for token in _chunk_tokens(chunk):
            for term in missing_terms:
                if len(term) < 3 or token == term:
                    continue
                if token.startswith(term) or term.startswith(token):
                    related.add(token)
    return tuple(sorted(related))


def _representative_chunks(document: Document, limit: int = 1) -> tuple[Chunk, ...]:
    """Pick a small, deterministic chunk that best represents the document."""

    def score(chunk: Chunk) -> tuple[int, int, int, int]:
        tokens = lexical_tokens(chunk.text)
        requirement_hits = sum(1 for token in tokens if token in _REQUIREMENT_WORDS)
        bullet_lines = len(
            re.findall(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", chunk.text)
        )
        return (requirement_hits, bullet_lines, len(tokens), -chunk.chunk_sequence)

    ordered = sorted(document.chunks, key=lambda chunk: (score(chunk), chunk.id), reverse=True)
    return tuple(ordered[:limit])


def search_document(document: Document, terms: Sequence[str]) -> DocumentSearch:
    """Search the complete selected document for the requested terms."""
    unique_terms = tuple(sorted(set(terms)))
    found: set[str] = set()
    matched: list[tuple[Chunk, int]] = []
    for chunk in document.chunks:
        tokens = _chunk_tokens(chunk)
        hits = [term for term in unique_terms if term in tokens]
        if hits:
            found.update(hits)
            matched.append((chunk, len(hits)))
    missing = tuple(term for term in unique_terms if term not in found)
    matched.sort(
        key=lambda item: (-item[1], item[0].chunk_sequence, item[0].id)
    )
    return DocumentSearch(
        document_type=document.document_type,
        terms=unique_terms,
        found_terms=tuple(sorted(found)),
        missing_terms=missing,
        related_terms=_related_tokens(document.chunks, missing),
        matched_chunks=tuple(chunk for chunk, _ in matched),
        representative_chunks=_representative_chunks(document),
    )


def augment_retrieval(
    question: str,
    analysis: AnalysisResponse,
    resume: Document,
    job: Document,
    retrieved: Sequence[Chunk],
    *,
    per_document_limit: int = 3,
) -> tuple[tuple[Chunk, ...], SourceSearch | None]:
    """Add source-aware deterministic evidence without enlarging the prompt.

    Job-requirement questions always get either matching job evidence or one
    representative job chunk plus a full-document absence signal.  Candidate
    questions search only the resume.  Comparison questions search both sources
    independently.  General questions keep the original retrieval behaviour.
    """
    focus = classify_question(question)
    explicit_terms = question_terms(question)
    terms = search_terms(question, analysis, focus)
    if focus == QuestionFocus.GENERAL:
        return tuple(retrieved), None

    resume_terms = terms
    job_terms = terms
    explicit_job_terms: tuple[str, ...] = ()
    if focus == QuestionFocus.COMPARISON:
        # A comparison asks about a candidate side and a job side.  Search each
        # source only for the terms attributed to that side so a missing term on
        # the other side never becomes an unrelated absence claim.
        resume_terms, job_terms = source_question_terms(question)
        if explicit_terms and job_terms:
            # Absence may only be reported for job-side terms the question itself
            # named, never for analysis query-expansion terms.
            explicit_job_terms = job_terms
        if not resume_terms:
            resume_terms = terms
        if not job_terms:
            job_terms = terms
        terms = tuple(sorted(set(resume_terms) | set(job_terms)))
    elif focus == QuestionFocus.CANDIDATE_EXPERIENCE:
        job_terms = ()
    elif focus == QuestionFocus.JOB_REQUIREMENTS:
        resume_terms = ()

    resume_search = (
        search_document(resume, resume_terms)
        if focus in {QuestionFocus.CANDIDATE_EXPERIENCE, QuestionFocus.COMPARISON}
        else None
    )
    job_search = (
        search_document(job, job_terms)
        if focus in {QuestionFocus.JOB_REQUIREMENTS, QuestionFocus.COMPARISON}
        else None
    )

    selected: dict[str, list[Chunk]] = {resume.id: [], job.id: []}
    allowed_ids = {resume.id, job.id}
    if focus == QuestionFocus.JOB_REQUIREMENTS:
        allowed_ids = {job.id}
    elif focus == QuestionFocus.CANDIDATE_EXPERIENCE:
        allowed_ids = {resume.id}

    def add(chunk: Chunk) -> None:
        bucket = selected.get(chunk.document_id)
        if bucket is None or chunk.document_id not in allowed_ids:
            return
        if len(bucket) >= per_document_limit:
            return
        if all(existing.id != chunk.id for existing in bucket):
            bucket.append(chunk)

    # Exact deterministic matches are the strongest source-aware evidence.
    for search in (resume_search, job_search):
        if search is not None:
            for chunk in search.matched_chunks:
                add(chunk)
    # Keep the existing retriever's evidence, bounded per document.
    for chunk in retrieved:
        add(chunk)
    # A job-focused question must still be able to say a term is not explicitly
    # listed, so give the model one real job chunk to cite for that claim.  A
    # broad question with no skill-like terms also gets a representative chunk
    # so the answer is not blocked by a top-k miss.
    if job_search is not None and not selected[job.id]:
        for chunk in job_search.representative_chunks:
            add(chunk)
    if resume_search is not None and not terms and not selected[resume.id]:
        for chunk in resume_search.representative_chunks:
            add(chunk)

    ordered = [*selected[job.id], *selected[resume.id]]
    selected_ids = {chunk.id for chunk in ordered}
    # Only advertise coverage chunks that actually reached the prompt, so the
    # model can never be told to cite an identifier that validation will reject.
    documents = tuple(
        replace(
            search,
            matched_chunks=tuple(
                chunk for chunk in search.matched_chunks if chunk.id in selected_ids
            ),
            representative_chunks=tuple(
                chunk
                for chunk in search.representative_chunks
                if chunk.id in selected_ids
            ),
        )
        for search in (resume_search, job_search)
        if search is not None
    )
    if focus == QuestionFocus.JOB_REQUIREMENTS:
        absence_terms = job_terms
    elif focus == QuestionFocus.COMPARISON:
        absence_terms = explicit_job_terms
    else:
        absence_terms = ()
    return tuple(ordered), SourceSearch(
        focus=focus,
        terms=terms,
        documents=documents,
        absence_terms=absence_terms,
    )
