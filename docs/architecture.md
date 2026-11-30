# Architecture

The system has a React/Vite frontend and a FastAPI backend. Backend business logic is separated into ingestion, retrieval, model schemas, configuration, identity, and provider modules. Documents and chunks carry an internal owner ID that is excluded from API responses. Listing, analysis, chat retrieval, and deletion are scoped to the current owner; the retrieval store requires an owner ID for every search and deletion.

There is no authentication system in this milestone. The FastAPI identity dependency currently uses the `X-Development-User` header (defaulting to `development-user`) only when `ENVIRONMENT=development`; it returns `503` in other environments. This is an isolated development identity seam, not authentication: a caller can select any development owner. Replace the dependency with a verified authenticated principal before shared or production use.

Uploads are limited by `MAX_UPLOAD_SIZE_MB` (default 10 MiB, minimum 1 MiB) and read at most the configured limit plus one byte before being rejected. Only PDF, DOCX, and UTF-8 TXT are accepted. Extension checks precede extraction; PDF signatures and DOCX ZIP package structure are checked, encrypted PDF/DOCX files are rejected, and empty or malformed documents return controlled validation errors. The multipart parser may spool request bodies before the route reads `UploadFile`; this is not a full network-level request-body limit.

The intended production flow is:

```text
Browser -> FastAPI -> validation/extraction -> chunk/index adapter
                                      -> provider adapter (Bedrock Converse or Anthropic)
                                      -> structured response + evidence
```

The current process-local store is deliberately replaceable and is not durable. Owner filtering is a code-level isolation boundary for this development prototype; the development identity is spoofable and does not make the application safe for multiple real users. Parser isolation, page/expanded-archive/extracted-text limits, malware scanning, durable storage, and production authentication remain future work.
