import { authorizationHeader, developmentIdentity, notifyUnauthorized, oidcConfigured } from "./auth";

export type UploadKind = "resume" | "jobs";
export type Classification = "full" | "partial" | "missing";
export type SectionType =
  | "professional_experience"
  | "personal_projects"
  | "education"
  | "certifications"
  | "skills"
  | "other";

export type IndexingState = "not_requested" | "pending" | "indexed" | "partial" | "failed";

export interface IndexingStatus {
  status: IndexingState;
  expected_chunks: number;
  indexed_chunks: number;
  retryable: boolean;
}

export interface DocumentReference {
  id: string;
  filename: string;
  document_type: "resume" | "job";
  content_type: string;
  created_at: string;
  indexing: IndexingStatus | null;
}

export interface Requirement {
  skill: string;
  normalized_skill: string;
  importance: "required" | "preferred";
  description: string;
  classification: Classification;
  evidence: string | null;
  explanation: string;
  weight: number;
  evidence_source?: {
    document_id: string;
    filename: string | null;
    page_number: number | null;
    section: string | null;
    section_type: SectionType | null;
    chunk_id: string;
  } | null;
}

export interface Analysis {
  resume_id: string;
  job_id: string;
  generation_id: string;
  alignment_score: number | null;
  requirements: Requirement[];
  resume_recommendations: string[];
  skills_to_develop: { skill: string; recommendation: string; rationale: string }[];
  mode: "ai" | "mock";
}

export interface Evidence {
  chunk_id: string;
  document_id: string;
  filename: string;
  page_number: number | null;
  section: string | null;
  section_type: SectionType | null;
  quote: string;
  source: string;
}

export interface RetrievalSummary {
  mode: "hybrid";
  lexical_candidates: number;
  vector_candidates: number;
  unembedded_chunks: number;
  degraded: boolean;
  insufficient_evidence: boolean;
  relevance_status: "relevant" | "uncertain" | "none";
}

export interface ChatResponse {
  answer: string;
  evidence: Evidence[];
  retrieval: RetrievalSummary | null;
  cited_chunk_ids: string[];
}

const apiBase = (import.meta.env.VITE_API_BASE_URL || (import.meta.env.PROD ? "" : "http://localhost:8000")).replace(/\/+$/, "");
const identity = developmentIdentity;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isSectionType(value: unknown): value is SectionType {
  return value === "professional_experience" || value === "personal_projects" ||
    value === "education" || value === "certifications" || value === "skills" ||
    value === "other";
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isIndexingStatus(value: unknown): value is IndexingStatus {
  if (!isRecord(value)) return false;
  return (value.status === "not_requested" || value.status === "pending" ||
    value.status === "indexed" || value.status === "partial" || value.status === "failed") &&
    isNonNegativeInteger(value.expected_chunks) &&
    isNonNegativeInteger(value.indexed_chunks) &&
    typeof value.retryable === "boolean";
}

function isRetrievalSummary(value: unknown): value is RetrievalSummary {
  if (!isRecord(value)) return false;
  return value.mode === "hybrid" &&
    isNonNegativeInteger(value.lexical_candidates) &&
    isNonNegativeInteger(value.vector_candidates) &&
    isNonNegativeInteger(value.unembedded_chunks) &&
    typeof value.degraded === "boolean" &&
    typeof value.insufficient_evidence === "boolean" &&
    (value.relevance_status === "relevant" || value.relevance_status === "uncertain" ||
      value.relevance_status === "none");
}

function isEvidence(value: unknown): value is Evidence {
  return isRecord(value) && isText(value.chunk_id) && isText(value.document_id) &&
    isText(value.filename) &&
    (value.page_number === null ||
      (typeof value.page_number === "number" && Number.isInteger(value.page_number))) &&
    (value.section === null || isText(value.section)) &&
    (value.section_type === null || isSectionType(value.section_type)) &&
    isText(value.quote) && isText(value.source);
}

function isRequirement(value: unknown): value is Requirement {
  if (!isRecord(value)) return false;
  const source = value.evidence_source;
  const validSource = source === undefined || source === null ||
    (isRecord(source) && isText(source.document_id) &&
      (source.filename === null || isText(source.filename)) &&
      (source.page_number === null ||
        (typeof source.page_number === "number" && Number.isInteger(source.page_number) && source.page_number > 0)) &&
      (source.section === null || isText(source.section)) &&
      (source.section_type === null || isSectionType(source.section_type)) &&
      isText(source.chunk_id));
  return isText(value.skill) && isText(value.normalized_skill) &&
    (value.importance === "required" || value.importance === "preferred") &&
    isText(value.description) &&
    (value.classification === "full" || value.classification === "partial" || value.classification === "missing") &&
    (value.classification === "missing" ? value.evidence === null : isText(value.evidence)) &&
    isText(value.explanation) && validSource && typeof value.weight === "number" &&
    Number.isFinite(value.weight) && value.weight > 0;
}

function isAnalysis(value: unknown, resumeId: string, jobId: string): value is Analysis {
  if (!isRecord(value)) return false;
  return value.resume_id === resumeId && value.job_id === jobId && isText(value.generation_id) &&
    ((value.mode === "mock" && value.alignment_score === null) ||
      (value.mode === "ai" && typeof value.alignment_score === "number" &&
        Number.isFinite(value.alignment_score) && value.alignment_score >= 0 && value.alignment_score <= 100)) &&
    Array.isArray(value.requirements) && value.requirements.length > 0 && value.requirements.every(isRequirement) &&
    Array.isArray(value.resume_recommendations) && value.resume_recommendations.every(isText) &&
    (value.mode === "ai" || value.mode === "mock") &&
    Array.isArray(value.skills_to_develop) && value.skills_to_develop.every(
      (item: unknown) => isRecord(item) && isText(item.skill) && isText(item.recommendation) && isText(item.rationale),
    );
}

type Operation = "upload" | "analysis" | "chat" | "documents" | "delete" | "indexing";

const operationLabel: Record<Operation, string> = {
  upload: "Upload",
  analysis: "Analysis",
  chat: "Chat",
  documents: "Document request",
  delete: "Delete",
  indexing: "Indexing status request",
};

async function request(path: string, init: RequestInit, operation: Operation): Promise<unknown> {
  const headers = new Headers(init.headers);
  const authorization = await authorizationHeader();
  if (authorization) {
    headers.set("Authorization", authorization);
  } else if (oidcConfigured) {
    notifyUnauthorized();
    throw new Error("Your session has expired. Sign in again.");
  } else {
    headers.set("X-Development-User", identity);
  }
  let response: Response;
  try {
    response = await fetch(`${apiBase}${path}`, { ...init, headers });
  } catch {
    throw new Error("Cannot reach the backend. Check that it is running and that the API URL and CORS settings are correct, then retry.");
  }

  if (!response.ok) {
    if (response.status === 401) {
      notifyUnauthorized();
      throw new Error("Your session is missing or expired. Sign in again.");
    }
    if (response.status === 403) throw new Error("The backend rejected this request. Sign in again, or use a direct loopback connection when running the local development demo.");
    if (operation === "indexing" && response.status === 409) {
      throw new Error("Indexing is already in progress or vector indexing is not enabled. Refresh the document status and try again.");
    }
    if (operation === "upload") {
      if (response.status === 415) throw new Error("Unsupported file. Choose a PDF, DOCX, or TXT file.");
      if (response.status === 413) throw new Error("This file exceeds the backend's configured size limit. Choose a smaller file.");
      if (response.status === 422) throw new Error("The document could not be processed. Check that it contains readable text, is not encrypted, is a valid PDF, DOCX, or UTF-8 TXT file, and does not exceed the backend's document limits.");
    } else {
      if (response.status === 502) throw new Error("The provider could not complete the request or returned invalid output. Check the provider configuration and retry.");
      if (response.status === 404) throw new Error("A document is no longer available. Refresh the document list or upload it again.");
      if (response.status === 409 && operation === "chat") throw new Error("The analysis is no longer available or does not match the selected documents. Analyze the selected job again.");
      if (response.status === 409 && operation === "analysis") throw new Error("The selected documents changed during analysis. Analyze the selected job again.");
    }
    if (response.status === 503) throw new Error("The backend is unavailable or not ready. Retry in a moment.");
    throw new Error(`${operationLabel[operation]} failed (HTTP ${response.status}). Please retry.`);
  }

  if (response.status === 204) return null;
  try {
    return await response.json() as unknown;
  } catch {
    throw new Error("The backend returned an unexpected response. Please retry.");
  }
}

export async function uploadDocument(
  kind: UploadKind,
  file: File,
): Promise<DocumentReference> {
  if (!/\.(pdf|docx|txt)$/i.test(file.name)) {
    throw new Error("Unsupported file. Choose a PDF, DOCX, or TXT file.");
  }
  if (file.size === 0) throw new Error("This file is empty. Choose a document containing readable text.");
  const form = new FormData();
  form.append("file", file);
  const result = await request(`/api/documents/${kind}`, { method: "POST", body: form }, "upload");
  const type = kind === "resume" ? "resume" : "job";
  if (!isRecord(result) || !isText(result.id) || !isText(result.filename) ||
      result.document_type !== type || !isText(result.content_type) ||
      !isText(result.created_at) || !isIndexingStatus(result.indexing)) {
    throw new Error("The backend returned an unexpected upload response. Please retry.");
  }
  return {
    id: result.id,
    filename: result.filename,
    document_type: type,
    content_type: result.content_type,
    created_at: result.created_at,
    indexing: result.indexing,
  };
}

export async function listDocuments(): Promise<DocumentReference[]> {
  const result = await request("/api/documents", { method: "GET" }, "documents");
  if (!Array.isArray(result) || !result.every((item: unknown) =>
    isRecord(item) && isText(item.id) && isText(item.filename) &&
    (item.document_type === "resume" || item.document_type === "job") &&
    isText(item.content_type) && isText(item.created_at))) {
    throw new Error("The backend returned an unexpected document list.");
  }
  return result.map((item) => ({
    id: item.id,
    filename: item.filename,
    document_type: item.document_type,
    content_type: item.content_type,
    created_at: item.created_at,
    indexing: null,
  }));
}

function parseIndexingStatus(value: unknown): IndexingStatus {
  if (!isIndexingStatus(value)) {
    throw new Error("The backend returned an unexpected indexing status.");
  }
  return value;
}

export async function getIndexingStatus(id: string): Promise<IndexingStatus> {
  const result = await request(
    `/api/documents/${encodeURIComponent(id)}/indexing`,
    { method: "GET" },
    "indexing",
  );
  return parseIndexingStatus(result);
}

export async function retryIndexing(id: string): Promise<IndexingStatus> {
  const result = await request(
    `/api/documents/${encodeURIComponent(id)}/indexing/retry`,
    { method: "POST" },
    "indexing",
  );
  return parseIndexingStatus(result);
}

export async function deleteDocument(id: string): Promise<void> {
  await request(`/api/documents/${encodeURIComponent(id)}`, { method: "DELETE" }, "delete");
}

export async function askQuestion(resumeId: string, jobId: string, question: string, analysis: Analysis): Promise<ChatResponse> {
  if (!isAnalysis(analysis, resumeId, jobId)) {
    throw new Error("Analyze the selected job and resume before asking a question.");
  }
  const result = await request("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resume_id: resumeId, job_id: jobId, question, analysis }),
  }, "chat");
  if (!isRecord(result) || !isText(result.answer) || !Array.isArray(result.evidence) ||
      !result.evidence.every(isEvidence) ||
      !(result.retrieval === null || isRetrievalSummary(result.retrieval)) ||
      !Array.isArray(result.cited_chunk_ids) ||
      !result.cited_chunk_ids.every((item: unknown) => typeof item === "string")) {
    throw new Error("The backend returned an unexpected chat response.");
  }
  return {
    answer: result.answer,
    evidence: result.evidence,
    retrieval: result.retrieval,
    cited_chunk_ids: result.cited_chunk_ids,
  };
}

export async function analyzeDocuments(resumeId: string, jobId: string): Promise<Analysis> {
  const query = new URLSearchParams({ resume_id: resumeId });
  const result = await request(`/api/analysis/${encodeURIComponent(jobId)}?${query}`, { method: "POST" }, "analysis");
  if (!isAnalysis(result, resumeId, jobId)) {
    throw new Error("The backend returned an unexpected analysis response. Please retry.");
  }
  return result;
}
