# SkillBridge AI Architecture

This diagram describes the current prototype architecture. It distinguishes implemented components from infrastructure that remains on the roadmap.

## High-level architecture

```mermaid
flowchart TD
    Candidate["Candidate"]
    UI["React + TypeScript + Vite<br/>Web application"]
    API["Python + FastAPI<br/>REST API"]
    Validation["Request validation<br/>Ownership and document-version checks"]
    Processing["Document processing<br/>PDF / DOCX / TXT extraction"]
    Chunks["Document sections and chunks<br/>Filename, section, chunk metadata"]
    Workflow["Analysis and conversation workflows"]
    Provider{"Provider abstraction"}
    Mock["Deterministic mock provider<br/>Illustrative, not AI"]
    Bedrock["Amazon Bedrock Converse API<br/>Boto3 · Amazon Nova Lite"]
    Output["Structured output validation<br/>Safe error handling"]
    Retrieval["BM25 lexical retrieval<br/>Top relevant chunks per document"]
    Context["Bounded question context<br/>Source metadata and excerpts"]
    Memory["In-memory prototype state"]
    Result["Analysis results and follow-up answers"]

    Candidate --> UI
    UI -->|"Upload documents / select job / ask question"| API
    API --> Validation
    Validation --> Processing
    Processing --> Chunks
    Chunks --> Workflow
    Validation <--> Memory
    Workflow -->|"Structured job analysis"| Provider
    Workflow -->|"Follow-up question"| Retrieval
    Retrieval --> Context
    Context --> Provider
    Provider --> Mock
    Provider --> Bedrock
    Mock --> Output
    Bedrock --> Output
    Output -->|"Validated response"| API
    API --> Result
    Result --> UI
```

## Current implementation notes

- **Frontend:** React, TypeScript and Vite.
- **Backend:** Python and FastAPI.
- **Document inputs:** PDF, DOCX and UTF-8 TXT.
- **Provider layer:** deterministic mock provider and Amazon Bedrock Converse adapter using Boto3.
- **LLM model:** Amazon Nova Lite, configured as `amazon.nova-lite-v1:0`.
- **Retrieval:** BM25 lexical retrieval for conversational context. The current prototype does not use embeddings or a vector database.
- **Analysis:** sends the selected documents' extracted text together with chunk-addressed resume evidence and a structured output contract.
- **Conversation:** retrieves relevant chunks from validated, selected documents and bounds the supplied context.
- **State:** in-memory and process-local. This is not durable or multi-worker storage.
- **Identity:** development identity handling only; it is not production authentication.

## Important interpretation

The mock provider exists to demonstrate the end-to-end application workflow without invoking an external model. Its comparisons and chat responses are illustrative and must not be presented as genuine AI analysis.

The Bedrock provider is implemented, but live synthetic validation achieved partial success: four of five cases passed automated validation and the fifth failed application validation. This does not establish semantic accuracy.

## Production architecture direction

The following are roadmap items, not claims about the current implementation:

- PostgreSQL for persistent application data.
- Secure object storage and explicit document retention/deletion controls.
- Real authentication and authorization.
- Durable background jobs and multi-worker-safe coordination.
- Hybrid lexical and embedding-based retrieval, with an evaluated vector store if justified.
- Monitoring, tracing, auditability, model-quality evaluation and cost controls.
- Production deployment, secrets management, backup and recovery.

