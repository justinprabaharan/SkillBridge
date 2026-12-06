import logging
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import ContextManager, cast
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .analysis import AnalysisOutputError, analyze_documents
from .catalog import DocumentCatalog, PostgreSQLDocumentCatalog, build_document_catalog
from .chat import ChatOutputError, ChatService
from .config import get_settings
from .embedding_service import (
    EmbeddingInputError,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
    build_embedding_orchestrator,
)
from .identity import get_current_owner_id
from .ingestion import ChunkingConfig, DocumentValidationError, chunk_text, extract_document
from .models import (
    AnalysisResponse,
    Chunk,
    ChatRequest,
    ChatResponse,
    DocumentUploadResponse,
    DevelopmentSuggestion,
    Document,
    DocumentType,
    Evidence,
    EvidenceReference,
    IndexingStatus,
    ModelAnalysis,
    RequirementAssessment,
)
from .providers import (
    MockProvider,
    ProviderError,
    build_provider,
)
from .persistence import (
    EmbeddingOperationInProgressError,
    EmbeddingPersistenceService,
    PostgreSQLPersistenceRepository,
    content_fingerprint,
)
from .preview import lexical_preview, preview_answer
from .retrieval import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    UNCERTAIN_RELEVANCE_ANSWER,
    HybridRetriever,
    LexicalRetriever,
    RetrievalUnavailableError,
    Retriever,
    VectorCatalog,
)

logger = logging.getLogger(__name__)

_ANALYSIS_SCHEMA_FIELDS = set().union(
    ModelAnalysis.model_fields,
    RequirementAssessment.model_fields,
    EvidenceReference.model_fields,
    DevelopmentSuggestion.model_fields,
    {"source_document_id"},
)


def _log_analysis_output_error(exc: AnalysisOutputError) -> None:
    # Never log messages, inputs, or tracebacks: they may contain model or resume content.
    cause = exc.__cause__
    diagnostics = exc.diagnostics
    diagnostic_details = (
        {
            "stop_reason": diagnostics.stop_reason,
            "output_tokens": diagnostics.output_tokens,
            "response_characters": diagnostics.response_characters,
            "content_block_types": diagnostics.content_block_types,
            "json_error_category": diagnostics.json_error_category,
            "expected_top_level_keys": diagnostics.expected_top_level_keys,
            "actual_top_level_keys": diagnostics.actual_top_level_keys,
        }
        if diagnostics is not None
        else {}
    )
    if isinstance(cause, ValidationError):
        errors = [
            {
                "loc": ".".join(
                    str(part) if isinstance(part, int) or part in _ANALYSIS_SCHEMA_FIELDS else "<other>"
                    for part in error["loc"]
                ),
                "type": error["type"],
            }
            for error in cause.errors(include_input=False, include_context=False, include_url=False)
        ]
        logger.error(
            "Analysis output validation failed: errors=%s diagnostics=%s",
            errors,
            diagnostic_details,
        )
    else:
        logger.error(
            "Analysis output failed: stage=analysis_output_processing cause=%s diagnostics=%s",
            type(cause).__name__ if cause is not None else "None",
            diagnostic_details,
        )

settings = get_settings()
provider = build_provider(settings)

AnalysisKey = tuple[str, str, str]
DocumentVersionSnapshot = tuple[str, int]


class ApplicationState:
    def __init__(self) -> None:
        self.analyses: dict[AnalysisKey, dict[str, object]] = {}
        self.document_versions: dict[str, int] = {}
        self.analysis_versions: dict[
            AnalysisKey, tuple[DocumentVersionSnapshot, DocumentVersionSnapshot]
        ] = {}
        self.lock: ContextManager[object] = RLock()

    def clear(self) -> None:
        self.analyses.clear()
        self.document_versions.clear()
        self.analysis_versions.clear()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    state = ApplicationState()
    app.state.runtime = state
    app.state.embedder = None
    app.state.indexer = None
    catalog: DocumentCatalog | None = None
    try:
        catalog = await run_in_threadpool(build_document_catalog, settings)
        app.state.catalog = catalog
        if settings.retrieval_mode == "hybrid":
            if not isinstance(catalog, PostgreSQLDocumentCatalog):
                raise RuntimeError("Hybrid retrieval requires the PostgreSQL catalog.")
            embedder = build_embedding_orchestrator(settings)
            app.state.embedder = embedder
            app.state.indexer = EmbeddingPersistenceService(
                embedder, PostgreSQLPersistenceRepository(catalog.engine)
            )
        yield
    finally:
        try:
            if catalog is not None:
                await run_in_threadpool(catalog.close)
        finally:
            state.clear()
            if hasattr(app.state, "catalog"):
                del app.state.catalog
            del app.state.runtime
            del app.state.embedder
            del app.state.indexer


router = APIRouter()


def _storage_unavailable(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Document storage failed: %s", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Document storage is unavailable."})


def _retrieval_unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Retrieval is unavailable."})


def get_catalog(request: Request) -> DocumentCatalog:
    return request.app.state.catalog


def get_retriever(
    request: Request, catalog: DocumentCatalog = Depends(get_catalog)
) -> Retriever:
    embedder: EmbeddingOrchestrationService | None = request.app.state.embedder
    if embedder is None:
        return LexicalRetriever(catalog)
    return HybridRetriever(cast(VectorCatalog, catalog), embedder)


def get_indexer(request: Request) -> EmbeddingPersistenceService | None:
    return request.app.state.indexer


def get_chat_service() -> ChatService:
    return ChatService(provider)


def get_application_state(request: Request) -> ApplicationState:
    return request.app.state.runtime


def _document_version_snapshot(
    catalog: DocumentCatalog,
    state: ApplicationState,
    owner_id: str,
    document: Document,
) -> DocumentVersionSnapshot | None:
    version_id = catalog.get_document_version(owner_id, document.id)
    if version_id is None:
        return None
    return version_id, state.document_versions.get(document.id, 0)


def _unchanged(
    catalog: DocumentCatalog,
    state: ApplicationState,
    owner_id: str,
    document: Document,
    version: DocumentVersionSnapshot,
) -> bool:
    return (
        catalog.get_document_version(owner_id, document.id) == version[0]
        and state.document_versions.get(document.id, 0) == version[1]
    )


def _invalidate_analyses_for_document(
    state: ApplicationState, owner_id: str, document_id: str
) -> None:
    state.document_versions[document_id] = (
        state.document_versions.get(document_id, 0) + 1
    )
    for key in list(state.analyses):
        if key[0] == owner_id and document_id in key[1:]:
            del state.analyses[key]
            state.analysis_versions.pop(key, None)


def _validate_upload(upload: UploadFile, data: bytes) -> None:
    filename = (upload.filename or "").replace("\\", "/")
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".docx", ".txt"}:
        raise HTTPException(status_code=415, detail="Only PDF, DOCX, and TXT files are supported.")
    if len(data) > settings.max_upload_size_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the configured size limit.")
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")


def _extract_and_chunk(
    upload_filename: str,
    data: bytes,
    document_id: str,
    document_type: DocumentType,
    owner_id: str,
    filename: str,
    config: ChunkingConfig,
    *,
    max_pdf_pages: int,
    max_docx_expanded_size_bytes: int,
    max_docx_entry_size_bytes: int,
    max_docx_archive_entries: int,
    max_extracted_text_chars: int,
) -> list[Chunk]:
    extracted = extract_document(
        upload_filename,
        data,
        max_pdf_pages=max_pdf_pages,
        max_docx_expanded_size_bytes=max_docx_expanded_size_bytes,
        max_docx_entry_size_bytes=max_docx_entry_size_bytes,
        max_docx_archive_entries=max_docx_archive_entries,
        max_extracted_text_chars=max_extracted_text_chars,
    )
    return chunk_text(
        extracted,
        document_id,
        document_type,
        owner_id=owner_id,
        filename=filename,
        config=config,
    )


async def _ingest(
    upload: UploadFile,
    document_type: DocumentType,
    owner_id: str,
    catalog: DocumentCatalog,
    state: ApplicationState,
    replaces_document_id: str | None = None,
    indexer: EmbeddingPersistenceService | None = None,
) -> DocumentUploadResponse:
    replaced_document = (
        await run_in_threadpool(catalog.get_document, owner_id, replaces_document_id)
        if replaces_document_id
        else None
    )
    if replaces_document_id and (
        not replaced_document or replaced_document.document_type != document_type
    ):
        raise HTTPException(status_code=404, detail="Replacement document not found.")

    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    data = await upload.read(max_bytes + 1)
    _validate_upload(upload, data)
    document_id = str(uuid4())
    filename = Path((upload.filename or "unnamed").replace("\\", "/")).name or "unnamed"
    try:
        document_chunks = await run_in_threadpool(
            _extract_and_chunk,
            upload.filename or "",
            data,
            document_id,
            document_type,
            owner_id,
            filename,
            ChunkingConfig(
                target_size=settings.chunk_target_size,
                overlap=settings.chunk_overlap,
                max_size=settings.chunk_max_size,
                min_size=settings.chunk_min_size,
                max_characters=settings.chunk_max_characters,
                chunker_version=settings.chunker_version,
            ),
            max_pdf_pages=settings.max_pdf_pages,
            max_docx_expanded_size_bytes=settings.max_docx_expanded_size_bytes,
            max_docx_entry_size_bytes=settings.max_docx_entry_size_bytes,
            max_docx_archive_entries=settings.max_docx_archive_entries,
            max_extracted_text_chars=settings.max_extracted_text_chars,
        )
    except DocumentValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not document_chunks:
        raise HTTPException(status_code=422, detail="No readable text was found in the document.")
    document = Document(
        id=document_id,
        owner_id=owner_id,
        filename=filename,
        document_type=document_type,
        content_type=upload.content_type or "application/octet-stream",
        created_at=datetime.now(timezone.utc),
        chunks=document_chunks,
    )
    await run_in_threadpool(
        _commit_upload,
        catalog,
        state,
        document,
        content_fingerprint(data),
        replaced_document,
    )
    indexing = (
        await run_in_threadpool(_index_document, catalog, indexer, document)
        if indexer is not None
        else IndexingStatus(
            status="not_requested",
            expected_chunks=len(document.chunks),
            indexed_chunks=0,
            retryable=False,
        )
    )
    return DocumentUploadResponse(
        id=document.id,
        owner_id=owner_id,
        filename=document.filename,
        document_type=document.document_type,
        content_type=document.content_type,
        created_at=document.created_at,
        chunks=document.chunks,
        indexing=indexing,
    )


def _index_document(
    catalog: DocumentCatalog,
    indexer: EmbeddingPersistenceService,
    document: Document,
) -> IndexingStatus:
    version_id = catalog.get_document_version(document.owner_id, document.id)
    if version_id is None:
        return IndexingStatus(
            status="failed",
            expected_chunks=len(document.chunks),
            indexed_chunks=0,
            retryable=False,
        )
    try:
        indexer.process_embeddings(document.owner_id, version_id, document.chunks)
    except EmbeddingOperationInProgressError:
        logger.info(
            "Document embedding is already running; the upload is not blocked.",
            extra={"document_id": document.id},
        )
    except (EmbeddingOperationError, EmbeddingInputError):
        logger.error(
            "Document embedding failed; vector retrieval is degraded for the document.",
            extra={"document_id": document.id},
        )
    return indexer.indexing_status(
        document.owner_id,
        version_id,
        len(document.chunks),
    )


def _commit_upload(
    catalog: DocumentCatalog,
    state: ApplicationState,
    document: Document,
    fingerprint: str,
    replaced_document: Document | None,
) -> None:
    with state.lock:
        if replaced_document is not None and (
            catalog.get_document(document.owner_id, replaced_document.id) is None
        ):
            raise HTTPException(status_code=404, detail="Replacement document not found.")
        catalog.save_document(document, fingerprint)
        state.document_versions[document.id] = 0
        if replaced_document is not None:
            _invalidate_analyses_for_document(
                state, document.owner_id, replaced_document.id
            )


@router.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}


@router.get("/api/ready")
def readiness(catalog: DocumentCatalog = Depends(get_catalog)) -> JSONResponse:
    try:
        if catalog.check_ready():
            return JSONResponse(
                content={"status": "ready", "environment": settings.environment}
            )
    except SQLAlchemyError as exc:
        logger.warning(
            "Document storage readiness check failed: %s", type(exc).__name__
        )
    return JSONResponse(
        status_code=503,
        content={"detail": "Document storage is unavailable."},
    )


@router.post("/api/documents/resume", response_model=DocumentUploadResponse)
async def upload_resume(
    file: UploadFile = File(...),
    replaces_document_id: str | None = Form(default=None),
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    state: ApplicationState = Depends(get_application_state),
    indexer: EmbeddingPersistenceService | None = Depends(get_indexer),
) -> DocumentUploadResponse:
    return await _ingest(
        file, DocumentType.RESUME, owner_id, catalog, state, replaces_document_id, indexer
    )


@router.post("/api/documents/jobs", response_model=DocumentUploadResponse)
async def upload_job(
    file: UploadFile = File(...),
    replaces_document_id: str | None = Form(default=None),
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    state: ApplicationState = Depends(get_application_state),
    indexer: EmbeddingPersistenceService | None = Depends(get_indexer),
) -> DocumentUploadResponse:
    return await _ingest(
        file, DocumentType.JOB, owner_id, catalog, state, replaces_document_id, indexer
    )


@router.get(
    "/api/documents/{document_id}/indexing",
    response_model=IndexingStatus,
)
def get_document_indexing_status(
    document_id: str,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    indexer: EmbeddingPersistenceService | None = Depends(get_indexer),
) -> IndexingStatus:
    document = catalog.get_document(owner_id, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if indexer is None:
        return IndexingStatus(
            status="not_requested",
            expected_chunks=len(document.chunks),
            indexed_chunks=0,
            retryable=False,
        )
    version_id = catalog.get_document_version(owner_id, document_id)
    if version_id is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return indexer.indexing_status(owner_id, version_id, len(document.chunks))


@router.post(
    "/api/documents/{document_id}/indexing/retry",
    response_model=IndexingStatus,
)
def retry_document_indexing(
    document_id: str,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    indexer: EmbeddingPersistenceService | None = Depends(get_indexer),
) -> IndexingStatus:
    document = catalog.get_document(owner_id, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if indexer is None:
        raise HTTPException(
            status_code=409,
            detail="Embedding indexing is not enabled.",
        )
    version_id = catalog.get_document_version(owner_id, document_id)
    if version_id is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        indexer.process_embeddings(owner_id, version_id, document.chunks)
    except EmbeddingOperationInProgressError:
        raise HTTPException(
            status_code=409,
            detail="Document indexing is already in progress.",
        ) from None
    except (EmbeddingOperationError, EmbeddingInputError):
        logger.error(
            "Document embedding retry failed.",
            extra={"document_id": document.id},
        )
    return indexer.indexing_status(owner_id, version_id, len(document.chunks))


@router.get("/api/documents", response_model=list[Document])
def list_documents(
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
) -> list[Document]:
    return catalog.list_documents(owner_id)


@router.delete("/api/documents/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    state: ApplicationState = Depends(get_application_state),
) -> None:
    with state.lock:
        if not catalog.delete_document(owner_id, document_id):
            raise HTTPException(status_code=404, detail="Document not found.")
        _invalidate_analyses_for_document(state, owner_id, document_id)
        state.document_versions.pop(document_id, None)


@router.post("/api/analysis/{job_id}", response_model=AnalysisResponse)
def analyze_job(
    job_id: str,
    resume_id: str,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    state: ApplicationState = Depends(get_application_state),
) -> AnalysisResponse:
    with state.lock:
        job = catalog.get_document(owner_id, job_id)
        if not job or job.document_type != DocumentType.JOB:
            raise HTTPException(status_code=404, detail="Job document not found.")
        resume = catalog.get_document(owner_id, resume_id)
        if not resume or resume.document_type != DocumentType.RESUME:
            raise HTTPException(status_code=404, detail="Resume document not found.")
        resume_version = _document_version_snapshot(catalog, state, owner_id, resume)
        job_version = _document_version_snapshot(catalog, state, owner_id, job)
        if resume_version is None or job_version is None:
            raise HTTPException(
                status_code=409,
                detail="Documents changed during analysis. Analyze again.",
            )
    try:
        if isinstance(provider, MockProvider):
            analysis = lexical_preview(resume.chunks, "\n".join(chunk.text for chunk in job.chunks), resume_id, job_id)
        else:
            analysis = analyze_documents(
                provider,
                "\n".join(chunk.text for chunk in resume.chunks),
                "\n".join(chunk.text for chunk in job.chunks),
                resume_id,
                job_id,
                evidence_sources=[chunk.text for chunk in resume.chunks],
                evidence_chunks=resume.chunks,
                evidence_owner_id=owner_id,
                evidence_filename=resume.filename,
                job_filename=job.filename,
            )
    except ProviderError as exc:
        logger.error("Analysis provider failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Analysis provider failed.") from None
    except AnalysisOutputError as exc:
        _log_analysis_output_error(exc)
        raise HTTPException(status_code=502, detail="Analysis provider returned invalid output.") from None
    with state.lock:
        if not (
            _unchanged(catalog, state, owner_id, resume, resume_version)
            and _unchanged(catalog, state, owner_id, job, job_version)
        ):
            raise HTTPException(status_code=409, detail="Documents changed during analysis. Analyze again.")
        analysis = analysis.model_copy(update={"generation_id": str(uuid4())})
        key = (owner_id, resume_id, job_id)
        state.analyses[key] = analysis.model_dump(mode="json")
        state.analysis_versions[key] = (resume_version, job_version)
    return analysis


@router.post("/api/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    retriever: Retriever = Depends(get_retriever),
    chat_service: ChatService = Depends(get_chat_service),
    state: ApplicationState = Depends(get_application_state),
) -> ChatResponse:
    analysis = request.analysis.model_dump(mode="json")
    key = (owner_id, request.resume_id, request.job_id)
    with state.lock:
        resume = catalog.get_document(owner_id, request.resume_id)
        if not resume or resume.document_type != DocumentType.RESUME:
            raise HTTPException(status_code=404, detail="Resume document not found.")
        job = catalog.get_document(owner_id, request.job_id)
        if not job or job.document_type != DocumentType.JOB:
            raise HTTPException(status_code=404, detail="Job document not found.")
        versions = state.analysis_versions.get(key)
        if (
            not request.analysis.generation_id
            or request.analysis.resume_id != request.resume_id
            or request.analysis.job_id != request.job_id
            or state.analyses.get(key) != analysis
            or versions is None
        ):
            raise HTTPException(
                status_code=409,
                detail="Analysis does not match the selected documents. Analyze the selected job again.",
            )
        resume_version, job_version = versions
        if not (
            _unchanged(catalog, state, owner_id, resume, resume_version)
            and _unchanged(catalog, state, owner_id, job, job_version)
        ):
            raise HTTPException(
                status_code=409,
                detail="Analysis does not match the selected documents. Analyze the selected job again.",
            )
        other_jobs = [
            document for document in catalog.list_documents(owner_id)
            if document.document_type == DocumentType.JOB
            and document.id != job.id
        ]
        question_folded = request.question.casefold()
        named_other_job = any(
            document.filename.casefold() in question_folded
            for document in other_jobs
            if document.filename
        )
        asks_to_switch_jobs = bool(re.search(
            r"\b(?:other|another|different|second)\s+"
            r"(?:uploaded\s+)?(?:job|role|description)\b",
            request.question,
            re.IGNORECASE,
        ))
        if other_jobs and (named_other_job or asks_to_switch_jobs):
            return ChatResponse(
                answer=(
                    f"This analysis is bound to {job.filename}. To compare another uploaded "
                    "job description, select it and run a new analysis first; I will not "
                    "switch documents implicitly."
                ),
                evidence=[],
            )
    retrieval = retriever.retrieve(
        request.question, owner_id=owner_id, documents=(resume, job), top_k=3
    )
    documents_by_id = {resume.id: resume, job.id: job}
    result = [(documents_by_id[chunk.document_id], chunk) for chunk in retrieval.chunks]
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
    cited_chunk_ids: list[str] = []
    if retrieval.summary is not None and retrieval.summary.insufficient_evidence:
        answer = INSUFFICIENT_EVIDENCE_ANSWER
    elif (
        retrieval.summary is not None
        and retrieval.summary.relevance_status == "uncertain"
    ):
        answer = UNCERTAIN_RELEVANCE_ANSWER
    elif isinstance(provider, MockProvider):
        answer = preview_answer(request.analysis)
    elif not evidence and request.analysis.mode == "mock":
        answer = (
            "No relevant excerpts were found in the selected documents. "
            "This lexical search may miss evidence; missing matches do not prove a skill is absent."
        )
    else:
        try:
            generated = chat_service.answer(request, resume, job, evidence)
            answer = generated.text
            cited_chunk_ids = list(generated.cited_chunk_ids)
        except ProviderError:
            logger.error("Chat provider failed.")
            raise HTTPException(status_code=502, detail="Chat provider failed. Check the provider configuration and retry.") from None
        except ChatOutputError:
            logger.error("Chat provider returned invalid structured output.")
            raise HTTPException(
                status_code=502,
                detail="Chat provider returned invalid output.",
            ) from None
    with state.lock:
        if (
            not _unchanged(catalog, state, owner_id, resume, resume_version)
            or not _unchanged(catalog, state, owner_id, job, job_version)
            or state.analyses.get(key) != analysis
        ):
            raise HTTPException(status_code=409, detail="Documents or analysis changed during chat. Analyze the selected job again.")
    return ChatResponse(
        answer=answer,
        evidence=evidence,
        retrieval=retrieval.summary,
        cited_chunk_ids=cited_chunk_ids,
    )


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_exception_handler(SQLAlchemyError, _storage_unavailable)
    application.add_exception_handler(RetrievalUnavailableError, _retrieval_unavailable)
    application.include_router(router)
    return application


app = create_app()
