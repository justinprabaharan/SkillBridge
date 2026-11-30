from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class DocumentType(StrEnum):
    RESUME = "resume"
    JOB = "job"


class Chunk(BaseModel):
    id: str
    document_id: str
    owner_id: str = Field(min_length=1, exclude=True)
    document_type: DocumentType
    text: str
    page_number: int | None = None
    section: str | None = None


class Document(BaseModel):
    id: str
    owner_id: str = Field(min_length=1, exclude=True)
    filename: str
    document_type: DocumentType
    content_type: str
    created_at: datetime
    chunks: list[Chunk] = Field(default_factory=list)


class AnalysisRequest(BaseModel):
    job_id: str


class Evidence(BaseModel):
    chunk_id: str
    document_id: str
    quote: str
    source: str


class AnalysisResponse(BaseModel):
    job_id: str
    matching_skills: list[str]
    skill_gaps: list[str]
    uncertainty: list[str]
    evidence: list[Evidence]
    summary: str


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    resume_id: str
    job_id: str | None = None


class ChatResponse(BaseModel):
    answer: str
    evidence: list[Evidence]
