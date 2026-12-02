import pytest

from app.ingestion import chunk_text, normalize_text
from app.models import DocumentType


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
