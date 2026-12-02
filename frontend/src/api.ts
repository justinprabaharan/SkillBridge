export type UploadKind = "resume" | "jobs";
export type Classification = "full" | "partial" | "missing";
export type SectionType =
  | "professional_experience"
  | "personal_projects"
  | "education"
  | "certifications"
  | "skills"
  | "other";

export interface DocumentReference {
  id: string;
  filename: string;
  document_type: "resume" | "job";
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

export interface ChatResponse {
  answer: string;
  evidence: {
    chunk_id: string;
    document_id: string;
    filename: string;
    page_number: number | null;
    section: string | null;
    section_type: SectionType | null;
    quote: string;
    source: string;
  }[];
}

const apiBase = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");
const identity = "development-user";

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

async function request(path: string, init: RequestInit, operation: "upload" | "analysis" | "chat" | "documents"): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: { "X-Development-User": identity, ...init.headers },
    });
  } catch {
    throw new Error("Cannot reach the backend. Check that it is running and that the API URL and CORS settings are correct, then retry.");
  }

  if (!response.ok) {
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
    if (response.status === 503) throw new Error("The backend is unavailable or development identity is not configured. Check the backend configuration and retry.");
    throw new Error(`${operation} failed (HTTP ${response.status}). Please retry.`);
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
  replacesDocumentId?: string,
): Promise<DocumentReference> {
  if (!/\.(pdf|docx|txt)$/i.test(file.name)) {
    throw new Error("Unsupported file. Choose a PDF, DOCX, or TXT file.");
  }
  if (file.size === 0) throw new Error("This file is empty. Choose a document containing readable text.");
  const form = new FormData();
  form.append("file", file);
  if (replacesDocumentId) form.append("replaces_document_id", replacesDocumentId);
  const result = await request(`/api/documents/${kind}`, { method: "POST", body: form }, "upload");
  if (!isRecord(result) || !isText(result.id) || !isText(result.filename) ||
      result.document_type !== (kind === "resume" ? "resume" : "job")) {
    throw new Error("The backend returned an unexpected upload response. Please retry.");
  }
  return { id: result.id, filename: result.filename, document_type: kind === "resume" ? "resume" : "job" };
}

export async function listDocuments(): Promise<DocumentReference[]> {
  const result = await request("/api/documents", { method: "GET" }, "documents");
  if (!Array.isArray(result) || !result.every((item: unknown) =>
    isRecord(item) && isText(item.id) && isText(item.filename) &&
    (item.document_type === "resume" || item.document_type === "job"))) {
    throw new Error("The backend returned an unexpected document list.");
  }
  return result.map((item) => ({ id: item.id, filename: item.filename, document_type: item.document_type }));
}

export async function deleteDocument(id: string): Promise<void> {
  await request(`/api/documents/${encodeURIComponent(id)}`, { method: "DELETE" }, "documents");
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
      !result.evidence.every((item: unknown) => isRecord(item) && isText(item.chunk_id) &&
        isText(item.document_id) && isText(item.filename) &&
        (item.page_number === null || (typeof item.page_number === "number" && Number.isInteger(item.page_number))) &&
        (item.section === null || isText(item.section)) &&
        (item.section_type === null || isSectionType(item.section_type)) &&
        isText(item.quote) && isText(item.source))) {
    throw new Error("The backend returned an unexpected chat response.");
  }
  return { answer: result.answer, evidence: result.evidence };
}

export async function analyzeDocuments(resumeId: string, jobId: string): Promise<Analysis> {
  const query = new URLSearchParams({ resume_id: resumeId });
  const result = await request(`/api/analysis/${encodeURIComponent(jobId)}?${query}`, { method: "POST" }, "analysis");
  if (!isAnalysis(result, resumeId, jobId)) {
    throw new Error("The backend returned an unexpected analysis response. Please retry.");
  }
  return result;
}
