import logging
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from .analysis import AnalysisOutputError, analyze_documents
from .config import get_settings
from .identity import get_current_owner_id
from .ingestion import DocumentValidationError, chunk_text, extract_text
from .models import (
    AnalysisResponse,
    ChatRequest,
    ChatResponse,
    Document,
    DocumentType,
    Evidence,
)
from .providers import ProviderError, build_provider
from .store import ChunkStore

logger = logging.getLogger(__name__)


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
            {"loc": ".".join(str(part) for part in error["loc"]), "type": error["type"]}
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
app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

documents: dict[str, Document] = {}
chunks = ChunkStore()


def _validate_upload(upload: UploadFile, data: bytes) -> None:
    filename = (upload.filename or "").replace("\\", "/")
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".docx", ".txt"}:
        raise HTTPException(status_code=415, detail="Only PDF, DOCX, and TXT files are supported.")
    if len(data) > settings.max_upload_size_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the configured size limit.")
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")


async def _ingest(upload: UploadFile, document_type: DocumentType, owner_id: str) -> Document:
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    data = await upload.read(max_bytes + 1)
    _validate_upload(upload, data)
    document_id = str(uuid4())
    try:
        pages = extract_text(
            upload.filename or "",
            data,
            max_pdf_pages=settings.max_pdf_pages,
            max_docx_expanded_size_bytes=settings.max_docx_expanded_size_bytes,
            max_docx_entry_size_bytes=settings.max_docx_entry_size_bytes,
            max_docx_archive_entries=settings.max_docx_archive_entries,
            max_extracted_text_chars=settings.max_extracted_text_chars,
        )
        document_chunks = chunk_text(pages, document_id, document_type, owner_id=owner_id)
    except DocumentValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not document_chunks:
        raise HTTPException(status_code=422, detail="No readable text was found in the document.")
    document = Document(
        id=document_id,
        owner_id=owner_id,
        filename=Path((upload.filename or "unnamed").replace("\\", "/")).name or "unnamed",
        document_type=document_type,
        content_type=upload.content_type or "application/octet-stream",
        created_at=datetime.now(timezone.utc),
        chunks=document_chunks,
    )
    documents[document_id] = document
    chunks.add(document_chunks)
    return document


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}


@app.post("/api/documents/resume", response_model=Document)
async def upload_resume(
    file: UploadFile = File(...),
    owner_id: str = Depends(get_current_owner_id),
) -> Document:
    return await _ingest(file, DocumentType.RESUME, owner_id)


@app.post("/api/documents/jobs", response_model=Document)
async def upload_job(
    file: UploadFile = File(...),
    owner_id: str = Depends(get_current_owner_id),
) -> Document:
    return await _ingest(file, DocumentType.JOB, owner_id)


@app.get("/api/documents", response_model=list[Document])
def list_documents(owner_id: str = Depends(get_current_owner_id)) -> list[Document]:
    return [document for document in documents.values() if document.owner_id == owner_id]


@app.delete("/api/documents/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    owner_id: str = Depends(get_current_owner_id),
) -> None:
    document = documents.get(document_id)
    if not document or document.owner_id != owner_id:
        raise HTTPException(status_code=404, detail="Document not found.")
    del documents[document_id]
    chunks.delete_document(document_id, owner_id)


@app.post("/api/analysis/{job_id}", response_model=AnalysisResponse)
def analyze_job(
    job_id: str,
    resume_id: str,
    owner_id: str = Depends(get_current_owner_id),
) -> AnalysisResponse:
    job = documents.get(job_id)
    if not job or job.owner_id != owner_id or job.document_type != DocumentType.JOB:
        raise HTTPException(status_code=404, detail="Job document not found.")
    resume = documents.get(resume_id)
    if not resume or resume.owner_id != owner_id or resume.document_type != DocumentType.RESUME:
        raise HTTPException(status_code=404, detail="Resume document not found.")
    try:
        return analyze_documents(
            provider,
            "\n".join(chunk.text for chunk in resume.chunks),
            "\n".join(chunk.text for chunk in job.chunks),
            resume_id,
            job_id,
            evidence_sources=[chunk.text for chunk in resume.chunks],
            evidence_chunks=resume.chunks,
            evidence_owner_id=owner_id,
        )
    except ProviderError as exc:
        logger.error("Analysis provider failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Analysis provider failed.") from None
    except AnalysisOutputError as exc:
        _log_analysis_output_error(exc)
        raise HTTPException(status_code=502, detail="Analysis provider returned invalid output.") from None


@app.post("/api/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    owner_id: str = Depends(get_current_owner_id),
) -> ChatResponse:
    resume = documents.get(request.resume_id)
    if not resume or resume.owner_id != owner_id or resume.document_type != DocumentType.RESUME:
        raise HTTPException(status_code=404, detail="Resume document not found.")
    if request.job_id is not None:
        job = documents.get(request.job_id)
        if not job or job.owner_id != owner_id or job.document_type != DocumentType.JOB:
            raise HTTPException(status_code=404, detail="Job document not found.")
    result = chunks.search(
        request.question,
        document_type=DocumentType.RESUME,
        owner_id=owner_id,
        document_id=request.resume_id,
    )
    evidence = [
        Evidence(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            quote=chunk.text[:300],
            source=f"{chunk.document_type.value}:{chunk.page_number or 'document'}",
        )
        for chunk in result
    ]
    if not evidence:
        return ChatResponse(answer="I could not find supporting resume evidence for that question.", evidence=[])
    return ChatResponse(
        answer="I found the following resume evidence. Configure an LLM provider to generate a grounded answer.",
        evidence=evidence,
    )
