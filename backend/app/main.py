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
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .analysis import AnalysisOutputError, analyze_documents
from .analysis_state import (
    AnalysisStateConflict,
    AnalysisStateRepository,
    InMemoryAnalysisState,
    PostgreSQLAnalysisState,
    StoredAnalysis,
)
from .auth import build_oidc_verifier
from .catalog import DocumentCatalog, PostgreSQLDocumentCatalog, build_document_catalog
from .chat import ChatOutputError, ChatService
from .completeness import augment_retrieval
from .config import get_settings, validate_production_settings
from .embedding_service import (
    EmbeddingInputError,
    EmbeddingOperationError,
    EmbeddingOrchestrationService,
    build_embedding_orchestrator,
)
from .identity import get_current_owner_id, get_optional_identity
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
from .ratelimit import (
    RateLimiter,
    RateLimiterUnavailable,
    RedisRateLimiter,
    build_rate_limiter,
)
from .retrieval import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    UNCERTAIN_RELEVANCE_ANSWER,
    HybridRetriever,
    LexicalRetriever,
    RetrievalUnavailableError,
    Retriever,
    VectorCatalog,
    finalize_retrieval_summary,
)
from .security import (
    SECURITY_HEADERS,
    RequestSizeLimitMiddleware,
    install_sensitive_data_filter,
    resolve_client_ip,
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
    """Facade over the analysis repository.

    Memory mode exposes the backing dictionaries directly so existing local
    behaviour (and tests) keep working; PostgreSQL mode keeps them empty and uses
    the transactional repository instead.
    """

    def __init__(self, repository: AnalysisStateRepository | None = None) -> None:
        self.repository = repository or InMemoryAnalysisState()
        self.analyses: dict[AnalysisKey, dict[str, object]] = getattr(
            self.repository, "analyses", {}
        )
        self.document_versions: dict[str, int] = getattr(
            self.repository, "document_versions", {}
        )
        self.analysis_versions: dict[
            AnalysisKey, tuple[DocumentVersionSnapshot, DocumentVersionSnapshot]
        ] = getattr(self.repository, "analysis_versions", {})
        self.lock: ContextManager[object] = RLock()

    def save_analysis(
        self,
        owner_id: str,
        resume_id: str,
        job_id: str,
        payload: dict[str, object],
        resume_snapshot: DocumentVersionSnapshot,
        job_snapshot: DocumentVersionSnapshot,
    ) -> None:
        self.repository.save(
            owner_id, resume_id, job_id, payload, resume_snapshot, job_snapshot
        )

    def get_analysis(
        self, owner_id: str, resume_id: str, job_id: str
    ) -> StoredAnalysis | None:
        return self.repository.get(owner_id, resume_id, job_id)

    def register_document(self, owner_id: str, document_id: str) -> int:
        return self.repository.register_document(owner_id, document_id)

    def invalidate_document(self, owner_id: str, document_id: str) -> int:
        return self.repository.invalidate_document(owner_id, document_id)

    def document_revision(self, owner_id: str, document_id: str) -> int:
        return self.repository.document_revision(owner_id, document_id)

    def clear(self) -> None:
        self.repository.clear()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    app.state.embedder = None
    app.state.indexer = None
    app.state.rate_limiter = None
    app.state.oidc_verifier = None
    app.state.redis_client = None
    install_sensitive_data_filter()
    catalog: DocumentCatalog | None = None
    limiter: RateLimiter | None = None
    verifier = None
    state: ApplicationState | None = None
    try:
        catalog = await run_in_threadpool(build_document_catalog, settings)
        app.state.catalog = catalog
        if settings.is_production and not await run_in_threadpool(
            catalog.check_ready
        ):
            raise RuntimeError(
                "The database is unavailable; refusing to start in production."
            )
        repository: AnalysisStateRepository = (
            PostgreSQLAnalysisState(catalog.engine)
            if isinstance(catalog, PostgreSQLDocumentCatalog)
            else InMemoryAnalysisState()
        )
        state = ApplicationState(repository)
        app.state.runtime = state
        verifier = build_oidc_verifier(settings)
        app.state.oidc_verifier = verifier
        limiter = build_rate_limiter(settings)
        app.state.rate_limiter = limiter
        if isinstance(limiter, RedisRateLimiter):
            app.state.redis_client = limiter.client
            if settings.is_production and not limiter.ping():
                raise RuntimeError("Redis is unavailable; refusing to start in production.")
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
            if limiter is not None:
                limiter.close()
            if verifier is not None:
                verifier.close()
            if catalog is not None:
                await run_in_threadpool(catalog.close)
        finally:
            if state is not None:
                state.clear()
            for attribute in (
                "catalog",
                "runtime",
                "embedder",
                "indexer",
                "rate_limiter",
                "oidc_verifier",
                "redis_client",
            ):
                if hasattr(app.state, attribute):
                    delattr(app.state, attribute)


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


def get_rate_limiter(request: Request) -> RateLimiter | None:
    return getattr(request.app.state, "rate_limiter", None)


def _rate_limit_subject(request: Request, identity: object | None) -> str:
    subject = getattr(identity, "subject", None)
    if isinstance(subject, str) and subject:
        return f"user:{subject}"
    return f"ip:{resolve_client_ip(request, settings.trusted_proxies)}"


def rate_limit(category: str):
    """Build a category-scoped limiter dependency (per user, or per IP)."""

    def dependency(
        request: Request,
        identity: object | None = Depends(get_optional_identity),
        limiter: RateLimiter | None = Depends(get_rate_limiter),
    ) -> None:
        if limiter is None:
            return
        if getattr(identity, "subject", None) is not None:
            limit = settings.rate_limit_for(category)
            key = f"{category}:{_rate_limit_subject(request, identity)}"
        else:
            # Unauthenticated traffic is limited per client IP instead of per user.
            limit = settings.rate_limit_for("anonymous")
            key = f"anonymous:{category}:{_rate_limit_subject(request, None)}"
        if limit <= 0:
            return
        try:
            retry_after = limiter.retry_after(key, limit)
        except RateLimiterUnavailable:
            logger.error("Rate-limit store is unavailable; failing closed.")
            raise HTTPException(
                status_code=503,
                detail="Rate limiting is unavailable. Retry later.",
                headers={"Retry-After": "30"},
            ) from None
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="Too many requests; retry later.",
                headers={"Retry-After": str(max(1, int(retry_after + 0.999)))},
            )

    return dependency


# Default category for routes that do not specify one.
enforce_rate_limit = rate_limit("default")


def get_chat_service() -> ChatService:
    return ChatService(provider, repair_enabled=settings.llm_repair_enabled)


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
    return version_id, state.document_revision(owner_id, document.id)


def _unchanged(
    catalog: DocumentCatalog,
    state: ApplicationState,
    owner_id: str,
    document: Document,
    version: DocumentVersionSnapshot,
) -> bool:
    return (
        catalog.get_document_version(owner_id, document.id) == version[0]
        and state.document_revision(owner_id, document.id) == version[1]
    )


def _invalidate_analyses_for_document(
    state: ApplicationState, owner_id: str, document_id: str
) -> None:
    state.invalidate_document(owner_id, document_id)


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
        state.register_document(document.owner_id, document.id)
        if replaced_document is not None:
            _invalidate_analyses_for_document(
                state, document.owner_id, replaced_document.id
            )


@router.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}


@router.get("/api/ready")
def readiness(
    catalog: DocumentCatalog = Depends(get_catalog),
    limiter: RateLimiter | None = Depends(get_rate_limiter),
) -> JSONResponse:
    try:
        if catalog.check_ready():
            if isinstance(limiter, RedisRateLimiter) and not limiter.ping():
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Rate-limit storage is unavailable."},
                )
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


@router.post(
    "/api/documents/resume",
    response_model=DocumentUploadResponse,
    dependencies=[Depends(rate_limit("upload"))],
)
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


@router.post(
    "/api/documents/jobs",
    response_model=DocumentUploadResponse,
    dependencies=[Depends(rate_limit("upload"))],
)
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
    dependencies=[Depends(rate_limit("upload"))],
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


@router.post(
    "/api/analysis/{job_id}",
    response_model=AnalysisResponse,
    dependencies=[Depends(rate_limit("analysis"))],
)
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
                enable_repair=settings.llm_repair_enabled,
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
        try:
            state.save_analysis(
                owner_id,
                resume_id,
                job_id,
                analysis.model_dump(mode="json"),
                resume_version,
                job_version,
            )
        except AnalysisStateConflict:
            raise HTTPException(
                status_code=409,
                detail="Documents changed during analysis. Analyze again.",
            ) from None
    return analysis


@router.post(
    "/api/chat",
    response_model=ChatResponse,
    dependencies=[Depends(rate_limit("chat"))],
)
def chat(
    request: ChatRequest,
    owner_id: str = Depends(get_current_owner_id),
    catalog: DocumentCatalog = Depends(get_catalog),
    retriever: Retriever = Depends(get_retriever),
    chat_service: ChatService = Depends(get_chat_service),
    state: ApplicationState = Depends(get_application_state),
) -> ChatResponse:
    analysis = request.analysis.model_dump(mode="json")
    with state.lock:
        resume = catalog.get_document(owner_id, request.resume_id)
        if not resume or resume.document_type != DocumentType.RESUME:
            raise HTTPException(status_code=404, detail="Resume document not found.")
        job = catalog.get_document(owner_id, request.job_id)
        if not job or job.document_type != DocumentType.JOB:
            raise HTTPException(status_code=404, detail="Job document not found.")
        stored = state.get_analysis(owner_id, request.resume_id, request.job_id)
        if (
            not request.analysis.generation_id
            or request.analysis.resume_id != request.resume_id
            or request.analysis.job_id != request.job_id
            or stored is None
            or dict(stored.payload) != analysis
        ):
            raise HTTPException(
                status_code=409,
                detail="Analysis does not match the selected documents. Analyze the selected job again.",
            )
        resume_version: DocumentVersionSnapshot = (
            stored.resume_version_id,
            stored.resume_revision,
        )
        job_version: DocumentVersionSnapshot = (
            stored.job_version_id,
            stored.job_revision,
        )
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
    chunks, source_search = augment_retrieval(
        request.question,
        request.analysis,
        resume,
        job,
        retrieval.chunks,
        per_document_limit=3,
    )
    documents_by_id = {resume.id: resume, job.id: job}
    result = [(documents_by_id[chunk.document_id], chunk) for chunk in chunks]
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
    elif isinstance(provider, MockProvider):
        answer = preview_answer(request.analysis)
    elif not evidence:
        answer = (
            "No relevant excerpts were found in the selected documents. "
            "This lexical search may miss evidence; missing matches do not prove a skill is absent."
            if request.analysis.mode == "mock"
            else INSUFFICIENT_EVIDENCE_ANSWER
        )
    else:
        try:
            generated = chat_service.answer(
                request, resume, job, evidence, source_search
            )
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
        current = state.get_analysis(owner_id, request.resume_id, request.job_id)
        if (
            not _unchanged(catalog, state, owner_id, resume, resume_version)
            or not _unchanged(catalog, state, owner_id, job, job_version)
            or current is None
            or dict(current.payload) != analysis
        ):
            raise HTTPException(status_code=409, detail="Documents or analysis changed during chat. Analyze the selected job again.")
    return ChatResponse(
        answer=answer,
        evidence=evidence,
        retrieval=summary,
        cited_chunk_ids=cited_chunk_ids,
    )


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    # Never echo messages, stack traces, tokens or document content.
    logger.error("Unhandled request failure: %s", type(exc).__name__)
    return JSONResponse(
        status_code=500, content={"detail": "An unexpected error occurred."}
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    """Return field locations and error types without echoing request values.

    Pydantic's default error payload includes the offending ``input`` and
    sometimes context, which can contain resume text or other PII when a chat
    analysis payload is malformed.
    """
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    detail = [
        {
            "loc": [
                str(part) if isinstance(part, (str, int)) else "<other>"
                for part in error.get("loc", ())
            ],
            "type": str(error.get("type", "value_error")),
            "msg": str(error.get("msg", "Invalid value.")),
        }
        for error in errors
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


def create_app() -> FastAPI:
    validate_production_settings(settings)
    install_sensitive_data_filter()
    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Development-User"],
        expose_headers=["Retry-After"],
    )

    max_request_bytes = settings.max_request_size_mb * 1024 * 1024
    application.add_middleware(
        RequestSizeLimitMiddleware, max_bytes=max_request_bytes
    )

    @application.middleware("http")
    async def harden_responses(request: Request, call_next):
        declared_length = request.headers.get("content-length")
        if declared_length is not None:
            try:
                length = int(declared_length)
            except ValueError:
                return JSONResponse(
                    status_code=400, content={"detail": "Invalid Content-Length header."}
                )
            if length > max_request_bytes:
                return JSONResponse(
                    status_code=413, content={"detail": "Request is too large."}
                )
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    application.add_exception_handler(SQLAlchemyError, _storage_unavailable)
    application.add_exception_handler(RetrievalUnavailableError, _retrieval_unavailable)
    application.add_exception_handler(RequestValidationError, _validation_error)
    application.add_exception_handler(Exception, _unhandled_error)
    application.include_router(router)
    return application


app = create_app()
