from io import BytesIO

import fitz
import pytest
from docx import Document as DocxDocument
from pydantic import ValidationError

from app.config import Settings
from app.ingestion import (
    ChunkingConfig,
    DocumentValidationError,
    ExtractedDocument,
    chunk_text,
    estimate_token_count,
    extract_document,
    normalize_text,
)
from app.models import DocumentType


def extract(filename: str, data: bytes) -> ExtractedDocument:
    return extract_document(
        filename,
        data,
        max_pdf_pages=10,
        max_docx_expanded_size_bytes=10_000_000,
        max_docx_entry_size_bytes=1_000_000,
        max_docx_archive_entries=1000,
        max_extracted_text_chars=100_000,
    )


def make_docx_with_structure() -> bytes:
    document = DocxDocument()
    document.add_paragraph("PROFESSIONAL EXPERIENCE", style="Heading 1")
    document.add_paragraph("Built Python services.")
    document.add_paragraph("Worked with customers.", style="List Bullet")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Company"
    table.cell(0, 1).text = "Role"
    table.cell(1, 0).text = "Example"
    table.cell(1, 1).text = "Engineer"
    document.add_paragraph("EDUCATION", style="Heading 1")
    document.add_paragraph("BSc Computer Science")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def make_docx_with_nested_tables() -> bytes:
    document = DocxDocument()
    document.add_paragraph("Before first table.")
    outer = document.add_table(rows=2, cols=2)
    outer.cell(0, 0).text = "Group"
    outer.cell(0, 1).text = "Notes"
    outer.cell(1, 0).text = "Container"
    first_nested = outer.cell(1, 0).add_table(rows=2, cols=2)
    first_nested.cell(0, 0).text = "Skill"
    first_nested.cell(0, 1).text = "Level"
    first_nested.cell(1, 0).text = "Python"
    first_nested.cell(1, 1).text = "Advanced"
    outer.cell(1, 0).add_paragraph("After first nested table.")
    second_nested = outer.cell(1, 0).add_table(rows=2, cols=1)
    second_nested.cell(0, 0).text = "Platform"
    second_nested.cell(1, 0).text = "Kubernetes"
    document.add_paragraph("Between top-level tables.")
    final = document.add_table(rows=2, cols=1)
    final.cell(0, 0).text = "Outcome"
    final.cell(1, 0).text = "Completed"
    document.add_paragraph("After second table.")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_normalize_text_removes_nulls_and_extra_spaces() -> None:
    assert normalize_text("  Python\t\tdeveloper\x00 ") == "Python developer"


def test_chunk_text_preserves_document_metadata() -> None:
    chunks = chunk_text(
        [(2, "a" * 20)],
        "doc-1",
        DocumentType.RESUME,
        owner_id="owner-1",
        chunk_size=10,
        overlap=2,
    )
    assert chunks[0].page_number == 2
    assert chunks[0].document_id == "doc-1"
    assert chunks[0].owner_id == "owner-1"
    assert len(chunks) == 3


def test_chunk_text_preserves_section_and_filename_without_crossing_headings() -> None:
    source = (
        "PERSONAL PROJECTS\nBuilt a FastAPI prototype.\n\n"
        "PROFESSIONAL EXPERIENCE\nBuilt production FastAPI services.\n\n"
        "EDUCATION\nBSc Computer Science"
    )

    chunks = chunk_text(
        [(1, source)],
        "resume-1",
        DocumentType.RESUME,
        owner_id="owner-1",
        filename="resume.txt",
    )

    assert [(chunk.section, chunk.section_type) for chunk in chunks] == [
        ("PERSONAL PROJECTS", "personal_projects"),
        ("PROFESSIONAL EXPERIENCE", "professional_experience"),
        ("EDUCATION", "education"),
    ]
    assert all(chunk.filename == "resume.txt" and chunk.page_number == 1 for chunk in chunks)
    assert all("PROFESSIONAL EXPERIENCE" not in chunk.text or
               chunk.section_type == "professional_experience" for chunk in chunks)


def test_chunk_text_carries_section_across_pages() -> None:
    chunks = chunk_text(
        [(1, "PROFESSIONAL EXPERIENCE\nBuilt Python APIs."), (2, "Maintained Python services.")],
        "resume-1",
        DocumentType.RESUME,
        owner_id="owner-1",
    )

    assert [chunk.section_type for chunk in chunks] == [
        "professional_experience",
        "professional_experience",
    ]
    assert [chunk.page_number for chunk in chunks] == [1, 2]


def test_chunk_text_offsets_point_into_normalized_page_text() -> None:
    source = "abc defghi"
    canonical = normalize_text(source)
    chunks = chunk_text(
        [(None, source)],
        "doc-1",
        DocumentType.RESUME,
        owner_id="owner-1",
        chunk_size=4,
        overlap=1,
    )
    assert [chunk.text for chunk in chunks] == ["abc", "def", "fghi"]
    for chunk in chunks:
        assert canonical[chunk.start_offset:chunk.end_offset] == chunk.text


def test_chunk_text_preserves_repeated_none_page_entries_and_offsets() -> None:
    pages = [(None, "First entry"), (None, "Second entry")]

    chunks = chunk_text(
        pages, "repeat-none", DocumentType.RESUME, owner_id="owner"
    )

    assert [chunk.text for chunk in chunks] == ["First entry", "Second entry"]
    assert [chunk.page_number for chunk in chunks] == [None, None]
    assert [
        text[chunk.source_start_offset:chunk.source_end_offset]
        for (_, text), chunk in zip(pages, chunks)
    ] == [chunk.text for chunk in chunks]
    assert [chunk.source_start_offset for chunk in chunks] == [0, 0]


def test_chunk_text_preserves_repeated_numbered_page_entries_and_offsets() -> None:
    pages = [(2, "First page entry"), (2, "Second page entry")]

    chunks = chunk_text(
        pages, "repeat-number", DocumentType.RESUME, owner_id="owner"
    )

    assert [chunk.text for chunk in chunks] == [
        "First page entry", "Second page entry",
    ]
    assert [chunk.page_number for chunk in chunks] == [2, 2]
    assert [
        text[chunk.source_start_offset:chunk.source_end_offset]
        for (_, text), chunk in zip(pages, chunks)
    ] == [chunk.text for chunk in chunks]


def test_chunk_text_maps_distinct_numbered_pages_to_their_own_sources() -> None:
    pages = [
        (1, "First numbered page"),
        (2, "Second numbered page"),
        (3, "Third numbered page"),
    ]

    chunks = chunk_text(
        pages, "distinct-pages", DocumentType.RESUME, owner_id="owner"
    )

    assert [chunk.page_number for chunk in chunks] == [1, 2, 3]
    assert [chunk.text for chunk in chunks] == [text for _, text in pages]
    assert [
        text[chunk.source_start_offset:chunk.source_end_offset]
        for (_, text), chunk in zip(pages, chunks)
    ] == [chunk.text for chunk in chunks]


def test_chunk_text_skips_empty_entries_without_losing_later_sources() -> None:
    pages = [(None, "Before empty entry"), (None, ""), (None, "After empty entry")]

    chunks = chunk_text(
        pages, "empty-middle", DocumentType.RESUME, owner_id="owner"
    )

    assert [chunk.text for chunk in chunks] == [
        "Before empty entry", "After empty entry",
    ]
    assert [chunk.source_start_offset for chunk in chunks] == [0, 0]
    assert [
        pages[source_index][1][chunk.source_start_offset:chunk.source_end_offset]
        for source_index, chunk in ((0, chunks[0]), (2, chunks[1]))
    ] == [chunk.text for chunk in chunks]


def test_chunk_ids_are_stable_and_distinguish_duplicate_passages() -> None:
    pages = [(1, "Python engineer"), (2, "Python engineer")]

    first = chunk_text(pages, "doc-1", DocumentType.RESUME, owner_id="owner-1")
    repeated = chunk_text(pages, "doc-1", DocumentType.RESUME, owner_id="owner-1")

    assert [chunk.id for chunk in first] == ["doc-1-1", "doc-1-2"]
    assert [chunk.id for chunk in first] == [chunk.id for chunk in repeated]
    assert first[0].text == first[1].text
    assert first[0].id != first[1].id


def test_chunk_text_preserves_overlap() -> None:
    chunks = chunk_text(
        [(None, "abcdefghijklmnopqr")],
        "doc-1",
        DocumentType.RESUME,
        owner_id="owner-1",
        chunk_size=8,
        overlap=3,
    )

    assert [chunk.text for chunk in chunks] == ["abcdefgh", "fghijklm", "klmnopqr"]
    assert chunks[0].text[-3:] == chunks[1].text[:3]
    assert chunks[1].text[-3:] == chunks[2].text[:3]


def test_chunk_text_rejects_invalid_overlap() -> None:
    with pytest.raises(ValueError):
        chunk_text(
            [(None, "text")],
            "doc-1",
            DocumentType.RESUME,
            owner_id="owner-1",
            chunk_size=10,
            overlap=10,
        )


def test_large_chunks_prefer_line_boundaries_and_keep_offsets() -> None:
    text = "A" * 550 + "\n" + "B" * 700
    chunks = chunk_text([(None, text)], "doc", DocumentType.RESUME, owner_id="owner")
    assert chunks[0].text == "A" * 550
    assert all(text[chunk.start_offset:chunk.end_offset] == chunk.text for chunk in chunks)


def test_txt_extraction_preserves_headings_lists_line_endings_and_unicode() -> None:
    source = "SKILLS\r\nPython café\r\n\r\n- FastAPI\r\n"

    extracted = extract("resume.txt", b"\xef\xbb\xbf" + source.encode("utf-8"))

    assert extracted.pages == ((None, source.rstrip()),)
    assert [block.block_type for block in extracted.blocks] == [
        "heading", "paragraph", "list_item",
    ]
    chunks = chunk_text(extracted, "txt-1", DocumentType.RESUME, owner_id="owner")
    assert chunks[0].section == "SKILLS"
    assert chunks[0].text == "SKILLS\r\nPython café\r\n\r\n- FastAPI"
    assert estimate_token_count("你好，世界") > 0


def test_pdf_extraction_preserves_page_order_and_empty_pages() -> None:
    document = fitz.open()
    first = document.new_page()
    first.insert_text((72, 72), "PROFESSIONAL EXPERIENCE")
    first.insert_text((72, 100), "Built Python APIs.")
    document.new_page()
    third = document.new_page()
    third.insert_text((72, 72), "Unicode café")
    extracted = extract("resume.pdf", document.tobytes())

    assert [page for page, _ in extracted.pages] == [1, 2, 3]
    assert extracted.pages[1][1] == ""
    chunks = chunk_text(extracted, "pdf-1", DocumentType.RESUME, owner_id="owner")
    assert [chunk.page_number for chunk in chunks] == [1, 3]
    assert chunks[0].section_type == "professional_experience"
    assert "café" in chunks[1].text


def test_pdf_chunk_offsets_map_to_normalized_extracted_page_text() -> None:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "First PDF line")
    page.insert_text((72, 100), "Second PDF line")

    extracted = extract("offsets.pdf", document.tobytes())
    canonical = extracted.pages[0][1]
    chunks = chunk_text(extracted, "pdf-offsets", DocumentType.RESUME, owner_id="owner")

    assert chunks
    assert all(
        canonical[chunk.source_start_offset:chunk.source_end_offset] == chunk.text
        for chunk in chunks
    )


def test_pdf_extraction_uses_typography_for_heading_candidates() -> None:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "Projects", fontsize=18)
    page.insert_text((72, 110), "Built a useful prototype.", fontsize=11)

    extracted = extract("resume.pdf", document.tobytes())
    chunks = chunk_text(extracted, "pdf-heading", DocumentType.RESUME, owner_id="owner")

    assert extracted.blocks[0].block_type == "heading"
    assert chunks[0].section == "Projects"
    assert chunks[0].text == "Projects\n\nBuilt a useful prototype."


def test_docx_extraction_traverses_paragraphs_and_tables_in_order() -> None:
    extracted = extract("resume.docx", make_docx_with_structure())

    assert [block.block_type for block in extracted.blocks] == [
        "heading", "paragraph", "list_item", "table_header", "table_row",
        "heading", "paragraph",
    ]
    row = extracted.blocks[4]
    assert row.table_id == "table-1"
    assert row.table_row_index == 1
    assert row.table_header == "Company | Role"
    assert row.text == "Company: Example | Role: Engineer"
    chunks = chunk_text(extracted, "docx-1", DocumentType.RESUME, owner_id="owner")
    table_chunk = next(chunk for chunk in chunks if chunk.table_row_index == 1)
    assert table_chunk.table_header == "Company | Role"
    assert table_chunk.section_type == "professional_experience"
    canonical = extracted.pages[0][1]
    assert all(
        canonical[chunk.start_offset:chunk.end_offset] == chunk.text
        for chunk in chunks
    )
    assert extracted.pages[0][1].index("Worked with customers.") < (
        extracted.pages[0][1].index("Company | Role")
    )


def test_docx_nested_tables_preserve_order_text_and_provenance() -> None:
    extracted = extract("nested.docx", make_docx_with_nested_tables())
    canonical = extracted.pages[0][1]
    block_text = [block.text for block in extracted.blocks]
    table_blocks = [block for block in extracted.blocks if block.table_id]

    assert block_text[0] == "Before first table."
    assert block_text.index("Between top-level tables.") < block_text.index("Outcome")
    assert block_text[-1] == "After second table."
    assert [block.table_id for block in table_blocks if block.table_row_index == 0] == [
        "table-1", "table-2", "table-3", "table-4",
    ]
    outer_row_fragments = [
        block for block in table_blocks
        if block.table_id == "table-1" and block.table_row_index == 1
    ]
    assert [block.text for block in outer_row_fragments] == [
        "Group: Container", "Group: After first nested table.",
    ]
    nested_rows = {
        block.table_id: block
        for block in table_blocks
        if block.table_row_index == 1 and block.table_id != "table-1"
    }
    assert outer_row_fragments[0].table_header == "Group | Notes"
    assert nested_rows["table-2"].table_header == "Skill | Level"
    assert nested_rows["table-2"].text == "Skill: Python | Level: Advanced"
    assert nested_rows["table-3"].table_header == "Platform"
    assert nested_rows["table-3"].text == "Platform: Kubernetes"
    assert nested_rows["table-4"].table_header == "Outcome"
    assert nested_rows["table-4"].text == "Outcome: Completed"
    after_nested_index = next(
        index for index, text in enumerate(block_text)
        if "After first nested table." in text
    )
    advanced_index = next(
        index for index, text in enumerate(block_text) if "Advanced" in text
    )
    assert after_nested_index > advanced_index
    assert after_nested_index < block_text.index("Platform")
    for expected in (
        "Container", "Python", "Advanced", "After first nested table.",
        "Kubernetes", "Between top-level tables.", "Completed",
    ):
        assert canonical.count(expected) == 1
    assert all(
        canonical[block.start_offset:block.end_offset] == block.text
        for block in extracted.blocks
    )

    chunks = chunk_text(extracted, "nested-docx", DocumentType.RESUME, owner_id="owner")
    nested_row_chunks = [
        chunk for chunk in chunks
        if chunk.table_id == "table-2" and chunk.table_row_index == 1
    ]
    assert len(nested_row_chunks) == 1
    assert nested_row_chunks[0].table_row_index == 1
    assert nested_row_chunks[0].table_header == "Skill | Level"
    assert nested_row_chunks[0].source_block_type == "table_row"
    assert all(
        canonical[chunk.source_start_offset:chunk.source_end_offset] == chunk.text
        for chunk in chunks
    )


def test_docx_header_cell_preserves_nested_table_order() -> None:
    document = DocxDocument()
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = "BEFORE_MARK"
    nested = cell.add_table(rows=2, cols=2)
    nested.cell(0, 0).merge(nested.cell(1, 0)).text = "NESTED_HEADER_MARK"
    nested.cell(1, 1).text = "NESTED_VALUE_MARK"
    cell.add_paragraph("AFTER_MARK")
    output = BytesIO()
    document.save(output)

    extracted = extract("header-nested.docx", output.getvalue())
    canonical = extracted.pages[0][1]
    markers = (
        "BEFORE_MARK", "NESTED_HEADER_MARK", "NESTED_VALUE_MARK", "AFTER_MARK",
    )
    assert [canonical.index(marker) for marker in markers] == sorted(
        canonical.index(marker) for marker in markers
    )
    assert all(canonical.count(marker) == 1 for marker in markers)
    nested_blocks = [block for block in extracted.blocks if block.table_id == "table-2"]
    assert [block.table_row_index for block in nested_blocks] == [0, 1]
    assert all(
        block.table_header is not None and "NESTED_HEADER_MARK" in block.table_header
        for block in nested_blocks
    )
    assert "NESTED_VALUE_MARK" in nested_blocks[1].text
    assert all(
        canonical[block.start_offset:block.end_offset] == block.text
        for block in extracted.blocks
    )


def test_docx_vertical_merge_extracts_cell_and_nested_table_once() -> None:
    document = DocxDocument()
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Category"
    table.cell(0, 1).text = "Detail"
    cell = table.cell(1, 0).merge(table.cell(2, 0))
    cell.text = "MERGED_MARK"
    nested = cell.add_table(rows=2, cols=1)
    nested.cell(0, 0).text = "Nested"
    nested.cell(1, 0).text = "NESTED_VALUE_MARK"
    table.cell(1, 1).text = "SAME_VALUE"
    table.cell(2, 1).text = "SAME_VALUE"
    output = BytesIO()
    document.save(output)

    extracted = extract("merged.docx", output.getvalue())
    canonical = extracted.pages[0][1]
    assert canonical.count("MERGED_MARK") == 1
    assert canonical.count("NESTED_VALUE_MARK") == 1
    assert canonical.count("SAME_VALUE") == 2
    assert canonical.index("MERGED_MARK") < canonical.index("Nested")
    assert canonical.index("Nested") < canonical.index("NESTED_VALUE_MARK")
    nested_blocks = [block for block in extracted.blocks if block.table_id == "table-2"]
    assert [block.table_row_index for block in nested_blocks] == [0, 1]
    assert {block.table_id for block in extracted.blocks} == {"table-1", "table-2"}
    merged_block = next(
        block for block in extracted.blocks if "MERGED_MARK" in block.text
    )
    assert (merged_block.table_id, merged_block.table_row_index) == ("table-1", 1)
    distinct_cells = [block for block in extracted.blocks if "SAME_VALUE" in block.text]
    assert [block.table_row_index for block in distinct_cells] == [1, 2]
    assert all(block.table_id == "table-1" for block in distinct_cells)
    assert extracted == extract("merged.docx", output.getvalue())
    assert all(
        canonical[block.start_offset:block.end_offset] == block.text
        for block in extracted.blocks
    )


def test_docx_vertical_merge_without_nested_table_preserves_distinct_cells() -> None:
    document = DocxDocument()
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "Category"
    table.cell(0, 1).text = "Detail"
    table.cell(1, 0).merge(table.cell(2, 0)).text = "MERGED_MARK"
    table.cell(1, 1).text = "SAME_VALUE"
    table.cell(2, 1).text = "SAME_VALUE"
    output = BytesIO()
    document.save(output)

    extracted = extract("merged-plain.docx", output.getvalue())
    assert [block.text for block in extracted.blocks] == [
        "Category | Detail",
        "Category: MERGED_MARK | Detail: SAME_VALUE",
        "Detail: SAME_VALUE",
    ]
    assert [block.table_row_index for block in extracted.blocks] == [0, 1, 2]


def test_oversized_docx_table_row_keeps_header_without_overlap() -> None:
    document = DocxDocument()
    table = document.add_table(rows=2, cols=1)
    table.cell(0, 0).text = "Details"
    table.cell(1, 0).text = "x" * 600
    output = BytesIO()
    document.save(output)
    extracted = extract("table.docx", output.getvalue())
    config = ChunkingConfig(
        target_size=40,
        overlap=10,
        max_size=50,
        min_size=10,
        max_characters=100,
    )

    chunks = chunk_text(
        extracted, "table", DocumentType.RESUME, owner_id="owner", config=config
    )
    row_chunks = [chunk for chunk in chunks if chunk.table_row_index == 1]

    assert len(row_chunks) > 1
    assert all(chunk.table_header == "Details" for chunk in row_chunks)
    assert all(chunk.estimated_token_count <= config.max_size for chunk in row_chunks)
    canonical = extracted.pages[0][1]
    for previous, current in zip(row_chunks, row_chunks[1:]):
        assert previous.source_end_offset <= current.source_start_offset
        assert not canonical[
            previous.source_end_offset:current.source_start_offset
        ].strip()


def test_empty_docx_and_empty_text_produce_no_chunks() -> None:
    document = DocxDocument()
    output = BytesIO()
    document.save(output)

    assert chunk_text(
        extract("empty.docx", output.getvalue()),
        "empty",
        DocumentType.RESUME,
        owner_id="owner",
    ) == []
    assert chunk_text(
        [(None, " \n\t ")], "empty", DocumentType.RESUME, owner_id="owner"
    ) == []


def test_structured_chunking_enforces_estimated_max_and_preserves_source_spans() -> None:
    source = "One sentence. " * 120 + "A" * 1400
    config = ChunkingConfig(
        target_size=80,
        overlap=10,
        max_size=100,
        min_size=20,
        max_characters=120,
    )

    chunks = chunk_text(
        [(None, source)], "long", DocumentType.RESUME, owner_id="owner", config=config
    )

    assert len(chunks) > 2
    assert all(chunk.estimated_token_count <= config.max_size for chunk in chunks)
    assert all(len(chunk.text) <= config.max_characters for chunk in chunks)
    assert all(
        source[chunk.start_offset:chunk.end_offset] == chunk.text
        for chunk in chunks
    )
    assert all(
        chunk.source_start_offset == chunk.start_offset
        and chunk.source_end_offset == chunk.end_offset
        for chunk in chunks
    )
    covered = {
        offset
        for chunk in chunks
        for offset in range(chunk.start_offset, chunk.end_offset)
    }
    assert all(index in covered for index, character in enumerate(source) if not character.isspace())
    assert chunks[0].text.endswith(".")
    assert chunks[0].chunk_sequence == 1


def test_chunk_text_reconstructs_exact_source_without_overlap() -> None:
    source = "abcdefghijklmnopqrstuvwxyz"
    config = ChunkingConfig(
        target_size=4,
        overlap=0,
        max_size=4,
        min_size=1,
        max_characters=8,
    )

    chunks = chunk_text(
        [(None, source)], "reconstruct", DocumentType.RESUME,
        owner_id="owner", config=config,
    )

    assert len(chunks) > 1
    assert "".join(chunk.text for chunk in chunks) == source
    assert [
        source[chunk.source_start_offset:chunk.source_end_offset]
        for chunk in chunks
    ] == [chunk.text for chunk in chunks]
    assert all(
        previous.source_end_offset == current.source_start_offset
        for previous, current in zip(chunks, chunks[1:])
    )


def test_overlapping_chunks_cover_source_without_unrelated_repetition() -> None:
    source = "alpha beta gamma delta epsilon zeta eta theta"
    config = ChunkingConfig(
        target_size=5,
        overlap=2,
        max_size=6,
        min_size=1,
        max_characters=16,
    )

    chunks = chunk_text(
        [(None, source)], "coverage", DocumentType.RESUME,
        owner_id="owner", config=config,
    )

    assert len(chunks) > 1
    assert all(
        source[chunk.source_start_offset:chunk.source_end_offset] == chunk.text
        for chunk in chunks
    )
    assert all(
        previous.source_start_offset < current.source_start_offset
        and previous.source_end_offset < current.source_end_offset
        for previous, current in zip(chunks, chunks[1:])
    )
    covered = {
        offset
        for chunk in chunks
        for offset in range(chunk.source_start_offset, chunk.source_end_offset)
    }
    assert all(index in covered for index, character in enumerate(source) if not character.isspace())


def test_configured_overlap_uses_word_boundaries() -> None:
    source = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda"
    config = ChunkingConfig(
        target_size=8,
        overlap=2,
        max_size=10,
        min_size=2,
        max_characters=30,
    )

    chunks = chunk_text(
        [(None, source)], "overlap", DocumentType.RESUME, owner_id="owner", config=config
    )

    assert len(chunks) > 2
    assert all(
        chunk.source_start_offset == 0
        or source[chunk.source_start_offset - 1].isspace()
        for chunk in chunks
    )
    assert chunks[0].text.endswith("gamma")
    assert chunks[1].text.startswith("gamma")


def test_text_overlap_does_not_repeat_section_headings() -> None:
    source = "PROFESSIONAL EXPERIENCE\n" + "Built reliable Python services. " * 80
    config = ChunkingConfig(
        target_size=40,
        overlap=10,
        max_size=50,
        min_size=10,
        max_characters=100,
    )

    chunks = chunk_text(
        [(None, source)], "heading-overlap", DocumentType.RESUME,
        owner_id="owner", config=config,
    )

    assert len(chunks) > 2
    assert sum("PROFESSIONAL EXPERIENCE" in chunk.text for chunk in chunks) == 1


def test_overlap_does_not_repeat_an_oversized_indivisible_word() -> None:
    source = "start " + "x" * 600 + " tail"
    config = ChunkingConfig(
        target_size=10,
        overlap=5,
        max_size=20,
        min_size=2,
        max_characters=30,
    )

    chunks = chunk_text(
        [(None, source)], "long-word", DocumentType.RESUME, owner_id="owner", config=config
    )

    assert len(chunks) > 5
    for previous, current in zip(chunks, chunks[1:]):
        overlap_text = source[current.source_start_offset:previous.source_end_offset]
        assert estimate_token_count(overlap_text) <= config.overlap + 1


def test_chunk_ids_and_version_are_deterministic_for_identical_configuration() -> None:
    source = "word " * 300
    config = ChunkingConfig(
        target_size=50,
        overlap=5,
        max_size=60,
        min_size=10,
        chunker_version="test-v2",
    )

    first = chunk_text(
        [(None, source)], "stable", DocumentType.RESUME, owner_id="owner", config=config
    )
    repeated = chunk_text(
        [(None, source)], "stable", DocumentType.RESUME, owner_id="owner", config=config
    )

    assert [chunk.id for chunk in first] == [chunk.id for chunk in repeated]
    assert [chunk.text for chunk in first] == [chunk.text for chunk in repeated]
    assert all(chunk.chunker_version == "test-v2" for chunk in first)
    assert [chunk.chunk_sequence for chunk in first] == list(range(1, len(first) + 1))


@pytest.mark.parametrize(
    ("target_size", "overlap", "max_size", "min_size", "max_characters"),
    [
        (0, 60, 600, 80, 900),
        (450, -1, 600, 80, 900),
        (450, 60, 0, 80, 900),
        (450, 600, 600, 80, 900),
        (450, 450, 600, 80, 900),
        (601, 60, 600, 80, 900),
        (450, 60, 600, 451, 900),
        (450, 60, 600, 601, 900),
        (450, 60, 600, 80, 0),
    ],
)
def test_chunking_configuration_rejects_invalid_values(
    target_size: int,
    overlap: int,
    max_size: int,
    min_size: int,
    max_characters: int,
) -> None:
    with pytest.raises(ValueError, match="Invalid chunking configuration"):
        ChunkingConfig(
            target_size=target_size,
            overlap=overlap,
            max_size=max_size,
            min_size=min_size,
            max_characters=max_characters,
        )


def test_extraction_rejects_malformed_pdf_without_suppressing_error() -> None:
    with pytest.raises(DocumentValidationError, match="Invalid or malformed PDF"):
        extract("broken.pdf", b"%PDF-1.7\nbroken")


def test_settings_reject_chunk_sizes_that_exceed_the_maximum() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, chunk_target_size=601)


def test_chunking_rejects_an_unsupported_counting_strategy() -> None:
    with pytest.raises(ValueError, match="Invalid chunking configuration"):
        ChunkingConfig(counting_strategy="titan-exact")
