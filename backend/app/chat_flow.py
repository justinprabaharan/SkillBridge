"""Owner-scoped chat orchestration outside the HTTP route.

The chat flow validates the selected analysis and document revisions, resolves
an explicit ``Job #N`` reference to that job's stored analysis for the selected
resume when needed, retrieves evidence only from the selected resume and target
job, and returns guidance instead of guessing when a reference is ambiguous or
not analyzed.  HTTP status mapping stays in the route.
"""

from __future__ import annotations

import logging
import re
from typing import ContextManager, Protocol

from pydantic import ValidationError

from .analysis_state import StoredAnalysis
from .catalog import DocumentCatalog
from .chat import ChatOutputError, ChatService
from .completeness import augment_retrieval
from .job_references import (
    format_job_label,
    ordered_jobs,
    parse_job_reference_ordinals,
)
from .models import (
    AnalysisResponse,
    ChatRequest,
    ChatResponse,
    Document,
    DocumentType,
    Evidence,
)
from .preview import preview_answer
from .providers import LLMProvider, MockProvider, ProviderError
from .retrieval import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    UNCERTAIN_RELEVANCE_ANSWER,
    Retriever,
    finalize_retrieval_summary,
)

logger = logging.getLogger(__name__)

DocumentVersionSnapshot = tuple[str, int]

_OTHER_JOB_SWITCH_PATTERN = re.compile(
    r"\b(?:other|another|different|second)\s+"
    r"(?:uploaded\s+)?(?:job|role|description)\b"
    # A second job *interview* is a question about the selected job, not a
    # request to switch to another uploaded description.
    r"(?!\s+(?:interview|offer|onboarding)\b)",
    re.IGNORECASE,
)
_ANALYSIS_MISMATCH_DETAIL = (
    "Analysis does not match the selected documents. Analyze the selected job again."
)
_CHANGED_DURING_CHAT_DETAIL = (
    "Documents or analysis changed during chat. Analyze the selected job again."
)


class ChatFlowError(RuntimeError):
    """A chat failure that the HTTP route maps to a status code and detail."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ChatState(Protocol):
    lock: ContextManager[object]

    def get_analysis(
        self, owner_id: str, resume_id: str, job_id: str
    ) -> StoredAnalysis | None: ...

    def document_revision(self, owner_id: str, document_id: str) -> int: ...


def _unchanged(
    catalog: DocumentCatalog,
    state: ChatState,
    owner_id: str,
    document: Document,
    version: DocumentVersionSnapshot,
) -> bool:
    return (
        catalog.get_document_version(owner_id, document.id) == version[0]
        and state.document_revision(owner_id, document.id) == version[1]
    )


def _guidance_response(answer: str) -> ChatResponse:
    return ChatResponse(answer=answer, evidence=[])


class ChatFlowService:
    def __init__(
        self,
        catalog: DocumentCatalog,
        state: ChatState,
        retriever: Retriever,
        provider: LLMProvider,
        chat_service: ChatService,
    ) -> None:
        self.catalog = catalog
        self.state = state
        self.retriever = retriever
        self.provider = provider
        self.chat_service = chat_service

    def answer(self, request: ChatRequest, owner_id: str) -> ChatResponse:
        analysis_payload = request.analysis.model_dump(mode="json")
        with self.state.lock:
            resume = self.catalog.get_document(owner_id, request.resume_id)
            if not resume or resume.document_type != DocumentType.RESUME:
                raise ChatFlowError(404, "Resume document not found.")
            selected_job = self.catalog.get_document(owner_id, request.job_id)
            if not selected_job or selected_job.document_type != DocumentType.JOB:
                raise ChatFlowError(404, "Job document not found.")
            selected_stored = self.state.get_analysis(
                owner_id, request.resume_id, request.job_id
            )
            if (
                not request.analysis.generation_id
                or request.analysis.resume_id != request.resume_id
                or request.analysis.job_id != request.job_id
                or selected_stored is None
                or dict(selected_stored.payload) != analysis_payload
            ):
                raise ChatFlowError(409, _ANALYSIS_MISMATCH_DETAIL)
            selected_resume_version: DocumentVersionSnapshot = (
                selected_stored.resume_version_id,
                selected_stored.resume_revision,
            )
            selected_job_version: DocumentVersionSnapshot = (
                selected_stored.job_version_id,
                selected_stored.job_revision,
            )
            if not (
                _unchanged(
                    self.catalog, self.state, owner_id, resume, selected_resume_version
                )
                and _unchanged(
                    self.catalog, self.state, owner_id, selected_job, selected_job_version
                )
            ):
                raise ChatFlowError(409, _ANALYSIS_MISMATCH_DETAIL)

            all_jobs = ordered_jobs(self.catalog.list_documents(owner_id))
            reference_ordinals = parse_job_reference_ordinals(request.question)
            if len(reference_ordinals) > 1:
                labels = ", ".join(f"Job #{ordinal}" for ordinal in reference_ordinals)
                return _guidance_response(
                    f"This question references multiple jobs ({labels}). Ask about one "
                    "job at a time by naming a single label such as Job #1, or select "
                    "one job before asking."
                )
            target_job = selected_job
            target_ordinal: int | None = None
            if reference_ordinals:
                ordinal = reference_ordinals[0]
                if ordinal < 1 or ordinal > len(all_jobs):
                    available = ", ".join(
                        format_job_label(index, job)
                        for index, job in enumerate(all_jobs, start=1)
                    )
                    return _guidance_response(
                        f"Job #{ordinal} is not available. Your job descriptions are "
                        f"labeled {available}. Check the label or upload the job "
                        "description you mean."
                    )
                target_job = all_jobs[ordinal - 1]
                target_ordinal = ordinal
            else:
                other_jobs = [
                    job for job in all_jobs if job.id != selected_job.id
                ]
                question_folded = request.question.casefold()
                named_other_job = any(
                    job.filename.casefold() in question_folded
                    for job in other_jobs
                    if job.filename
                )
                asks_to_switch_jobs = bool(
                    _OTHER_JOB_SWITCH_PATTERN.search(request.question)
                )
                if other_jobs and (named_other_job or asks_to_switch_jobs):
                    return _guidance_response(
                        f"This analysis is bound to {selected_job.filename}. To compare "
                        "another uploaded job description, select it and run a new "
                        "analysis first; I will not switch documents implicitly."
                    )
                target_ordinal = next(
                    (
                        index
                        for index, job in enumerate(all_jobs, start=1)
                        if job.id == selected_job.id
                    ),
                    None,
                )

            if target_job.id == selected_job.id:
                target_analysis = request.analysis
                target_payload = analysis_payload
                target_resume_version = selected_resume_version
                target_job_version = selected_job_version
            else:
                target_stored = self.state.get_analysis(
                    owner_id, request.resume_id, target_job.id
                )
                label = (
                    format_job_label(target_ordinal, target_job)
                    if target_ordinal is not None
                    else target_job.filename
                )
                if target_stored is None:
                    return _guidance_response(
                        f"{label} has not been analyzed with the selected resume yet. "
                        "Select it and run a new analysis, then ask your question again."
                    )
                try:
                    target_analysis = AnalysisResponse.model_validate(
                        target_stored.payload
                    )
                except ValidationError:
                    raise ChatFlowError(
                        409,
                        f"The stored analysis for Job #{target_ordinal} is invalid. "
                        "Select it and run a new analysis.",
                    ) from None
                if (
                    target_analysis.resume_id != request.resume_id
                    or target_analysis.job_id != target_job.id
                    or not target_analysis.generation_id
                ):
                    raise ChatFlowError(
                        409,
                        f"The stored analysis for Job #{target_ordinal} does not match "
                        "the selected documents. Select it and run a new analysis.",
                    )
                target_payload = dict(target_stored.payload)
                target_resume_version = (
                    target_stored.resume_version_id,
                    target_stored.resume_revision,
                )
                target_job_version = (
                    target_stored.job_version_id,
                    target_stored.job_revision,
                )
                if not (
                    _unchanged(
                        self.catalog, self.state, owner_id, resume, target_resume_version
                    )
                    and _unchanged(
                        self.catalog,
                        self.state,
                        owner_id,
                        target_job,
                        target_job_version,
                    )
                ):
                    raise ChatFlowError(
                        409,
                        f"The stored analysis for Job #{target_ordinal} is stale because "
                        "a document changed. Select it and run a new analysis.",
                    )

        effective_request = request.model_copy(
            update={"job_id": target_job.id, "analysis": target_analysis}
        )
        retrieval = self.retriever.retrieve(
            effective_request.question,
            owner_id=owner_id,
            documents=(resume, target_job),
            top_k=3,
        )
        chunks, source_search = augment_retrieval(
            effective_request.question,
            target_analysis,
            resume,
            target_job,
            retrieval.chunks,
            per_document_limit=3,
        )
        documents_by_id = {resume.id: resume, target_job.id: target_job}
        result = [
            (documents_by_id[chunk.document_id], chunk) for chunk in chunks
        ]
        evidence = [
            Evidence(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                filename=document.filename,
                page_number=chunk.page_number,
                section=chunk.section,
                section_type=chunk.section_type,
                quote=chunk.text,
                source=(
                    f"{document.document_type.value}: {document.filename[:255]}"
                    f"{'...' if len(document.filename) > 255 else ''} "
                    f"({f'page {chunk.page_number}' if chunk.page_number else 'document'}"
                    f"{f', section {chunk.section}' if chunk.section else ''}, chunk {chunk.id})"
                ),
            )
            for document, chunk in result
        ]
        # The summary must describe the final, focus-filtered and augmented evidence,
        # not the retriever's pre-filter candidate set.
        summary = finalize_retrieval_summary(
            retrieval.summary, final_evidence_count=len(evidence)
        )
        cited_chunk_ids: list[str] = []
        if summary is not None and summary.insufficient_evidence:
            answer = INSUFFICIENT_EVIDENCE_ANSWER
        elif summary is not None and summary.relevance_status == "uncertain":
            answer = UNCERTAIN_RELEVANCE_ANSWER
        elif isinstance(self.provider, MockProvider):
            answer = preview_answer(target_analysis)
        elif not evidence:
            answer = (
                "No relevant excerpts were found in the selected documents. "
                "This lexical search may miss evidence; missing matches do not prove a skill is absent."
                if target_analysis.mode == "mock"
                else INSUFFICIENT_EVIDENCE_ANSWER
            )
        else:
            try:
                generated = self.chat_service.answer(
                    effective_request, resume, target_job, evidence, source_search
                )
                answer = generated.text
                cited_chunk_ids = list(generated.cited_chunk_ids)
            except ProviderError:
                logger.error("Chat provider failed.")
                raise ChatFlowError(
                    502,
                    "Chat provider failed. Check the provider configuration and retry.",
                ) from None
            except ChatOutputError:
                logger.error("Chat provider returned invalid structured output.")
                raise ChatFlowError(
                    502, "Chat provider returned invalid output."
                ) from None
        with self.state.lock:
            current_selected = self.state.get_analysis(
                owner_id, request.resume_id, request.job_id
            )
            if (
                not _unchanged(
                    self.catalog, self.state, owner_id, resume, selected_resume_version
                )
                or not _unchanged(
                    self.catalog,
                    self.state,
                    owner_id,
                    selected_job,
                    selected_job_version,
                )
                or current_selected is None
                or dict(current_selected.payload) != analysis_payload
            ):
                raise ChatFlowError(409, _CHANGED_DURING_CHAT_DETAIL)
            if target_job.id != selected_job.id:
                current_target = self.state.get_analysis(
                    owner_id, request.resume_id, target_job.id
                )
                if (
                    not _unchanged(
                        self.catalog,
                        self.state,
                        owner_id,
                        resume,
                        target_resume_version,
                    )
                    or not _unchanged(
                        self.catalog,
                        self.state,
                        owner_id,
                        target_job,
                        target_job_version,
                    )
                    or current_target is None
                    or dict(current_target.payload) != target_payload
                ):
                    raise ChatFlowError(409, _CHANGED_DURING_CHAT_DETAIL)
        return ChatResponse(
            answer=answer,
            evidence=evidence,
            retrieval=summary,
            cited_chunk_ids=cited_chunk_ids,
        )
