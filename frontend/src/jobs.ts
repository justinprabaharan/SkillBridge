import type { Analysis } from "./api";

export interface JobDocumentView {
  id: string;
  filename: string;
  document_type: "resume" | "job";
}

export interface DisplayedJob {
  id: string;
  filename: string;
  ordinal: number;
  /** Short display label shared with the backend: "Job #2". */
  label: string;
  /** Display label with filename: "Job #2 (role.txt)". */
  displayLabel: string;
}

const ORDINAL_WORDS: Record<string, number> = {
  first: 1,
  second: 2,
  third: 3,
  fourth: 4,
  fifth: 5,
  sixth: 6,
  seventh: 7,
  eighth: 8,
  ninth: 9,
  tenth: 10,
  eleventh: 11,
  twelfth: 12,
  thirteenth: 13,
  fourteenth: 14,
  fifteenth: 15,
  sixteenth: 16,
  seventeenth: 17,
  eighteenth: 18,
  nineteenth: 19,
  twentieth: 20,
};

const ORDINAL_WORD_PATTERN = Object.keys(ORDINAL_WORDS).join("|");
const ORDINAL_TOKEN = `(?:${ORDINAL_WORD_PATTERN}|\\d+(?:st|nd|rd|th))`;
const POSSESSIVE_BEFORE_JOB = /\b(?:my|your|his|her|their|our|its)\s*$/i;
const DURATION_UNIT =
  "(?:years?|yrs?|months?|mos?|weeks?|wks?|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?)";
const JOB_LABEL_REFERENCE = /\bjob\s*(?:#|number)\s*(\d+)\b/gi;
const JOB_HASH_LIST_REFERENCE =
  /\bjob\s*#\s*(\d+)((?:\s*(?:(?:,|and|or|&|\/)\s*)+#\s*\d+)+)/gi;
const JOB_BARE_NUMBER_REFERENCE = new RegExp(
  `\\bjob\\s+(\\d+)\\b(?!\\s*${DURATION_UNIT}\\b)`,
  "gi",
);
const ORDINAL_LIST_REFERENCE = new RegExp(
  // "the second job interview" is a career-history question, not a request
  // to switch to the uploaded job with that ordinal.
  `\\bthe\\s+(${ORDINAL_TOKEN}(?:\\s*(?:(?:,|and|or|&|\\/)\\s*)+(?:the\\s+)?${ORDINAL_TOKEN})*)\\s+job\\b(?!\\s+(?:interview|offer|onboarding)\\b)`,
  "gi",
);
const ORDINAL_TOKEN_REFERENCE = new RegExp(`\\b(${ORDINAL_TOKEN})\\b`, "gi");

/**
 * Jobs are numbered in the owner-scoped catalog order, matching backend
 * `Job #N` references. Resumes keep their place in the document list but do
 * not consume a job ordinal.
 */
export function displayedJobs(documents: readonly JobDocumentView[]): DisplayedJob[] {
  return documents
    .filter((document) => document.document_type === "job")
    .map((document, index) => {
      const ordinal = index + 1;
      const label = `Job #${ordinal}`;
      return {
        id: document.id,
        filename: document.filename,
        ordinal,
        label,
        displayLabel: `${label} (${document.filename})`,
      };
    });
}

export function jobOrdinalLabel(
  jobId: string,
  documents: readonly JobDocumentView[],
): string | null {
  return displayedJobs(documents).find((job) => job.id === jobId)?.label ?? null;
}

export function jobDisplayLabel(
  jobId: string,
  documents: readonly JobDocumentView[],
): string | null {
  return displayedJobs(documents).find((job) => job.id === jobId)?.displayLabel ?? null;
}

function ordinalValue(token: string): number | null {
  const folded = token.toLowerCase();
  if (folded in ORDINAL_WORDS) return ORDINAL_WORDS[folded];
  const digits = /^(\d+)/.exec(folded);
  return digits ? Number(digits[1]) : null;
}

/**
 * Parse explicit displayed job references such as "Job #2" or "the third job".
 * Career-history phrases such as "my first job" are intentionally excluded;
 * an explicit displayed label or an article-marked ordinal reference is
 * required. The backend implements the same contract.
 */
export function parseJobReferenceOrdinals(question: string): number[] {
  const ordinals = new Set<number>();
  for (const match of question.matchAll(JOB_LABEL_REFERENCE)) {
    ordinals.add(Number(match[1]));
  }
  for (const match of question.matchAll(JOB_HASH_LIST_REFERENCE)) {
    ordinals.add(Number(match[1]));
    for (const value of match[2].matchAll(/#\s*(\d+)/g)) {
      ordinals.add(Number(value[1]));
    }
  }
  for (const match of question.matchAll(JOB_BARE_NUMBER_REFERENCE)) {
    if (POSSESSIVE_BEFORE_JOB.test(question.slice(0, match.index))) continue;
    ordinals.add(Number(match[1]));
  }
  for (const match of question.matchAll(ORDINAL_LIST_REFERENCE)) {
    for (const token of match[1].matchAll(ORDINAL_TOKEN_REFERENCE)) {
      const value = ordinalValue(token[1]);
      if (value !== null) ordinals.add(value);
    }
  }
  return [...ordinals].sort((left, right) => left - right);
}

export type JobReferenceStatus =
  | "none"
  | "selected"
  | "available"
  | "ambiguous"
  | "unavailable";

export interface ChatContext {
  selectedJob: DisplayedJob | null;
  selectedJobLabel: string | null;
  referenceStatus: JobReferenceStatus;
  referencedJobs: DisplayedJob[];
  targetJob: DisplayedJob | null;
  targetLabel: string;
  staleAnalysis: boolean;
  staleNotice: string | null;
  referenceNotice: string | null;
  heading: string;
  contextLine: string;
  analysisLabel: string | null;
  canAsk: boolean;
}

export interface ChatContextInput {
  documents: readonly JobDocumentView[];
  resumeId: string;
  jobId: string;
  question: string;
  result: Pick<Analysis, "resume_id" | "job_id"> | null;
}

/**
 * Describe the active chat context and any explicit job reference so the UI
 * can show the same numbering as backend resolution. The backend remains the
 * authority for authorization, stored-analysis lookup, and staleness checks.
 */
export function chatContext({
  documents,
  resumeId,
  jobId,
  question,
  result,
}: ChatContextInput): ChatContext {
  const jobs = displayedJobs(documents);
  const selectedJob = jobs.find((job) => job.id === jobId) ?? null;
  const resume = documents.find(
    (document) => document.id === resumeId && document.document_type === "resume",
  );
  const analysisMismatch = result !== null &&
    (result.resume_id !== resumeId || result.job_id !== jobId);
  const missingSelectedForResult = result !== null && (!selectedJob || !resume);
  const staleAnalysis = analysisMismatch || missingSelectedForResult;
  const staleNotice = staleAnalysis
    ? "The selected documents changed after this analysis. Analyze the selected job again before asking a question."
    : null;

  const ordinals = parseJobReferenceOrdinals(question);
  const referencedJobs = ordinals
    .filter((ordinal) => ordinal >= 1 && ordinal <= jobs.length)
    .map((ordinal) => jobs[ordinal - 1]);
  let referenceStatus: JobReferenceStatus = "none";
  let targetJob: DisplayedJob | null = selectedJob;
  let referenceNotice: string | null = null;

  if (ordinals.length > 1) {
    referenceStatus = "ambiguous";
    referenceNotice = `This question references multiple jobs (${ordinals
      .map((ordinal) => `Job #${ordinal}`)
      .join(", ")}). Ask about one job at a time, or select one job before asking.`;
  } else if (ordinals.length === 1) {
    const ordinal = ordinals[0];
    const referenced = jobs[ordinal - 1];
    if (!referenced) {
      referenceStatus = "unavailable";
      targetJob = null;
      const available = jobs.length > 0
        ? jobs.map((job) => job.displayLabel).join(", ")
        : "none";
      referenceNotice = `Job #${ordinal} is not in your current job list. Available: ${available}. Check the displayed label or upload the job description you mean.`;
    } else {
      targetJob = referenced;
      referenceStatus = referenced.id === selectedJob?.id ? "selected" : "available";
      referenceNotice = referenceStatus === "selected"
        ? `This question references the selected job ${referenced.displayLabel}.`
        : `This question references ${referenced.displayLabel}. Answers use that job's stored analysis with the selected resume when available; otherwise analyze that job first.`;
    }
  }

  const analysisLabel = result && !staleAnalysis && selectedJob
    ? `${selectedJob.displayLabel} with resume ${resume?.filename ?? "selected resume"}`
    : null;
  const heading = selectedJob
    ? `Ask about ${selectedJob.displayLabel}`
    : "Ask about the selected job";
  const contextLine = `Selected context: ${
    selectedJob ? selectedJob.displayLabel : "no job selected"
  } with ${resume ? `resume ${resume.filename}` : "no resume selected"}.`;
  const canAsk = Boolean(
    selectedJob &&
    resume &&
    result &&
    !staleAnalysis &&
    referenceStatus !== "ambiguous" &&
    referenceStatus !== "unavailable",
  );
  const targetLabel = targetJob?.displayLabel ?? selectedJob?.displayLabel ?? "the selected job";

  return {
    selectedJob,
    selectedJobLabel: selectedJob?.label ?? null,
    referenceStatus,
    referencedJobs,
    targetJob,
    targetLabel,
    staleAnalysis,
    staleNotice,
    referenceNotice,
    heading,
    contextLine,
    analysisLabel,
    canAsk,
  };
}
