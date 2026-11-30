import re
import zipfile
from io import BytesIO
from pathlib import Path

from .models import Chunk, DocumentType

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}


class DocumentValidationError(ValueError):
    """A supported upload is empty, malformed, or cannot be safely extracted."""


def extract_text(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError("Only PDF, DOCX, and TXT files are supported.")
    if not data:
        raise DocumentValidationError("Uploaded file is empty.")
    if extension == ".txt":
        try:
            return [(None, data.decode("utf-8-sig", errors="strict"))]
        except UnicodeDecodeError as exc:
            raise DocumentValidationError("TXT files must contain valid UTF-8 text.") from exc
    if extension == ".pdf":
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError("PDF support is not installed.") from exc
        if b"%PDF-" not in data[:1024]:
            raise DocumentValidationError("File content does not match PDF format.")
        try:
            with fitz.open(stream=data, filetype="pdf") as pdf:
                if pdf.needs_pass:
                    raise DocumentValidationError("Encrypted PDF files are not supported.")
                if not pdf.page_count:
                    raise DocumentValidationError("PDF contains no pages.")
                return [(page.number + 1, page.get_text()) for page in pdf]
        except DocumentValidationError:
            raise
        except (RuntimeError, ValueError) as exc:
            raise DocumentValidationError("Invalid or malformed PDF file.") from exc
    try:
        from docx import Document as DocxDocument
        from docx.opc.exceptions import PackageNotFoundError
        from lxml.etree import XMLSyntaxError
    except ImportError as exc:
        raise RuntimeError("DOCX support is not installed.") from exc
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = set(archive.namelist())
            if not {"[Content_Types].xml", "word/document.xml"}.issubset(names):
                raise DocumentValidationError("File content does not match DOCX format.")
            if any(info.flag_bits & 0x1 for info in archive.infolist()):
                raise DocumentValidationError("Encrypted DOCX files are not supported.")
        document = DocxDocument(BytesIO(data))
    except DocumentValidationError:
        raise
    except (
        KeyError,
        PackageNotFoundError,
        RuntimeError,
        ValueError,
        XMLSyntaxError,
        zipfile.BadZipFile,
    ) as exc:
        raise DocumentValidationError("Invalid or malformed DOCX file.") from exc
    return [(None, "\n".join(paragraph.text for paragraph in document.paragraphs))]


def normalize_text(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("\x00", "")).strip()


def chunk_text(
    pages: list[tuple[int | None, str]],
    document_id: str,
    document_type: DocumentType,
    *,
    owner_id: str,
    chunk_size: int = 900,
    overlap: int = 120,
) -> list[Chunk]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and overlap must be smaller than chunk_size.")
    chunks: list[Chunk] = []
    for page_number, raw_text in pages:
        text = normalize_text(raw_text)
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(
                    Chunk(
                        id=f"{document_id}-{len(chunks) + 1}",
                        document_id=document_id,
                        owner_id=owner_id,
                        document_type=document_type,
                        text=chunk,
                        page_number=page_number,
                    )
                )
            if end == len(text):
                break
            start = end - overlap
    return chunks
