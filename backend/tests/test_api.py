from io import BytesIO
import json
import logging
import struct
import zipfile

import fitz
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
import pytest

import app.main as api
import app.identity as identity
from app.config import Settings
from app.analysis import AnalysisOutputError
from app.providers import GenerationResult, ProviderError
from app.store import ChunkStore


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(api, "documents", {})
    monkeypatch.setattr(api, "chunks", ChunkStore())
    return TestClient(api.app)


def make_pdf(text: str, page_count: int = 1) -> bytes:
    document = fitz.open()
    for _ in range(page_count):
        page = document.new_page()
        page.insert_text((72, 72), text)
    return document.tobytes()


def make_docx(text: str) -> bytes:
    document = DocxDocument()
    document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def make_docx_archive(entries: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return output.getvalue()


def underreport_docx_entry_size(content: bytes, entry_name: str, size: int) -> bytes:
    data = bytearray(content)
    encoded_name = entry_name.encode("utf-8")
    with zipfile.ZipFile(BytesIO(content)) as archive:
        info = archive.getinfo(entry_name)
        local_name_length, _ = struct.unpack_from(
            "<HH", data, info.header_offset + 26
        )
        local_name_start = info.header_offset + 30
        assert data[local_name_start:local_name_start + local_name_length] == encoded_name
        struct.pack_into("<I", data, info.header_offset + 22, size)

        cursor = archive.start_dir
        while data[cursor:cursor + 4] == b"PK\x01\x02":
            name_length, extra_length, comment_length = struct.unpack_from(
                "<HHH", data, cursor + 28
            )
            name_start = cursor + 46
            if data[name_start:name_start + name_length] == encoded_name:
                struct.pack_into("<I", data, cursor + 24, size)
                break
            cursor += 46 + name_length + extra_length + comment_length
        else:
            raise AssertionError(f"Central directory entry not found: {entry_name}")
    return bytes(data)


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


def test_excessive_pdf_page_count_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api.settings, "max_pdf_pages", 1)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.pdf", make_pdf("Python experience", page_count=2))},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "PDF exceeds the configured page limit of 1."


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("resume.txt", b"x" * 11),
        ("resume.pdf", make_pdf("Python experience " * 10)),
        ("resume.docx", make_docx("Python experience " * 10)),
    ],
    ids=["txt", "pdf", "docx"],
)
def test_excessive_extracted_text_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    content: bytes,
) -> None:
    monkeypatch.setattr(api.settings, "max_extracted_text_chars", 10)

    response = client.post(
        "/api/documents/resume",
        files={"file": (filename, content)},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Extracted text exceeds the configured limit of 10 characters."
    )


def test_text_at_configured_limit_is_accepted(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "Python engineer"
    monkeypatch.setattr(api.settings, "max_extracted_text_chars", len(text))

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.txt", text.encode("utf-8"))},
    )

    assert response.status_code == 200


def test_pdf_at_configured_page_limit_is_accepted(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api.settings, "max_pdf_pages", 2)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.pdf", make_pdf("Python experience", page_count=2))},
    )

    assert response.status_code == 200


def test_docx_expanded_archive_at_configured_limit_is_accepted(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = make_docx("Python engineer")
    with zipfile.ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        expanded_size = sum(entry.file_size for entry in entries)
        largest_entry = max(entry.file_size for entry in entries)
        entry_count = len(entries)
    monkeypatch.setattr(api.settings, "max_docx_expanded_size_bytes", expanded_size)
    monkeypatch.setattr(api.settings, "max_docx_entry_size_bytes", largest_entry)
    monkeypatch.setattr(api.settings, "max_docx_archive_entries", entry_count)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", content)},
    )

    assert response.status_code == 200


def test_oversized_docx_expanded_archive_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = make_docx_archive(
        {
            "[Content_Types].xml": b"x" * 80,
            "word/document.xml": b"x" * 80,
        }
    )
    monkeypatch.setattr(api.settings, "max_docx_expanded_size_bytes", 100)
    monkeypatch.setattr(api.settings, "max_docx_entry_size_bytes", 100)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", content)},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "DOCX archive exceeds the configured expanded-size limit."
    )


def test_docx_inconsistent_entry_size_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = make_docx("x" * 10000)
    with zipfile.ZipFile(BytesIO(content)) as archive:
        expanded_size = sum(entry.file_size for entry in archive.infolist())
        largest_entry = max(entry.file_size for entry in archive.infolist())
    content = underreport_docx_entry_size(content, "word/document.xml", 1)
    monkeypatch.setattr(api.settings, "max_docx_expanded_size_bytes", expanded_size - 1)
    monkeypatch.setattr(api.settings, "max_docx_entry_size_bytes", largest_entry)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", content)},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid or malformed DOCX file."


def test_docx_archive_entry_count_is_limited(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = {
        "[Content_Types].xml": b"content",
        "word/document.xml": b"document",
        **{f"custom/{index}.xml": b"x" for index in range(3)},
    }
    monkeypatch.setattr(api.settings, "max_docx_archive_entries", 4)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", make_docx_archive(entries))},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "DOCX archive exceeds the configured entry-count limit."
    )


def test_docx_individual_entry_size_is_limited(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = make_docx_archive(
        {
            "[Content_Types].xml": b"x" * 80,
            "word/document.xml": b"x" * 20,
        }
    )
    monkeypatch.setattr(api.settings, "max_docx_entry_size_bytes", 50)

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", content)},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "DOCX archive contains an entry above the configured size limit."
    )


def test_suspicious_docx_archive_path_is_rejected(client: TestClient) -> None:
    content = make_docx_archive(
        {
            "[Content_Types].xml": b"content",
            "word/document.xml": b"document",
            "../outside.xml": b"outside",
        }
    )

    response = client.post(
        "/api/documents/resume",
        files={"file": ("resume.docx", content)},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "DOCX archive contains suspicious entries."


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


def test_list_analysis_retrieval_and_deletion_are_owner_scoped(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts: list[dict[str, object]] = []

    class Provider:
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            data = json.loads(user_prompt)
            prompts.append(data)
            return GenerationResult(json.dumps({
                "requirements": [{
                    "skill": "Python", "normalized_skill": "python",
                    "importance": "required", "description": "Python",
                    "classification": "full", "evidence": "Python",
                    "explanation": "Python is mentioned.",
                }],
                "resume_recommendations": [], "skills_to_develop": [],
            }))

    monkeypatch.setattr(api, "provider", Provider())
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
    alternate_resume = upload(
        client,
        "/api/documents/resume",
        "owner-two",
        "Java engineer with Terraform and database experience",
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
        alternate_resume["id"],
        job_two["id"],
    }

    analysis = client.post(
        f"/api/analysis/{job_two['id']}",
        headers={"X-Development-User": "owner-two"},
        params={"resume_id": resume_two["id"]},
    )
    assert analysis.status_code == 200
    assert analysis.json()["resume_id"] == resume_two["id"]
    assert prompts[-1]["resume"] == "Python engineer with AWS and healthcare experience"
    assert prompts[-1]["job_description"] == "Python developer role with healthcare requirements"

    chat = client.post(
        "/api/chat",
        headers={"X-Development-User": "owner-two"},
        json={
            "question": "Python experience",
            "resume_id": resume_two["id"],
            "job_id": job_two["id"],
        },
    )
    assert chat.status_code == 200
    assert {item["document_id"] for item in chat.json()["evidence"]} == {resume_two["id"]}

    assert client.post(
        f"/api/analysis/{job_one['id']}",
        headers={"X-Development-User": "owner-two"},
        params={"resume_id": resume_two["id"]},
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
        params={"resume_id": resume_one["id"]},
    )
    assert owner_one_analysis.status_code == 200
    assert owner_one_analysis.json()["resume_id"] == resume_one["id"]
    assert prompts[-1]["resume"] == "Python engineer with Azure and logistics experience"

    assert client.delete(
        f"/api/documents/{resume_two['id']}",
        headers={"X-Development-User": "owner-two"},
    ).status_code == 204
    assert client.get(
        "/api/documents",
        headers={"X-Development-User": "owner-two"},
    ).json() == [alternate_resume, job_two]


def test_analysis_requires_owned_resume_and_correct_document_types(client: TestClient) -> None:
    resume = upload(client, "/api/documents/resume", "owner-one", "Python engineer")
    job = upload(client, "/api/documents/jobs", "owner-one", "Python developer role")
    other_resume = upload(client, "/api/documents/resume", "owner-two", "Python engineer")
    other_job = upload(client, "/api/documents/jobs", "owner-two", "Python developer role")

    headers = {"X-Development-User": "owner-one"}
    assert client.post(
        f"/api/analysis/{job['id']}",
        headers=headers,
    ).status_code == 422
    assert client.post(
        f"/api/analysis/{job['id']}",
        headers=headers,
        params={"resume_id": job["id"]},
    ).status_code == 404
    assert client.post(
        f"/api/analysis/{resume['id']}",
        headers=headers,
        params={"resume_id": resume["id"]},
    ).status_code == 404
    assert client.post(
        f"/api/analysis/{job['id']}",
        headers=headers,
        params={"resume_id": other_resume["id"]},
    ).status_code == 404
    assert client.post(
        f"/api/analysis/{other_job['id']}",
        headers=headers,
        params={"resume_id": resume["id"]},
    ).status_code == 404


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


def analyze_with_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch, provider: object):
    monkeypatch.setattr(api, "provider", provider)
    resume = upload(client, "/api/documents/resume", "owner", "Python engineer")
    job = upload(client, "/api/documents/jobs", "owner", "Python developer")
    return client.post(
        f"/api/analysis/{job['id']}",
        params={"resume_id": resume["id"]},
        headers={"X-Development-User": "owner"},
    )


def test_provider_error_is_logged_with_traceback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    class Provider:
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            raise ProviderError("Bedrock request failed.")

    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = analyze_with_provider(client, monkeypatch, Provider())

    assert response.status_code == 502
    assert response.json()["detail"] == "Analysis provider failed."
    record = caplog.records[-1]
    assert "Bedrock request failed." in record.getMessage()
    assert record.exc_info is not None


def test_validation_error_logs_only_locations_and_types(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    class Provider:
        def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
            return GenerationResult(json.dumps({
                "requirements": [{"skill": "SECRET-RESUME-VALUE", "importance": 12345}],
                "resume_recommendations": [], "skills_to_develop": [],
            }))

    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = analyze_with_provider(client, monkeypatch, Provider())

    assert response.status_code == 502
    assert response.json()["detail"] == "Analysis provider returned invalid output."
    record = caplog.records[-1]
    message = record.getMessage()
    assert "requirements.0" in message
    assert "json_error_category" in message
    assert "schema_validation" in message
    assert "expected_top_level_keys" in message
    assert "actual_top_level_keys" in message
    assert "SECRET-RESUME-VALUE" not in message
    assert "12345" not in message
    assert record.exc_info is None


def test_generic_analysis_value_error_does_not_log_message(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AnalysisOutputError("Invalid analysis output.") from ValueError("SECRET-MODEL-TEXT")

    monkeypatch.setattr(api, "analyze_documents", fail)
    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = analyze_with_provider(client, monkeypatch, object())

    assert response.status_code == 502
    assert response.json()["detail"] == "Analysis provider returned invalid output."
    record = caplog.records[-1]
    assert "ValueError" in record.getMessage()
    assert "stage=analysis_output_processing" in record.getMessage()
    assert "SECRET-MODEL-TEXT" not in caplog.text
    assert record.exc_info is None
