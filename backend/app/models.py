from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, StringConstraints, model_validator


class DocumentType(StrEnum):
    RESUME = "resume"
    JOB = "job"


class Chunk(BaseModel):
    id: str
    document_id: str
    owner_id: str = Field(min_length=1, exclude=True)
    document_type: DocumentType
    text: str
    chunk_sequence: int = Field(default=1, ge=1)
    chunker_version: str = "structure-recursive-v1"
    counting_strategy: str = "unicode_word_piece_estimate_v1"
    estimated_token_count: int = Field(default=0, ge=0)
    page_number: int | None = None
    section: str | None = None
    section_type: Literal[
        "professional_experience", "personal_projects", "education",
        "certifications", "skills", "other",
    ] | None = None
    filename: str | None = None
    source_block_type: str | None = None
    table_id: str | None = None
    table_row_index: int | None = None
    table_header: str | None = None
    source_start_offset: int = Field(default=0, ge=0)
    source_end_offset: int | None = Field(default=None, ge=0)
    start_offset: int = Field(default=0, exclude=True)
    end_offset: int | None = Field(default=None, exclude=True)


class IndexingStatus(BaseModel):
    status: Literal["not_requested", "pending", "indexed", "partial", "failed"]
    expected_chunks: int = Field(ge=0)
    indexed_chunks: int = Field(ge=0)
    retryable: bool


class Document(BaseModel):
    id: str
    owner_id: str = Field(min_length=1, exclude=True)
    filename: str
    document_type: DocumentType
    content_type: str
    created_at: datetime
    chunks: list[Chunk] = Field(default_factory=list)


class DocumentUploadResponse(Document):
    indexing: IndexingStatus


class Evidence(BaseModel):
    chunk_id: str
    document_id: str
    filename: str
    page_number: int | None = None
    section: str | None = None
    section_type: Literal[
        "professional_experience", "personal_projects", "education",
        "certifications", "skills", "other",
    ] | None = None
    quote: str
    source: str


EvidenceType = Literal["direct", "partial"]


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    document_id: StrictStr = Field(validation_alias="source_document_id")
    chunk_id: StrictStr
    start_offset: StrictInt = Field(ge=0)
    end_offset: StrictInt = Field(gt=0)
    evidence_type: EvidenceType | None = None


class EvidenceSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: StrictStr
    filename: StrictStr | None
    page_number: StrictInt | None
    section: StrictStr | None
    section_type: Literal[
        "professional_experience", "personal_projects", "education",
        "certifications", "skills", "other",
    ] | None
    chunk_id: StrictStr


NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Importance = Literal["required", "preferred"]
Classification = Literal["full", "partial", "missing"]


class AnalysisModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RequirementAssessment(AnalysisModel):
    skill: NonEmptyText
    normalized_skill: NonEmptyText
    importance: Importance
    description: NonEmptyText
    classification: Classification
    evidence: NonEmptyText | None
    explanation: NonEmptyText
    evidence_reference: EvidenceReference | None = Field(default=None, exclude=True)
    evidence_source: EvidenceSource | None = None
    source_document_id: StrictStr | None = Field(default=None, exclude=True)
    chunk_id: StrictStr | None = Field(default=None, exclude=True)
    start_offset: StrictInt | None = Field(default=None, exclude=True)
    end_offset: StrictInt | None = Field(default=None, exclude=True)
    evidence_type: EvidenceType | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def evidence_matches_classification(self) -> "RequirementAssessment":
        direct_fields = (
            self.source_document_id is not None
            or self.chunk_id is not None
            or self.start_offset is not None
            or self.end_offset is not None
            or self.evidence_type is not None
        )
        direct_complete = all((
            self.source_document_id is not None,
            self.chunk_id is not None,
            self.start_offset is not None,
            self.end_offset is not None,
        ))
        if direct_fields and not direct_complete:
            raise ValueError("Direct evidence references must include all source fields.")
        if self.evidence_reference is not None and direct_complete:
            raise ValueError("Use one evidence reference representation.")
        if self.classification == "missing":
            if self.evidence is not None or self.evidence_reference is not None or direct_fields:
                raise ValueError("Missing assessments must have no evidence.")
            return self
        if self.evidence is None and self.evidence_reference is None and not direct_complete:
            raise ValueError("Non-missing assessments require evidence or an evidence reference.")
        return self


class DevelopmentSuggestion(AnalysisModel):
    skill: NonEmptyText
    recommendation: NonEmptyText
    rationale: NonEmptyText


class ModelAnalysis(AnalysisModel):
    requirements: list[RequirementAssessment] = Field(min_length=1)
    resume_recommendations: list[NonEmptyText]
    skills_to_develop: list[DevelopmentSuggestion]


class ScoredRequirement(RequirementAssessment):
    weight: float = Field(gt=0, allow_inf_nan=False)


class AnalysisResponse(AnalysisModel):
    resume_id: str
    job_id: str
    generation_id: StrictStr | None = None
    alignment_score: float | None = Field(
        ge=0, le=100, description="Resume-job alignment percentage, not a hiring probability."
    )
    requirements: list[ScoredRequirement]
    resume_recommendations: list[NonEmptyText]
    skills_to_develop: list[DevelopmentSuggestion]
    mode: Literal["ai", "mock"] = "ai"

    @model_validator(mode="after")
    def score_matches_mode(self) -> "AnalysisResponse":
        if (self.mode == "mock") != (self.alignment_score is None):
            raise ValueError("Only AI analysis has an alignment score.")
        return self


class ChatRequest(BaseModel):
    question: NonEmptyText = Field(max_length=2000)
    resume_id: str
    job_id: str
    analysis: AnalysisResponse


class RetrievalSummary(BaseModel):
    """How the evidence was found; present only for hybrid retrieval."""

    mode: Literal["hybrid"] = "hybrid"
    lexical_candidates: int = Field(ge=0)
    vector_candidates: int = Field(ge=0)
    unembedded_chunks: int = Field(ge=0)
    degraded: bool
    insufficient_evidence: bool
    relevance_status: Literal["relevant", "uncertain", "none"]


class ChatClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: NonEmptyText
    source: Literal["resume", "job"]
    # A positive claim quotes its support; an absence claim names the job term that the
    # selected job description never mentions.
    anchor: NonEmptyText | None = None
    not_listed: NonEmptyText | None = None
    source_chunk_ids: list[StrictStr] = Field(min_length=1)

    @model_validator(mode="after")
    def exactly_one_support(self) -> "ChatClaim":
        if (self.anchor is None) == (self.not_listed is None):
            raise ValueError("A claim needs exactly one of anchor or not_listed.")
        return self


class ChatGenerationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[ChatClaim]
    insufficient_evidence: StrictBool

    @model_validator(mode="after")
    def claims_match_evidence_state(self) -> "ChatGenerationResponse":
        if self.insufficient_evidence == bool(self.claims):
            raise ValueError("Claims must be present only when evidence is sufficient.")
        return self


class ChatResponse(BaseModel):
    answer: str
    evidence: list[Evidence]
    retrieval: RetrievalSummary | None = None
    cited_chunk_ids: list[str] = Field(default_factory=list)
