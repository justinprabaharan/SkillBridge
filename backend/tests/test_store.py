from app.models import Chunk, DocumentType
from app.store import ChunkStore


def test_search_filters_by_document_type() -> None:
    store = ChunkStore()
    store.add(
        [
            Chunk(
                id="resume-1",
                document_id="r",
                owner_id="owner-1",
                document_type=DocumentType.RESUME,
                text="Python engineer",
            ),
            Chunk(
                id="job-1",
                document_id="j",
                owner_id="owner-1",
                document_type=DocumentType.JOB,
                text="Python engineer",
            ),
        ]
    )
    assert [
        chunk.id
        for chunk in store.search(
            "Python",
            document_type=DocumentType.RESUME,
            owner_id="owner-1",
        )
    ] == ["resume-1"]


def test_search_and_delete_are_owner_scoped() -> None:
    store = ChunkStore()
    store.add(
        [
            Chunk(
                id="owner-1-resume",
                document_id="shared-id",
                owner_id="owner-1",
                document_type=DocumentType.RESUME,
                text="Python engineer",
            ),
            Chunk(
                id="owner-2-resume",
                document_id="shared-id",
                owner_id="owner-2",
                document_type=DocumentType.RESUME,
                text="Python engineer",
            ),
        ]
    )

    store.delete_document("shared-id", owner_id="owner-1")

    assert [
        chunk.id for chunk in store.search("Python", owner_id="owner-1")
    ] == []
    assert [
        chunk.id for chunk in store.search("Python", owner_id="owner-2")
    ] == ["owner-2-resume"]
