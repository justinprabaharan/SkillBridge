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
