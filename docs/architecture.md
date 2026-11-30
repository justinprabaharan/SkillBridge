# Architecture

The system has a React/Vite frontend and a FastAPI backend. Backend business logic is separated into ingestion, retrieval, model schemas, configuration, identity, and provider modules. Documents and chunks carry an internal owner ID that is excluded from API responses. Listing, analysis, chat retrieval, and deletion are scoped to the current owner; the retrieval store requires an owner ID for every search and deletion.

There is no authentication system in this milestone. The FastAPI identity dependency currently uses the `X-Development-User` header (defaulting to `development-user`) only when `ENVIRONMENT=development`; it returns `503` in other environments. This is an isolated development identity seam, not authentication: a caller can select any development owner. Replace the dependency with a verified authenticated principal before shared or production use.

Uploads are limited by `MAX_UPLOAD_SIZE_MB` (default 10 MiB, minimum 1 MiB) and read at most the configured limit plus one byte before being rejected. Extraction also applies `MAX_PDF_PAGES` (100), `MAX_DOCX_EXPANDED_SIZE_BYTES` (50 MiB), `MAX_DOCX_ENTRY_SIZE_BYTES` (10 MiB), `MAX_DOCX_ARCHIVE_ENTRIES` (1000), and `MAX_EXTRACTED_TEXT_CHARS` (1,000,000). These limits are configurable through the existing Pydantic settings/environment mechanism and must remain internally consistent (for example, an entry cannot exceed the archive limit). DOCX ZIP metadata is checked before `python-docx` parses it; no archive members are extracted to the filesystem. Only PDF, DOCX, and UTF-8 TXT are accepted. Extension checks precede extraction; PDF signatures and DOCX package structure are checked, encrypted files are rejected, and malformed or over-limit inputs return controlled validation errors rather than truncated text. The multipart parser may spool request bodies before the route reads `UploadFile`; this is not a full network-level request-body limit.

Analysis explicitly takes a selected job in the path and `resume_id` as a query parameter. Both must be owned by the current development identity and have the expected document type. Retrieval is filtered to that exact resume, so another resume belonging to the same owner is not mixed into its evidence. Chat requests also identify a `resume_id`; an optional `job_id` is checked for owner and type. These are request-time associations, not durable relationship records.

The current process-local store is deliberately replaceable and is not durable. Deleting a document removes its entry from the in-process document dictionary and its chunks from `ChunkStore`. It does not securely erase Python memory, guarantee cleanup of multipart temporary spooling or operating-system artifacts, or provide deletion from durable stores or backups; none exist in this prototype. Restarting the process loses all current document and chunk state.

The parser limits bound accepted input size, page/entry counts, decompressed DOCX size, and extracted text, but they do not enforce a parser wall-clock timeout or hard memory/CPU limit. Parsing is synchronous work invoked from the async upload route, so a slow parser can block the application event loop. Hard termination and OS-enforced resource limits require a separate worker process/container or equivalent deployment isolation with a deadline, memory/CPU quotas, and termination/recycling policy. A thread/future timeout alone would not stop a parser already running.

The V1 analysis flow is:

```text
Browser -> FastAPI -> upload validation/extraction
                  -> selected resume + selected job scope
                  -> bounded evidence retrieval
                  -> Bedrock Converse or mock provider
                  -> Pydantic-validated structured analysis
                  -> deterministic Python skill score + evidence
```

Owner filtering is a code-level isolation boundary for this development prototype; the development identity is spoofable and does not make the application safe for multiple real users. Parser process isolation, malware scanning, durable storage, and production authentication remain future work.

## Privacy, deletion, and retention

The backend stores documents and chunks only in process memory. A successful `DELETE /api/documents/{document_id}` currently guarantees removal from the process-local document map and removal of chunks for that document and owner from the in-process `ChunkStore`. It does not guarantee secure memory erasure, removal of data potentially spooled while parsing multipart requests, deletion from logs or external systems, or any backup/replica cleanup. The process has no durable document store, vector index, or backup mechanism today; all in-memory documents and chunks are lost on process restart.

Before adding durable storage, deletion must cover source objects, metadata, chunks/vectors, caches and replicas, and backups under an approved policy. The design must document propagation and verification, asynchronous deletion states if applicable, and evidence that does not retain deleted document content. Retention duration, consent requirements, and whether document contents may be sent to a third-party model remain project-owner decisions; this architecture does not assume a duration or consent policy.
