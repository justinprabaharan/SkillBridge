from io import BytesIO
import zipfile

import fitz
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
import pytest

import app.main as api
import app.identity as identity
from app.config import Settings
from app.store import ChunkStore


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(api, "documents", {})
    monkeypatch.setattr(api, "chunks", ChunkStore())
    return TestClient(api.app)


def make_pdf(text: str) -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    return document.tobytes()


def make_docx(text: str) -> bytes:
    document = DocxDocument()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("resume.txt", b"Python engineer with cloud experience"),
        ("resume.pdf", make_pdf("Python engineer with cloud experience")),
        ("resume.docx", make_docx("Python engineer with cloud experience")),
    ],
    ids=["txt", "pdf", "docx"],
)
def test_valid_uploads_return_documents_without_owner_metadata(
    client: TestClient,
    filename: str,
    content: bytes,
) -> None:
    response = client.post(
        "/api/documents/resume",
        files={"file": (filename, content)},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["filename"] == filename
    assert result["chunks"]
    assert "owner_id" not in result
    assert "owner_id" not in result["chunks"][0]


def test_oversized_upload_is_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api.settings, "max_upload_size_mb", 1)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.txt", b"x" * (1024 * 1024 + 1))},
    )

    assert response.status_code == 413
    assert "configured size limit" in response.json()["detail"]


def test_empty_upload_is_rejected(client: TestClient) -> None:
    response = client.post("/api/documents/resume", files={"file": ("empty.txt", b"")})

    assert response.status_code == 422
    assert response.json()["detail"] == "Uploaded file is empty."


def test_invalid_utf8_text_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.txt", b"Python\xff engineer")},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "TXT files must contain valid UTF-8 text."


def test_unsupported_extension_is_rejected_before_extraction(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def extraction_must_not_run(*args: object, **kwargs: object) -> None:
        pytest.fail("Unsupported files must not reach extraction.")

    monkeypatch.setattr(api, "extract_text", extraction_must_not_run)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.exe", b"not a document")},
    )

    assert response.status_code == 415


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("resume.pdf", b"%PDF-1.7\nnot a valid PDF"),
        ("resume.pdf", b"plain text renamed to PDF"),
        ("resume.docx", b"PK\x03\x04not a valid office archive"),
        ("resume.docx", b"not a DOCX file"),
    ],
    ids=["malformed-pdf", "mismatched-pdf", "malformed-docx-zip", "mismatched-docx"],
)
def test_malformed_or_mismatched_documents_are_rejected(
    client: TestClient,
    filename: str,
    content: bytes,
) -> None:
    response = client.post(
        "/api/documents/resume",
        files={"file": (filename, content)},
    )

    assert response.status_code == 422
    assert "Traceback" not in response.text
    assert "backend" not in response.text.lower()


def test_text_without_extractable_content_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.txt", b" \n\t ")},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "No readable text was found in the document."


def upload(client: TestClient, endpoint: str, owner: str, text: str) -> dict[str, object]:
    response = client.post(
        endpoint,
        headers={"X-Development-User": owner},
        files={"file": ("document.txt", text.encode("utf-8"))},
    )
    assert response.status_code == 200
    return response.json()


def test_list_analysis_retrieval_and_deletion_are_owner_scoped(client: TestClient) -> None:
    resume_one = upload(
        client,
        "/api/documents/resume",
        "owner-one",
        "Python engineer with Azure and logistics experience",
    )
    job_one = upload(
        client,
        "/api/documents/jobs",
        "owner-one",
        "Python developer role with logistics requirements",
    )
    resume_two = upload(
        client,
        "/api/documents/resume",
        "owner-two",
        "Python engineer with AWS and healthcare experience",
    )
    job_two = upload(
        client,
        "/api/documents/jobs",
        "owner-two",
        "Python developer role with healthcare requirements",
    )

    owner_two_documents = client.get(
        "/api/documents",
        headers={"X-Development-User": "owner-two"},
    ).json()
    assert {document["id"] for document in owner_two_documents} == {
        resume_two["id"],
        job_two["id"],
    }

    analysis = client.post(
        f"/api/analysis/{job_two['id']}",
        headers={"X-Development-User": "owner-two"},
    )
    assert analysis.status_code == 200
    assert {item["document_id"] for item in analysis.json()["evidence"]} == {resume_two["id"]}

    chat = client.post(
        "/api/chat",
        headers={"X-Development-User": "owner-two"},
        json={"question": "Python experience"},
    )
    assert chat.status_code == 200
    assert {item["document_id"] for item in chat.json()["evidence"]} == {resume_two["id"]}

    assert client.post(
        f"/api/analysis/{job_one['id']}",
        headers={"X-Development-User": "owner-two"},
    ).status_code == 404
    assert client.delete(
        f"/api/documents/{resume_one['id']}",
        headers={"X-Development-User": "owner-two"},
    ).status_code == 404

    owner_one_documents = client.get(
        "/api/documents",
        headers={"X-Development-User": "owner-one"},
    ).json()
    assert {document["id"] for document in owner_one_documents} == {
        resume_one["id"],
        job_one["id"],
    }
    owner_one_analysis = client.post(
        f"/api/analysis/{job_one['id']}",
        headers={"X-Development-User": "owner-one"},
    )
    assert {
        item["document_id"] for item in owner_one_analysis.json()["evidence"]
    } == {resume_one["id"]}

    assert client.delete(
        f"/api/documents/{resume_two['id']}",
        headers={"X-Development-User": "owner-two"},
    ).status_code == 204
    assert client.get(
        "/api/documents",
        headers={"X-Development-User": "owner-two"},
    ).json() == [job_two]


def test_development_identity_fails_closed_outside_development(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(identity, "get_settings", lambda: Settings(environment="production"))

    response = client.get("/api/documents")

    assert response.status_code == 503
    assert response.json()["detail"] == "Authenticated identity is not configured."


def test_malformed_docx_archive_with_document_entries_is_rejected(client: TestClient) -> None:
    malformed = BytesIO()
    with zipfile.ZipFile(malformed, "w") as archive:
        archive.writestr("[Content_Types].xml", "not xml")
        archive.writestr("word/document.xml", "not xml")

    response = client.post(
        "/api/documents/resume",
        files={"file": ("broken.docx", malformed.getvalue())},
    )

    assert response.status_code == 422
    assert "Traceback" not in response.text
