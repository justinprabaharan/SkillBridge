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


def test_search_can_scope_to_one_document() -> None:
    store = ChunkStore()
    store.add(
        [
            Chunk(
                id="resume-1-chunk",
                document_id="resume-1",
                owner_id="owner-1",
                document_type=DocumentType.RESUME,
                text="Python engineer",
            ),
            Chunk(
                id="resume-2-chunk",
                document_id="resume-2",
                owner_id="owner-1",
                document_type=DocumentType.RESUME,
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
            document_id="resume-2",
        )
    ] == ["resume-2-chunk"]


def test_search_ranks_relevant_chunks_and_excludes_unmatched_chunks() -> None:
    store = ChunkStore()
    store.add([
        Chunk(id="irrelevant", document_id="r", owner_id="owner", document_type=DocumentType.RESUME,
              text="Managed marketing campaigns and budgets."),
        Chunk(id="weak", document_id="r", owner_id="owner", document_type=DocumentType.RESUME,
              text="Used Python for reports."),
        Chunk(id="strong", document_id="r", owner_id="owner", document_type=DocumentType.RESUME,
              text="Built Python APIs and maintained Python services."),
        Chunk(id="other", document_id="other", owner_id="owner", document_type=DocumentType.RESUME,
              text="Python APIs Python APIs"),
        Chunk(id="private", document_id="r", owner_id="another", document_type=DocumentType.RESUME,
              text="Python APIs Python APIs"),
    ])
    results = store.search("Python APIs", owner_id="owner", document_id="r", document_type=DocumentType.RESUME)
    assert [chunk.id for chunk in results] == ["strong", "weak"]
    assert store.search("Kubernetes", owner_id="owner", document_id="r") == []
