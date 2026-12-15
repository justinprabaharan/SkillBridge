import logging
import re
from dataclasses import dataclass

from pydantic import ValidationError

from .completeness import QuestionFocus, SourceSearch
from .models import ChatClaim, ChatGenerationResponse, ChatRequest, Document, Evidence
from .prompts import (
    CHAT_REPAIR_SYSTEM_PROMPT,
    CHAT_SYSTEM_PROMPT,
    build_chat_prompt,
    build_chat_repair_prompt,
)
from .providers import GenerationResult, LLMProvider, SUCCESSFUL_STOP_REASONS
from .store import lexical_query_terms, lexical_tokens

logger = logging.getLogger(__name__)

_EXPLICIT_ABSENCE_MARKERS = (
    "not explicitly",
    "does not explicitly",
    "doesn't explicitly",
    "isn't explicitly",
    "no explicit",
    "not listed",
    "not mentioned",
    "not named",
    "not stated",
    "not specified",
    "not included",
    "not present",
    "not among",
    "not one of",
    "no mention",
    "unlisted",
    "absent from",
    "does not list",
    "does not mention",
    "does not name",
    "does not state",
    "does not specify",
    "does not include",
    "doesn't list",
    "doesn't mention",
    "doesn't name",
    "doesn't state",
    "doesn't specify",
    "doesn't include",
    "isn't listed",
    "isn't mentioned",
    "isn't named",
    "isn't stated",
    "isn't specified",
    "isn't included",
    "isn't present",
)
_DEFINITIVE_ABSENCE_MARKERS = (
    "not required",
    "does not require",
    "doesn't require",
    "isn't required",
    "not a requirement",
    "isn't a requirement",
    "no requirement",
    "not mandatory",
    "isn't mandatory",
    "not necessary",
    "isn't necessary",
    "not needed",
    "isn't needed",
    "does not need",
    "doesn't need",
    "need not",
    "no need",
    "no equivalent",
    "no similar",
    "no such requirement",
    "unnecessary",
)
# Broad vocabulary used to find absence wording smuggled into an otherwise
# positive claim, and to discard it from comparisons.  These words are broader
# than the phrases an authoritative ``not_listed`` claim may use.
_INCIDENTAL_ABSENCE_MARKERS = (
    "missing",
    "absent",
    "lacks",
    "lack of",
    "without",
    "not part of",
    "excluded",
    "omitted",
)
_ABSENCE_WORDING_MARKERS = (
    _EXPLICIT_ABSENCE_MARKERS
    + _DEFINITIVE_ABSENCE_MARKERS
    + _INCIDENTAL_ABSENCE_MARKERS
)


_SINGLE_JSON_FENCE = re.compile(
    r"\A\s*```(?:json)?\s*\n(?P<body>.*?)\n?\s*```\s*\Z",
    re.DOTALL | re.IGNORECASE,
)


def _unfence_json(text: str) -> str | None:
    """Unwrap one complete Markdown JSON fence, or return None.

    The model sometimes wraps otherwise valid JSON in a fence despite the prompt
    ban.  Unwrapping keeps every validation gate in place and only removes the
    presentation layer; partially fenced or prose-wrapped output is still
    rejected.
    """
    match = _SINGLE_JSON_FENCE.match(text)
    return match.group("body") if match else None


def _normalized_quote(text: str) -> str:
    """Compare quotes independent of line breaks, filler spacing and case."""
    return " ".join(text.split()).casefold()


def _term_tokens(text: str) -> list[str]:
    return lexical_tokens(text)


def _phrase_present_in_text(term: str, text: str) -> bool:
    """Return true only when the exact term appears as whole tokens."""
    term_tokens = _term_tokens(term)
    if not term_tokens:
        return False
    text_tokens = _term_tokens(text)
    width = len(term_tokens)
    return any(
        text_tokens[index:index + width] == term_tokens
        for index in range(len(text_tokens) - width + 1)
    )


def _absence_term_is_covered(term: str, allowed_terms: frozenset[str]) -> bool:
    """The model may only report absence for a term the server searched for."""
    claim_terms = lexical_query_terms(term)
    meaningful = {token for token in claim_terms if not token.isdigit()}
    return bool(meaningful) and meaningful <= allowed_terms


def _absence_claim_is_explicit(
    text: str, related_terms: frozenset[str]
) -> bool:
    """Absence must mean "not explicitly listed", not "not required"."""
    normalized = _normalized_quote(text)
    if any(marker in normalized for marker in _DEFINITIVE_ABSENCE_MARKERS):
        return False
    if related_terms and "explicit" not in normalized:
        return False
    return any(marker in normalized for marker in _EXPLICIT_ABSENCE_MARKERS)


def _comparison_absence_is_out_of_scope(
    claim: ChatClaim, source_search: SourceSearch | None
) -> bool:
    """A comparison only discusses absence the user explicitly asked the job about.

    A comparison names a candidate side and a job side.  The model sometimes adds
    an extra prose assertion that the candidate-side skill is "not required" by
    the job, although the user never asked that.  Such a claim bypasses the
    complete-document absence verification and is never surfaced.  A structured
    absence (``not_listed``) is out of scope unless the user explicitly asked the
    job about that exact term, and it is discarded when the authoritative search
    found the term in the selected job.
    """
    if source_search is None or source_search.focus != QuestionFocus.COMPARISON:
        return False
    if claim.not_listed is not None:
        # The server-authoritative search already found the term: the model's
        # absence assertion is factually false, not a useful comparison claim.
        if _absence_term_is_covered(claim.not_listed, source_search.job_found_terms):
            return True
        return not _absence_term_is_covered(
            claim.not_listed, source_search.absence_term_scope
        )
    # Prose absence in a comparison is an alternate, unverified representation;
    # the contract requires the not_listed field instead.
    return any(
        marker in _normalized_quote(claim.text)
        for marker in _ABSENCE_WORDING_MARKERS
    )


class ChatOutputError(ValueError):
    """The provider returned malformed or unsupported chat output."""


@dataclass(frozen=True)
class ChatRepair:
    """Token and latency accounting for the single repair attempt."""

    accepted: bool
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None


@dataclass(frozen=True)
class ChatAnswer:
    text: str
    cited_chunk_ids: tuple[str, ...]
    repair: ChatRepair | None = None


_NON_REPAIRABLE_ERRORS = (
    "Chat output was incomplete or empty.",
    "Chat output contained unsupported content blocks.",
)


class ChatService:
    def __init__(self, provider: LLMProvider, *, repair_enabled: bool = False) -> None:
        self.provider = provider
        self.repair_enabled = repair_enabled

    def answer(
        self,
        request: ChatRequest,
        resume: Document,
        job: Document,
        evidence: list[Evidence],
        source_search: SourceSearch | None = None,
    ) -> ChatAnswer:
        result = self.provider.generate(
            CHAT_SYSTEM_PROMPT,
            build_chat_prompt(request, resume, job, evidence, source_search),
        )
        try:
            return self._validate(
                result, request, resume, job, evidence, source_search
            )
        except ChatOutputError as exc:
            if not self.repair_enabled or str(exc) in _NON_REPAIRABLE_ERRORS:
                raise
            original_error = str(exc)
        repair_result = self.provider.generate(
            CHAT_REPAIR_SYSTEM_PROMPT,
            build_chat_repair_prompt(
                request,
                resume,
                job,
                evidence,
                source_search,
                previous_output=result.text,
                validation_error=original_error,
            ),
        )
        try:
            repaired = self._validate(
                repair_result, request, resume, job, evidence, source_search
            )
        except ChatOutputError as repair_exc:
            logger.warning(
                "Chat repair rejected: request_id=%s repair_request_id=%s "
                "original_error=%s repair_error=%s input_tokens=%s "
                "output_tokens=%s latency_ms=%s",
                result.request_id,
                repair_result.request_id,
                original_error,
                str(repair_exc),
                repair_result.input_tokens,
                repair_result.output_tokens,
                repair_result.latency_ms,
            )
            raise ChatOutputError(
                "Chat output was rejected before and after one repair attempt."
            ) from None
        logger.warning(
            "Chat repair accepted: request_id=%s repair_request_id=%s "
            "original_error=%s input_tokens=%s output_tokens=%s latency_ms=%s",
            result.request_id,
            repair_result.request_id,
            original_error,
            repair_result.input_tokens,
            repair_result.output_tokens,
            repair_result.latency_ms,
        )
        return ChatAnswer(
            repaired.text,
            repaired.cited_chunk_ids,
            ChatRepair(
                accepted=True,
                input_tokens=repair_result.input_tokens,
                output_tokens=repair_result.output_tokens,
                latency_ms=repair_result.latency_ms,
            ),
        )

    def _validate(
        self,
        result: GenerationResult,
        request: ChatRequest,
        resume: Document,
        job: Document,
        evidence: list[Evidence],
        source_search: SourceSearch | None,
    ) -> ChatAnswer:
        if result.content_block_types and any(
            block_types != ("text",) for block_types in result.content_block_types
        ):
            self._log_rejection(result, "unsupported_content")
            raise ChatOutputError("Chat output contained unsupported content blocks.")
        if (
            not result.text.strip()
            or result.stop_reason not in SUCCESSFUL_STOP_REASONS
        ):
            self._log_rejection(result, "incomplete")
            raise ChatOutputError("Chat output was incomplete or empty.")
        try:
            response = ChatGenerationResponse.model_validate_json(result.text)
        except ValidationError:
            unfenced = _unfence_json(result.text)
            if unfenced is None:
                self._log_rejection(result, "invalid_schema")
                raise ChatOutputError(
                    "Chat output did not match the response schema."
                ) from None
            try:
                response = ChatGenerationResponse.model_validate_json(unfenced)
            except ValidationError:
                self._log_rejection(result, "invalid_schema")
                raise ChatOutputError(
                    "Chat output did not match the response schema."
                ) from None

        claims = tuple(
            claim
            for claim in response.claims
            if not _comparison_absence_is_out_of_scope(claim, source_search)
        )
        if len(claims) != len(response.claims):
            # The dropped claims are never returned to the client; every remaining
            # claim still passes the full citation, scope, anchor and absence checks.
            logger.warning(
                "Chat comparison claims dropped: request_id=%s outcome=out_of_scope_absence "
                "dropped=%d kept=%d",
                result.request_id,
                len(response.claims) - len(claims),
                len(claims),
            )
        evidence_by_id = {item.chunk_id: item for item in evidence}
        cited_ids = tuple(
            dict.fromkeys(
                chunk_id
                for claim in claims
                for chunk_id in claim.source_chunk_ids
            )
        )
        if any(chunk_id not in evidence_by_id for chunk_id in cited_ids):
            self._log_rejection(result, "invalid_citations")
            raise ChatOutputError("Chat output referenced unavailable evidence.")
        scoped_ids = {
            "resume": {
                chunk_id
                for chunk_id, item in evidence_by_id.items()
                if item.document_id == resume.id
            },
            "job": {
                chunk_id
                for chunk_id, item in evidence_by_id.items()
                if item.document_id == job.id
            },
        }
        for claim in claims:
            # A claim must be supported by the document it talks about: resume excerpts
            # cannot establish job requirements and job excerpts cannot establish
            # candidate experience, even when both are in the retrieved context.
            if any(
                chunk_id not in scoped_ids[claim.source]
                for chunk_id in claim.source_chunk_ids
            ):
                self._log_rejection(result, "invalid_citation_scope")
                raise ChatOutputError(
                    "Chat output cited evidence outside the claim's document scope."
                )
            if claim.not_listed is not None:
                # Absence is verified against the whole selected job document, not
                # against whichever excerpts retrieval happened to return.
                job_text = " ".join(chunk.text for chunk in job.chunks)
                if claim.source != "job" or _phrase_present_in_text(
                    claim.not_listed, job_text
                ):
                    self._log_rejection(result, "ungrounded_claim")
                    raise ChatOutputError(
                        "Chat output claimed a job requirement is absent when it is not."
                    )
                related = (
                    source_search.job_related_terms_for(claim.not_listed)
                    if source_search is not None
                    else frozenset()
                )
                if not _absence_claim_is_explicit(claim.text, related):
                    self._log_rejection(result, "ungrounded_absence_wording")
                    raise ChatOutputError(
                        "Chat output must say the term is not explicitly listed, "
                        "not that it is not required."
                    )
                # An absence claim is only trustworthy when the server searched the
                # complete selected job for that term.  A general question has no
                # such coverage, so it may not produce an absence claim at all.
                if source_search is None or not source_search.job_searched_terms:
                    self._log_rejection(result, "invalid_absence_scope")
                    raise ChatOutputError(
                        "Chat output claimed job absence without job coverage."
                    )
                if not _absence_term_is_covered(
                    claim.not_listed, source_search.absence_term_scope
                ):
                    self._log_rejection(result, "invalid_absence_term")
                    raise ChatOutputError(
                        "Chat output claimed absence for a term that was not checked."
                    )
                continue
            anchor = _normalized_quote(claim.anchor or "")
            if not anchor or not any(
                anchor in _normalized_quote(evidence_by_id[chunk_id].quote)
                for chunk_id in claim.source_chunk_ids
            ):
                self._log_rejection(result, "ungrounded_claim")
                raise ChatOutputError(
                    "Chat output made a claim its cited evidence does not contain."
                )
            # A positive-looking claim can still smuggle in an absence conclusion.
            # Reject absence wording unless the quoted job evidence itself states it.
            if claim.source == "job" and any(
                marker in _normalized_quote(claim.text)
                for marker in _ABSENCE_WORDING_MARKERS
            ) and not any(
                marker in anchor for marker in _ABSENCE_WORDING_MARKERS
            ):
                self._log_rejection(result, "ungrounded_absence_wording")
                raise ChatOutputError(
                    "Chat output must ground job absence claims in the job search."
                )
        if response.insufficient_evidence or not claims:
            return ChatAnswer(
                "The retrieved evidence does not support a reliable answer.",
                (),
            )
        return ChatAnswer(
            "\n".join(claim.text for claim in claims),
            cited_ids,
        )

    @staticmethod
    def _log_rejection(result: GenerationResult, outcome: str) -> None:
        logger.warning(
            "Chat generation rejected: request_id=%s model_id=%s outcome=%s "
            "input_tokens=%s output_tokens=%s latency_ms=%s",
            result.request_id,
            result.model_id,
            outcome,
            result.input_tokens,
            result.output_tokens,
            result.latency_ms,
        )
