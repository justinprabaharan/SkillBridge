from __future__ import annotations

import re
import stat
import zipfile
import zlib
from dataclasses import dataclass
from io import BytesIO
from math import ceil
from pathlib import Path, PurePosixPath
from statistics import median
from typing import TYPE_CHECKING, Literal

from .models import Chunk, DocumentType

if TYPE_CHECKING:
    import fitz

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}


class DocumentValidationError(ValueError):
    """A supported upload is empty, malformed, or cannot be safely extracted."""


CHUNKER_VERSION = "structure-recursive-v1"
COUNTING_STRATEGY = "unicode_word_piece_estimate_v1"
BlockType = Literal[
    "heading", "paragraph", "list_item", "table_header", "table_row", "structured_record"
]
SectionType = Literal[
    "professional_experience",
    "personal_projects",
    "education",
    "certifications",
    "skills",
    "other",
]


@dataclass(frozen=True)
class ChunkingConfig:
    target_size: int = 450
    overlap: int = 60
    max_size: int = 600
    min_size: int = 80
    max_characters: int = 900
    counting_strategy: str = COUNTING_STRATEGY
    chunker_version: str = CHUNKER_VERSION

    def __post_init__(self) -> None:
        if (
            any(
                type(value) is not int
                for value in (
                    self.target_size,
                    self.overlap,
                    self.max_size,
                    self.min_size,
                    self.max_characters,
                )
            )
            or self.target_size <= 0
            or self.overlap < 0
            or self.max_size <= 0
            or self.min_size <= 0
            or self.max_characters <= 0
            or self.overlap >= self.max_size
            or self.overlap >= self.target_size
            or self.target_size > self.max_size
            or self.min_size > self.max_size
            or self.min_size > self.target_size
            or self.counting_strategy != COUNTING_STRATEGY
            or not isinstance(self.chunker_version, str)
            or not self.chunker_version.strip()
        ):
            raise ValueError("Invalid chunking configuration.")


@dataclass(frozen=True)
class DocumentBlock:
    text: str
    block_type: BlockType
    page_number: int | None
    start_offset: int
    end_offset: int
    section: str | None = None
    section_type: SectionType | None = None
    table_id: str | None = None
    table_row_index: int | None = None
    table_header: str | None = None
    source_index: int = 0


@dataclass(frozen=True)
class ExtractedDocument:
    pages: tuple[tuple[int | None, str], ...]
    blocks: tuple[DocumentBlock, ...]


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
    return list(
        extract_document(
            filename,
            data,
            max_pdf_pages=max_pdf_pages,
            max_docx_expanded_size_bytes=max_docx_expanded_size_bytes,
            max_docx_entry_size_bytes=max_docx_entry_size_bytes,
            max_docx_archive_entries=max_docx_archive_entries,
            max_extracted_text_chars=max_extracted_text_chars,
        ).pages
    )


def extract_document(
    filename: str,
    data: bytes,
    *,
    max_pdf_pages: int,
    max_docx_expanded_size_bytes: int,
    max_docx_entry_size_bytes: int,
    max_docx_archive_entries: int,
    max_extracted_text_chars: int,
) -> ExtractedDocument:
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise DocumentValidationError("Only PDF, DOCX, and TXT files are supported.")
    if not data:
        raise DocumentValidationError("Uploaded file is empty.")
    if extension == ".txt":
        return _extract_txt(data, max_extracted_text_chars)
    if extension == ".pdf":
        return _extract_pdf(
            data,
            max_pdf_pages=max_pdf_pages,
            max_extracted_text_chars=max_extracted_text_chars,
        )
    return _extract_docx(
        data,
        max_docx_expanded_size_bytes=max_docx_expanded_size_bytes,
        max_docx_entry_size_bytes=max_docx_entry_size_bytes,
        max_docx_archive_entries=max_docx_archive_entries,
        max_extracted_text_chars=max_extracted_text_chars,
    )


def _extract_txt(data: bytes, max_extracted_text_chars: int) -> ExtractedDocument:
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise DocumentValidationError("TXT files must contain valid UTF-8 text.") from exc
    _check_text_limit(text, max_extracted_text_chars)
    normalized = normalize_text(text)
    return ExtractedDocument(
        ((None, normalized),),
        tuple(_blocks_from_text(normalized, None)),
    )


def _extract_pdf(
    data: bytes,
    *,
    max_pdf_pages: int,
    max_extracted_text_chars: int,
) -> ExtractedDocument:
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
            blocks: list[DocumentBlock] = []
            extracted_chars = 0
            for source_index, page in enumerate(pdf):
                text, heading_candidates = _extract_pdf_page(page)
                extracted_chars += len(text)
                if extracted_chars > max_extracted_text_chars:
                    raise DocumentValidationError(
                        f"Extracted text exceeds the configured limit of "
                        f"{max_extracted_text_chars} characters."
                    )
                page_number = page.number + 1
                normalized = normalize_text(text)
                pages.append((page_number, normalized))
                blocks.extend(
                    _blocks_from_text(
                        normalized,
                        page_number,
                        source_index=source_index,
                        heading_candidates=heading_candidates,
                    )
                )
            return ExtractedDocument(tuple(pages), tuple(blocks))
    except DocumentValidationError:
        raise
    except (RuntimeError, ValueError) as exc:
        raise DocumentValidationError("Invalid or malformed PDF file.") from exc


def _extract_docx(
    data: bytes,
    *,
    max_docx_expanded_size_bytes: int,
    max_docx_entry_size_bytes: int,
    max_docx_archive_entries: int,
    max_extracted_text_chars: int,
) -> ExtractedDocument:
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
        specs: list[tuple[str, BlockType, str | None, int | None, str | None]] = []
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        table_number = 0

        def append_table(table: Table) -> None:
            nonlocal table_number
            table_number += 1
            table_id = f"table-{table_number}"
            rows = [
                [
                    " ".join(
                        " ".join(item.text.split())
                        for item in cell.iter_inner_content()
                        if isinstance(item, Paragraph)
                    )
                    for cell in row.cells
                ]
                for row in table.rows
            ]
            if not rows:
                return

            header_cells = rows[0]
            header = " | ".join(header_cells)
            seen_cells: set[object] = set()
            for row_index, (cells, row) in enumerate(zip(rows, table.rows)):
                row_cells = []
                for cell_index, cell in enumerate(row.cells):
                    if cell._tc in seen_cells:
                        continue
                    seen_cells.add(cell._tc)
                    row_cells.append((cell_index, cell))

                has_nested_table = any(
                    isinstance(item, Table)
                    for _, cell in row_cells
                    for item in cell.iter_inner_content()
                )
                if row_index == 0:
                    if not has_nested_table:
                        row_text = " | ".join(cells[index] for index, _ in row_cells)
                        if any(cells[index] for index, _ in row_cells):
                            specs.append(
                                (row_text, "table_header", table_id, row_index, header)
                            )
                        continue

                    header_parts: list[str] = []
                    for _, cell in row_cells:
                        paragraph_parts: list[str] = []
                        for item in cell.iter_inner_content():
                            if isinstance(item, Paragraph):
                                text = " ".join(item.text.split())
                                if text:
                                    paragraph_parts.append(text)
                                continue
                            if paragraph_parts:
                                header_parts.append(" ".join(paragraph_parts))
                                paragraph_parts.clear()
                            if isinstance(item, Table):
                                if header_parts:
                                    specs.append(
                                        (
                                            " | ".join(header_parts),
                                            "table_header",
                                            table_id,
                                            row_index,
                                            header,
                                        )
                                    )
                                    header_parts.clear()
                                append_table(item)
                        if paragraph_parts:
                            header_parts.append(" ".join(paragraph_parts))
                    if header_parts:
                        specs.append(
                            (
                                " | ".join(header_parts),
                                "table_header",
                                table_id,
                                row_index,
                                header,
                            )
                        )
                    continue

                if not has_nested_table:
                    row_text = " | ".join(
                        f"{header_cells[index]}: {cells[index]}"
                        if index < len(header_cells) and header_cells[index]
                        else cells[index]
                        for index, _ in row_cells
                    )
                    block_type: BlockType = "table_row"
                    if any(cells[index] for index, _ in row_cells):
                        specs.append((row_text, block_type, table_id, row_index, header))
                    continue

                for cell_index, cell in row_cells:
                    cell_paragraph_parts: list[str] = []
                    for item in cell.iter_inner_content():
                        if isinstance(item, Paragraph):
                            text = " ".join(item.text.split())
                            if text:
                                cell_paragraph_parts.append(text)
                            continue
                        if cell_paragraph_parts:
                            cell_text = " ".join(cell_paragraph_parts)
                            label = (
                                header_cells[cell_index]
                                if cell_index < len(header_cells)
                                else ""
                            )
                            row_text = f"{label}: {cell_text}" if label else cell_text
                            specs.append(
                                (row_text, "table_row", table_id, row_index, header)
                            )
                            cell_paragraph_parts.clear()
                        if isinstance(item, Table):
                            append_table(item)
                    if cell_paragraph_parts:
                        cell_text = " ".join(cell_paragraph_parts)
                        label = (
                            header_cells[cell_index]
                            if cell_index < len(header_cells)
                            else ""
                        )
                        row_text = f"{label}: {cell_text}" if label else cell_text
                        specs.append(
                            (row_text, "table_row", table_id, row_index, header)
                        )

        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                text = item.text
                style_name = item.style.name if item.style else ""
                block_type = _paragraph_block_type(text, style_name)
                if text.strip():
                    specs.append((text, block_type, None, None, None))
            elif isinstance(item, Table):
                append_table(item)
        normalized_specs = []
        for text, block_type, table_id, row_index, header in specs:
            normalized = normalize_text(text)
            if normalized:
                normalized_specs.append(
                    (normalized, block_type, table_id, row_index, header)
                )
        text_parts = [item[0] for item in normalized_specs]
        text = "\n".join(text_parts)
        _check_text_limit(text, max_extracted_text_chars)
        blocks = _blocks_from_docx_specs(normalized_specs)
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
    return ExtractedDocument(((None, text),), tuple(blocks))


def _paragraph_block_type(text: str, style_name: str) -> BlockType:
    has_inline_content = _has_inline_heading_content(text)
    if style_name.casefold().startswith("heading") and not has_inline_content:
        return "heading"
    if _is_list_item(text) or style_name.casefold().startswith("list"):
        return "list_item"
    if _heading_candidate(text) and not has_inline_content:
        return "heading"
    return "paragraph"


def _heading_candidate(text: str) -> bool:
    candidate = text.strip()
    return bool(
        candidate
        and (
            candidate.startswith("#")
            or classify_section_heading(candidate) is not None
            or (
                len(candidate) <= 70
                and candidate.isupper()
                and any(character.isalpha() for character in candidate)
                and re.fullmatch(r"[A-Z0-9 &/-]+", candidate) is not None
                and not re.search(r"[.!?;]$", candidate)
            )
        )
    )


def _is_list_item(text: str) -> bool:
    return bool(re.match(r"^\s*(?:[-*+•]|\d+[.)])\s+", text))


def _blocks_from_text(
    raw_text: str,
    page_number: int | None,
    *,
    source_index: int = 0,
    heading_candidates: set[str] | None = None,
) -> list[DocumentBlock]:
    text = normalize_text(raw_text)
    if not text:
        return []
    blocks: list[DocumentBlock] = []
    pdf_headings = heading_candidates or set()
    section: str | None = None
    section_type: SectionType | None = None
    offset = 0
    lines = text.splitlines(keepends=True)
    for line in lines:
        content = line.rstrip("\r\n")
        start = offset + len(content) - len(content.lstrip())
        end = offset + len(content.rstrip())
        offset += len(line)
        if start >= end:
            continue
        classified = classify_section_heading(content)
        has_inline_content = _has_inline_heading_content(content)
        block_type: BlockType = (
            "heading"
            if (
                _heading_candidate(content)
                or content.strip() in pdf_headings
            ) and not has_inline_content
            else "list_item" if _is_list_item(content) else "paragraph"
        )
        if classified is not None:
            section, section_type = classified
        elif block_type == "heading":
            section = content.lstrip("# ").strip()
            section_type = None
        blocks.append(
            DocumentBlock(
                text=text[start:end],
                block_type=block_type,
                page_number=page_number,
                start_offset=start,
                end_offset=end,
                section=section,
                section_type=section_type,
                source_index=source_index,
            )
        )
    return blocks


def _extract_pdf_page(page: fitz.Page) -> tuple[str, set[str]]:
    page_data = page.get_text("dict", sort=True)
    text_blocks: list[tuple[str, float, list[str]]] = []
    for block in page_data.get("blocks", []):
        if block.get("type") != 0:
            continue
        lines: list[str] = []
        sizes: list[float] = []
        for line in block.get("lines", []):
            line_text = "".join(span.get("text", "") for span in line.get("spans", []))
            if line_text:
                lines.append(line_text)
                sizes.extend(
                    span["size"]
                    for span in line.get("spans", [])
                    if isinstance(span.get("size"), (int, float))
                )
        if lines:
            text_blocks.append(("\n".join(lines), max(sizes, default=0.0), lines))
    typical_size = median([size for _, size, _ in text_blocks]) if text_blocks else 0
    heading_candidates = {
        line.strip()
        for text, size, lines in text_blocks
        if typical_size and size >= typical_size * 1.2
        for line in lines
    }
    return "\n\n".join(text for text, _, _ in text_blocks), heading_candidates


def _blocks_from_docx_specs(
    specs: list[tuple[str, BlockType, str | None, int | None, str | None]],
) -> list[DocumentBlock]:
    blocks: list[DocumentBlock] = []
    section: str | None = None
    section_type: SectionType | None = None
    offset = 0
    for index, (text, block_type, table_id, row_index, header) in enumerate(specs):
        if index:
            offset += 1
        classified = classify_section_heading(text)
        if block_type == "heading" and not _has_inline_heading_content(text):
            if classified is not None:
                section, section_type = classified
            else:
                section, section_type = text.lstrip("# ").strip(), None
            block_type = "heading"
        elif classified is not None:
            section, section_type = classified
        blocks.append(
            DocumentBlock(
                text=text,
                block_type=block_type,
                page_number=None,
                start_offset=offset,
                end_offset=offset + len(text),
                section=section,
                section_type=section_type,
                table_id=table_id,
                table_row_index=row_index,
                table_header=header,
                source_index=0,
            )
        )
        offset += len(text)
    return blocks


def _has_inline_heading_content(text: str) -> bool:
    return ":" in text and bool(text.split(":", 1)[1].strip())


def normalize_text(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("\x00", "")).strip()


_SECTION_TYPES: dict[str, SectionType] = {
    "professional experience": "professional_experience",
    "work experience": "professional_experience",
    "employment": "professional_experience",
    "employment history": "professional_experience",
    "career history": "professional_experience",
    "professional background": "professional_experience",
    "work history": "professional_experience",
    "experience": "professional_experience",
    "personal project": "personal_projects",
    "personal projects": "personal_projects",
    "project": "personal_projects",
    "projects": "personal_projects",
    "project experience": "personal_projects",
    "selected projects": "personal_projects",
    "academic projects": "personal_projects",
    "education": "education",
    "education background": "education",
    "academic background": "education",
    "certification": "certifications",
    "certifications": "certifications",
    "certificates": "certifications",
    "licenses": "certifications",
    "licenses and certifications": "certifications",
    "skills": "skills",
    "technical skills": "skills",
    "key skills": "skills",
    "technical proficiencies": "skills",
    "core competencies": "skills",
    "technical competencies": "skills",
    "areas of expertise": "skills",
    "technology stack": "skills",
    "summary": "other",
    "professional summary": "other",
    "profile": "other",
    "objective": "other",
    "publications": "other",
    "awards": "other",
    "volunteer experience": "other",
    "leadership": "other",
    "activities": "other",
    "additional information": "other",
    "languages": "other",
    "interests": "other",
    "references": "other",
}


def classify_section_heading(line: str) -> tuple[str, SectionType] | None:
    heading = line.split(":", 1)[0].strip().rstrip(":").strip()
    normalized = " ".join(re.sub(r"[^a-z0-9]+", " ", heading.casefold()).split())
    section_type = _SECTION_TYPES.get(normalized)
    if section_type is None:
        return None
    return heading, section_type


def chunk_text(
    pages: list[tuple[int | None, str]] | ExtractedDocument,
    document_id: str,
    document_type: DocumentType,
    *,
    owner_id: str,
    filename: str | None = None,
    config: ChunkingConfig | None = None,
    chunk_size: int | None = None,
    overlap: int | None = None,
) -> list[Chunk]:
    if config is not None and (chunk_size is not None or overlap is not None):
        raise ValueError("Use either config or legacy chunk_size/overlap arguments.")
    if chunk_size is not None or overlap is not None:
        legacy_size = chunk_size if chunk_size is not None else 900
        legacy_overlap = overlap if overlap is not None else 120
        return _chunk_text_legacy(
            list(pages.pages) if isinstance(pages, ExtractedDocument) else pages,
            document_id,
            document_type,
            owner_id=owner_id,
            filename=filename,
            chunk_size=legacy_size,
            overlap=legacy_overlap,
        )
    chunking = config or ChunkingConfig()
    if isinstance(pages, ExtractedDocument):
        document = pages
    else:
        normalized_pages = tuple(
            (page_number, normalize_text(raw_text))
            for page_number, raw_text in pages
        )
        document = ExtractedDocument(
            normalized_pages,
            tuple(
                block
                for source_index, (page_number, text) in enumerate(normalized_pages)
                for block in _blocks_from_text(
                    text, page_number, source_index=source_index
                )
            ),
        )
    segments = _collect_segments(document.blocks)
    chunks: list[Chunk] = []
    for segment in segments:
        source_text = document.pages[segment.source_index][1]
        segment_text = source_text[segment.start_offset:segment.end_offset]
        start = 0
        last_content_end: int | None = None
        while start < len(segment_text):
            end = _select_chunk_end(segment_text, start, chunking)
            raw_chunk = segment_text[start:end]
            leading = len(raw_chunk) - len(raw_chunk.lstrip())
            text = raw_chunk.strip()
            if text:
                content_start = start + leading
                content_end = content_start + len(text)
                if last_content_end is not None and content_end <= last_content_end:
                    start = max(start + 1, last_content_end)
                    continue
                chunks.append(
                    Chunk(
                        id=f"{document_id}-{len(chunks) + 1}",
                        document_id=document_id,
                        owner_id=owner_id,
                        document_type=document_type,
                        text=text,
                        chunk_sequence=len(chunks) + 1,
                        chunker_version=chunking.chunker_version,
                        counting_strategy=chunking.counting_strategy,
                        estimated_token_count=estimate_token_count(text),
                        page_number=segment.page_number,
                        section=segment.section,
                        section_type=segment.section_type,
                        filename=filename,
                        source_block_type=segment.block_type,
                        table_id=segment.table_id,
                        table_row_index=segment.table_row_index,
                        table_header=segment.table_header,
                        source_start_offset=segment.start_offset + content_start,
                        source_end_offset=(
                            segment.start_offset + content_end
                        ),
                        start_offset=segment.start_offset + content_start,
                        end_offset=segment.start_offset + content_end,
                    )
                )
                last_content_end = content_end
            if end >= len(segment_text):
                break
            if segment.block_type in {"table_header", "table_row", "structured_record"}:
                start = end
            else:
                start = _select_overlap_start(
                    segment_text, start, end, chunking.overlap
                )
    return chunks


@dataclass(frozen=True)
class _ChunkSegment:
    page_number: int | None
    source_index: int
    start_offset: int
    end_offset: int
    section: str | None
    section_type: SectionType | None
    block_type: str
    table_id: str | None = None
    table_row_index: int | None = None
    table_header: str | None = None


def _collect_segments(blocks: tuple[DocumentBlock, ...]) -> list[_ChunkSegment]:
    segments: list[_ChunkSegment] = []
    current: _ChunkSegment | None = None
    pending_heading: DocumentBlock | None = None
    current_section: str | None = None
    current_section_type: SectionType | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            segments.append(current)
            current = None

    for block in blocks:
        if (
            pending_heading is not None
            and (
                pending_heading.page_number != block.page_number
                or pending_heading.source_index != block.source_index
            )
        ):
            segments.append(
                _ChunkSegment(
                    page_number=pending_heading.page_number,
                    source_index=pending_heading.source_index,
                    start_offset=pending_heading.start_offset,
                    end_offset=pending_heading.end_offset,
                    section=pending_heading.section,
                    section_type=pending_heading.section_type,
                    block_type="heading",
                )
            )
            pending_heading = None
        if block.block_type == "heading":
            flush()
            if pending_heading is not None:
                segments.append(
                    _ChunkSegment(
                        page_number=pending_heading.page_number,
                        source_index=pending_heading.source_index,
                        start_offset=pending_heading.start_offset,
                        end_offset=pending_heading.end_offset,
                        section=pending_heading.section,
                        section_type=pending_heading.section_type,
                        block_type="heading",
                    )
                )
            if block.section is not None:
                current_section = block.section
                current_section_type = block.section_type
            pending_heading = block
            continue
        section = block.section if block.section is not None else current_section
        section_type = (
            block.section_type
            if block.section_type is not None
            else current_section_type
        )
        if section is not None:
            current_section = section
        if section_type is not None:
            current_section_type = section_type
        if block.block_type in {"table_header", "table_row", "structured_record"}:
            flush()
            segments.append(
                _ChunkSegment(
                    page_number=block.page_number,
                    source_index=block.source_index,
                    start_offset=(
                        pending_heading.start_offset
                        if pending_heading is not None
                        else block.start_offset
                    ),
                    end_offset=block.end_offset,
                    section=section,
                    section_type=section_type,
                    block_type=block.block_type,
                    table_id=block.table_id,
                    table_row_index=block.table_row_index,
                    table_header=block.table_header,
                )
            )
            pending_heading = None
            continue
        if (
            current is not None
            and current.page_number == block.page_number
            and current.source_index == block.source_index
            and current.section == section
            and current.section_type == section_type
        ):
            current = _ChunkSegment(
                page_number=current.page_number,
                source_index=current.source_index,
                start_offset=current.start_offset,
                end_offset=block.end_offset,
                section=section,
                section_type=section_type,
                block_type=(
                    current.block_type
                    if current.block_type == block.block_type
                    else "mixed"
                ),
            )
        else:
            flush()
            current = _ChunkSegment(
                page_number=block.page_number,
                source_index=block.source_index,
                start_offset=(
                    pending_heading.start_offset
                    if pending_heading is not None
                    else block.start_offset
                ),
                end_offset=block.end_offset,
                section=section,
                section_type=section_type,
                block_type=block.block_type,
            )
        pending_heading = None
    flush()
    if pending_heading is not None:
        segments.append(
            _ChunkSegment(
                page_number=pending_heading.page_number,
                source_index=pending_heading.source_index,
                start_offset=pending_heading.start_offset,
                end_offset=pending_heading.end_offset,
                section=pending_heading.section,
                section_type=pending_heading.section_type,
                block_type="heading",
            )
        )
    return segments


def estimate_token_count(text: str) -> int:
    """Return a code-point-aware heuristic that may underestimate provider token counts."""
    pieces = re.findall(r"[^\W_]+|[^\w\s]|_", text, flags=re.UNICODE)
    total = 0
    for piece in pieces:
        if piece.isascii() and piece.isalnum():
            total += ceil(len(piece) / 2)
        else:
            total += len(piece)
    return total


def _select_chunk_end(text: str, start: int, config: ChunkingConfig) -> int:
    remaining = text[start:]
    if (
        len(remaining) <= config.max_characters
        and estimate_token_count(remaining) <= config.max_size
    ):
        return len(text)

    low = start + 1
    high = min(len(text), start + config.max_characters)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_token_count(text[start:middle]) <= config.target_size:
            low = middle
        else:
            high = middle - 1
    target_end = low
    if target_end == len(text):
        return target_end

    candidates = _boundary_candidates(text, start, target_end)
    minimum_end = start + 1
    for priority in ("paragraph", "sentence", "line", "word"):
        eligible = [
            position
            for boundary_priority, position in candidates
            if boundary_priority == priority
            and position > start
            and estimate_token_count(text[start:position]) >= config.min_size
        ]
        if eligible:
            return max(eligible)
    if candidates:
        eligible_any = [
            position for _, position in candidates
            if start < position <= target_end
        ]
        if eligible_any:
            return max(eligible_any)
    return max(minimum_end, target_end)


def _boundary_candidates(
    text: str,
    start: int,
    end: int,
) -> list[tuple[str, int]]:
    window = text[start:end]
    candidates: list[tuple[str, int]] = []
    for match in re.finditer(r"\n\s*\n+", window):
        candidates.append(("paragraph", start + match.end()))
    for match in re.finditer(r'[.!?]["\')\]]?\s+', window):
        candidates.append(("sentence", start + match.end()))
    for match in re.finditer(r"\n+", window):
        candidates.append(("line", start + match.end()))
    for match in re.finditer(r"\s+", window):
        candidates.append(("word", start + match.end()))
    return candidates


def _select_overlap_start(
    text: str,
    previous_start: int,
    previous_end: int,
    overlap: int,
) -> int:
    if overlap == 0:
        return previous_end
    low = previous_start + 1
    high = previous_end
    while low < high:
        middle = (low + high) // 2
        if estimate_token_count(text[middle:previous_end]) <= overlap:
            high = middle
        else:
            low = middle + 1
    start = low
    boundaries = [
        position
        for _, position in _boundary_candidates(text, previous_start, start)
        if previous_start < position <= start
    ]
    if boundaries:
        boundary = max(boundaries)
        boundary_overlap = estimate_token_count(text[boundary:previous_end])
        if boundary_overlap <= max(overlap * 2, overlap + 1):
            start = boundary
    return max(previous_start + 1, min(start, previous_end))


def _chunk_text_legacy(
    pages: list[tuple[int | None, str]],
    document_id: str,
    document_type: DocumentType,
    *,
    owner_id: str,
    filename: str | None,
    chunk_size: int,
    overlap: int,
) -> list[Chunk]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and overlap must be smaller than chunk_size.")
    chunks: list[Chunk] = []
    current_section: str | None = None
    current_section_type: SectionType | None = None
    for page_number, raw_text in pages:
        text = normalize_text(raw_text)
        if not text:
            continue
        segments: list[tuple[int, int, str | None, SectionType | None]] = []
        segment_start = 0
        section = current_section
        section_type = current_section_type
        line_start = 0
        for line in text.splitlines(keepends=True):
            classified = classify_section_heading(line.rstrip("\r\n"))
            if classified is not None:
                if line_start > segment_start:
                    segments.append((segment_start, line_start, section, section_type))
                section, section_type = classified
                segment_start = line_start
            line_start += len(line)
        if segment_start < len(text):
            segments.append((segment_start, len(text), section, section_type))
        current_section, current_section_type = section, section_type

        for segment_start, segment_end, section, section_type in segments:
            start = segment_start
            while start < segment_end:
                end = min(start + chunk_size, segment_end)
                if end < segment_end and chunk_size >= 200:
                    minimum = max(chunk_size // 2, overlap + 1)
                    window = text[start + minimum:end]
                    boundary = window.rfind("\n")
                    if boundary < 0:
                        boundary = max(window.rfind(". "), window.rfind("; "))
                    if boundary >= 0:
                        end = start + minimum + boundary + 1
                raw_chunk = text[start:end]
                leading = len(raw_chunk) - len(raw_chunk.lstrip())
                chunk_text_value = raw_chunk.strip()
                if chunk_text_value:
                    chunks.append(
                        Chunk(
                            id=f"{document_id}-{len(chunks) + 1}",
                            document_id=document_id,
                            owner_id=owner_id,
                            document_type=document_type,
                            text=chunk_text_value,
                            chunk_sequence=len(chunks) + 1,
                            chunker_version="legacy-character-v0",
                            estimated_token_count=estimate_token_count(chunk_text_value),
                            page_number=page_number,
                            section=section,
                            section_type=section_type,
                            filename=filename,
                            source_start_offset=start + leading,
                            source_end_offset=start + leading + len(chunk_text_value),
                            start_offset=start + leading,
                            end_offset=start + leading + len(chunk_text_value),
                        )
                    )
                if end == segment_end:
                    break
                start = end - overlap
    return chunks
