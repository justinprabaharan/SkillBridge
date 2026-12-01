export type UploadKind = "resume" | "jobs";
export type Classification = "full" | "partial" | "missing";

export interface DocumentReference {
  id: string;
  filename: string;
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
}

export interface Analysis {
  resume_id: string;
  job_id: string;
  alignment_score: number;
  requirements: Requirement[];
  resume_recommendations: string[];
  skills_to_develop: { skill: string; recommendation: string; rationale: string }[];
}

const apiBase = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/+$/, "");
const identity = "development-user";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isRequirement(value: unknown): value is Requirement {
  if (!isRecord(value)) return false;
  return isText(value.skill) && isText(value.normalized_skill) &&
    (value.importance === "required" || value.importance === "preferred") &&
    isText(value.description) &&
    (value.classification === "full" || value.classification === "partial" || value.classification === "missing") &&
    (value.classification === "missing" ? value.evidence === null : isText(value.evidence)) &&
    isText(value.explanation) && typeof value.weight === "number" &&
    Number.isFinite(value.weight) && value.weight > 0;
}

function isAnalysis(value: unknown, resumeId: string, jobId: string): value is Analysis {
  if (!isRecord(value)) return false;
  return value.resume_id === resumeId && value.job_id === jobId &&
    typeof value.alignment_score === "number" && Number.isFinite(value.alignment_score) &&
    value.alignment_score >= 0 && value.alignment_score <= 100 &&
    Array.isArray(value.requirements) && value.requirements.length > 0 && value.requirements.every(isRequirement) &&
    Array.isArray(value.resume_recommendations) && value.resume_recommendations.every(isText) &&
    Array.isArray(value.skills_to_develop) && value.skills_to_develop.every(
      (item: unknown) => isRecord(item) && isText(item.skill) && isText(item.recommendation) && isText(item.rationale),
    );
}

async function request(path: string, init: RequestInit, operation: "upload" | "analysis"): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: { "X-Development-User": identity },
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
      if (response.status === 502) throw new Error("The analysis provider could not complete the request or returned invalid output. Check the provider configuration and retry.");
      if (response.status === 404) throw new Error("A document is no longer available. Upload both documents again and retry.");
    }
    if (response.status === 503) throw new Error("The backend is unavailable or development identity is not configured. Check the backend configuration and retry.");
    throw new Error(`${operation === "upload" ? "Upload" : "Analysis"} failed (HTTP ${response.status}). Please retry.`);
  }

  try {
    return await response.json() as unknown;
  } catch {
    throw new Error("The backend returned an unexpected response. Please retry.");
  }
}

export async function uploadDocument(kind: UploadKind, file: File): Promise<DocumentReference> {
  if (!/\.(pdf|docx|txt)$/i.test(file.name)) {
    throw new Error("Unsupported file. Choose a PDF, DOCX, or TXT file.");
  }
  if (file.size === 0) throw new Error("This file is empty. Choose a document containing readable text.");
  const form = new FormData();
  form.append("file", file);
  const result = await request(`/api/documents/${kind}`, { method: "POST", body: form }, "upload");
  if (!isRecord(result) || !isText(result.id) || !isText(result.filename) ||
      result.document_type !== (kind === "resume" ? "resume" : "job")) {
    throw new Error("The backend returned an unexpected upload response. Please retry.");
  }
  return { id: result.id, filename: result.filename };
}

export async function analyzeDocuments(resumeId: string, jobId: string): Promise<Analysis> {
  const query = new URLSearchParams({ resume_id: resumeId });
  const result = await request(`/api/analysis/${encodeURIComponent(jobId)}?${query}`, { method: "POST" }, "analysis");
  if (!isAnalysis(result, resumeId, jobId)) {
    throw new Error("The backend returned an unexpected analysis response. Please retry.");
  }
  return result;
}
