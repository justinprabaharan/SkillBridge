import re
import stat
import zipfile
import zlib
from io import BytesIO
from pathlib import Path, PurePosixPath

from .models import Chunk, DocumentType

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}


class DocumentValidationError(ValueError):
    """A supported upload is empty, malformed, or cannot be safely extracted."""


def _check_text_limit(text: str, max_extracted_text_chars: int) -> None:
    if len(text) > max_extracted_text_chars:
        raise DocumentValidationError(
            f"Extracted text exceeds the configured limit of {max_extracted_text_chars} characters."
        )


def _validate_docx_archive(
    archive: zipfile.ZipFile,
    *,
    max_expanded_size_bytes: int,
    max_entry_size_bytes: int,
    max_entries: int,
) -> None:
    entries = archive.infolist()
    if len(entries) > max_entries:
        raise DocumentValidationError("DOCX archive exceeds the configured entry-count limit.")

    names: set[str] = set()
    expanded_size = 0
    for info in entries:
        name = info.filename
        path_parts = PurePosixPath(name).parts
        raw_parts = name.rstrip("/").split("/")
        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or any(part in {"", ".", ".."} for part in raw_parts)
            or (path_parts and ":" in path_parts[0])
            or name in names
            or stat.S_ISLNK(info.external_attr >> 16)
        ):
            raise DocumentValidationError("DOCX archive contains suspicious entries.")
        names.add(name)

        if info.flag_bits & 0x1:
            raise DocumentValidationError("Encrypted DOCX files are not supported.")
        if info.file_size < 0 or info.compress_size < 0:
            raise DocumentValidationError("DOCX archive contains invalid entry sizes.")
        if info.file_size > max_entry_size_bytes:
            raise DocumentValidationError("DOCX archive contains an entry above the configured size limit.")
        expanded_size += info.file_size
        if expanded_size > max_expanded_size_bytes:
            raise DocumentValidationError("DOCX archive exceeds the configured expanded-size limit.")

    if not {"[Content_Types].xml", "word/document.xml"}.issubset(names):
        raise DocumentValidationError("File content does not match DOCX format.")

    actual_expanded_size = 0
    for info in entries:
        actual_entry_size = 0
        with archive.open(info) as entry:
            while True:
                block = entry.read(64 * 1024)
                if not block:
                    break
                actual_entry_size += len(block)
                actual_expanded_size += len(block)
                if actual_entry_size > max_entry_size_bytes:
                    raise DocumentValidationError(
                        "DOCX archive contains an entry above the configured size limit."
                    )
                if actual_expanded_size > max_expanded_size_bytes:
                    raise DocumentValidationError(
                        "DOCX archive exceeds the configured expanded-size limit."
                    )
        if actual_entry_size != info.file_size:
            raise DocumentValidationError("DOCX archive contains inconsistent entry sizes.")


def extract_text(
    filename: str,
    data: bytes,
    *,
    max_pdf_pages: int,
    max_docx_expanded_size_bytes: int,
    max_docx_entry_size_bytes: int,
    max_docx_archive_entries: int,
    max_extracted_text_chars: int,
) -> list[tuple[int | None, str]]:
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError("Only PDF, DOCX, and TXT files are supported.")
    if not data:
        raise DocumentValidationError("Uploaded file is empty.")
    if extension == ".txt":
        try:
            text = data.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise DocumentValidationError("TXT files must contain valid UTF-8 text.") from exc
        _check_text_limit(text, max_extracted_text_chars)
        return [(None, text)]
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
                if pdf.page_count > max_pdf_pages:
                    raise DocumentValidationError(
                        f"PDF exceeds the configured page limit of {max_pdf_pages}."
                    )
                pages: list[tuple[int | None, str]] = []
                extracted_chars = 0
                for page in pdf:
                    text = page.get_text()
                    extracted_chars += len(text)
                    if extracted_chars > max_extracted_text_chars:
                        raise DocumentValidationError(
                            f"Extracted text exceeds the configured limit of "
                            f"{max_extracted_text_chars} characters."
                        )
                    pages.append((page.number + 1, text))
                return pages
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
            _validate_docx_archive(
                archive,
                max_expanded_size_bytes=max_docx_expanded_size_bytes,
                max_entry_size_bytes=max_docx_entry_size_bytes,
                max_entries=max_docx_archive_entries,
            )
        document = DocxDocument(BytesIO(data))
        text_parts: list[str] = []
        extracted_chars = 0
        for paragraph in document.paragraphs:
            text = paragraph.text
            extracted_chars += len(text) + (1 if text_parts else 0)
            if extracted_chars > max_extracted_text_chars:
                raise DocumentValidationError(
                    f"Extracted text exceeds the configured limit of "
                    f"{max_extracted_text_chars} characters."
                )
            text_parts.append(text)
    except DocumentValidationError:
        raise
    except (
        AttributeError,
        KeyError,
        PackageNotFoundError,
        RuntimeError,
        EOFError,
        NotImplementedError,
        OSError,
        ValueError,
        XMLSyntaxError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
    ) as exc:
        raise DocumentValidationError("Invalid or malformed DOCX file.") from exc
    return [(None, "\n".join(text_parts))]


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
            if end < len(text) and chunk_size >= 200:
                # Prefer a paragraph or sentence boundary while retaining the existing overlap.
                minimum = max(chunk_size // 2, overlap + 1)
                window = text[start + minimum:end]
                boundary = window.rfind("\n")
                if boundary < 0:
                    boundary = max(window.rfind(". "), window.rfind("; "))
                if boundary >= 0:
                    end = start + minimum + boundary + 1
            raw_chunk = text[start:end]
            leading = len(raw_chunk) - len(raw_chunk.lstrip())
            chunk = raw_chunk.strip()
            if chunk:
                chunks.append(
                    Chunk(
                        id=f"{document_id}-{len(chunks) + 1}",
                        document_id=document_id,
                        owner_id=owner_id,
                        document_type=document_type,
                        text=chunk,
                        page_number=page_number,
                        start_offset=start + leading,
                        end_offset=start + leading + len(chunk),
                    )
                )
            if end == len(text):
                break
            start = end - overlap
    return chunks
