import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const JOBS_ENTRY = fileURLToPath(new URL("../src/jobs.ts", import.meta.url));
const PARITY_CORPUS = JSON.parse(
  readFileSync(
    new URL("../../backend/tests/fixtures/job_reference_parity_corpus.json", import.meta.url),
    "utf8",
  ),
);

async function loadJobs() {
  const result = await build({
    entryPoints: [JOBS_ENTRY],
    bundle: true,
    write: false,
    format: "esm",
    platform: "neutral",
    target: "es2022",
  });
  const code = result.outputFiles[0].text;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
}

const DOCUMENTS = [
  { id: "resume-1", filename: "resume.txt", document_type: "resume" },
  { id: "job-1", filename: "python-role.txt", document_type: "job" },
  { id: "job-2", filename: "terraform-role.txt", document_type: "job" },
  { id: "resume-2", filename: "other-resume.txt", document_type: "resume" },
  { id: "job-3", filename: "go-role.txt", document_type: "job" },
];

const SELECTED_RESULT = { resume_id: "resume-1", job_id: "job-2" };

test("displayedJobs numbers jobs in catalog order and ignores resumes", async () => {
  const jobs = await loadJobs();
  const displayed = jobs.displayedJobs(DOCUMENTS);

  assert.deepEqual(
    displayed.map((job) => [job.id, job.ordinal, job.label, job.displayLabel]),
    [
      ["job-1", 1, "Job #1", "Job #1 (python-role.txt)"],
      ["job-2", 2, "Job #2", "Job #2 (terraform-role.txt)"],
      ["job-3", 3, "Job #3", "Job #3 (go-role.txt)"],
    ],
  );
  assert.equal(jobs.jobOrdinalLabel("job-2", DOCUMENTS), "Job #2");
  assert.equal(jobs.jobDisplayLabel("job-3", DOCUMENTS), "Job #3 (go-role.txt)");
  assert.equal(jobs.jobDisplayLabel("resume-1", DOCUMENTS), null);
  assert.equal(jobs.jobDisplayLabel("missing", DOCUMENTS), null);
});

test("parseJobReferenceOrdinals mirrors explicit backend job references", async () => {
  const jobs = await loadJobs();

  assert.deepEqual(jobs.parseJobReferenceOrdinals("How does my experience align with Job #2?"), [2]);
  assert.deepEqual(jobs.parseJobReferenceOrdinals("What does Job 2 require?"), [2]);
  assert.deepEqual(jobs.parseJobReferenceOrdinals("Compare with job number 2"), [2]);
  assert.deepEqual(jobs.parseJobReferenceOrdinals("What does the third job require?"), [3]);
  assert.deepEqual(jobs.parseJobReferenceOrdinals("Compare the 2nd job"), [2]);
  assert.deepEqual(
    jobs.parseJobReferenceOrdinals("How does my experience align with the 2nd job?"),
    [2],
  );
  assert.deepEqual(
    jobs.parseJobReferenceOrdinals("How does my experience align with job number 2?"),
    [2],
  );
  assert.deepEqual(
    jobs.parseJobReferenceOrdinals("Compare Job #2 with Job #1 and the second job"),
    [1, 2],
  );
  for (const vague of [
    "Compare this with another uploaded job description.",
    "What does the other job require?",
    "Should I apply for a different role?",
    "Compare this job with the current job.",
    "My first job taught me a lot.",
    "I left my job 2 years ago.",
    "My second job was at Acme.",
    "How should I prepare for a second job interview?",
    "How should I prepare for the second job interview?",
  ]) {
    assert.deepEqual(jobs.parseJobReferenceOrdinals(vague), [], vague);
  }
  assert.deepEqual(jobs.parseJobReferenceOrdinals("Compare Job #1 and #2."), [1, 2]);
  assert.deepEqual(
    jobs.parseJobReferenceOrdinals("Compare the first and second job."),
    [1, 2],
  );
});

test("parseJobReferenceOrdinals matches the shared backend parity corpus", async () => {
  const jobs = await loadJobs();
  for (const entry of PARITY_CORPUS.cases) {
    assert.deepEqual(
      jobs.parseJobReferenceOrdinals(entry.question),
      entry.expected,
      entry.question,
    );
  }
});

test("chatContext shows the selected job context and makes a ready analysis askable", async () => {
  const jobs = await loadJobs();
  const context = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "Interview preparation?",
    result: SELECTED_RESULT,
  });

  assert.equal(context.selectedJob.id, "job-2");
  assert.equal(context.selectedJobLabel, "Job #2");
  assert.equal(context.heading, "Ask about Job #2 (terraform-role.txt)");
  assert.equal(
    context.contextLine,
    "Selected context: Job #2 (terraform-role.txt) with resume resume.txt.",
  );
  assert.equal(
    context.analysisLabel,
    "Job #2 (terraform-role.txt) with resume resume.txt",
  );
  assert.equal(context.referenceStatus, "none");
  assert.equal(context.targetLabel, "Job #2 (terraform-role.txt)");
  assert.equal(context.referenceNotice, null);
  assert.equal(context.staleAnalysis, false);
  assert.equal(context.staleNotice, null);
  assert.equal(context.canAsk, true);
});

test("chatContext previews explicit referenced jobs without changing the selected context", async () => {
  const jobs = await loadJobs();
  const context = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "How does my experience align with Job #1?",
    result: SELECTED_RESULT,
  });

  assert.equal(context.selectedJob.id, "job-2");
  assert.equal(context.referenceStatus, "available");
  assert.deepEqual(context.referencedJobs.map((job) => job.id), ["job-1"]);
  assert.equal(context.targetJob.id, "job-1");
  assert.equal(context.targetLabel, "Job #1 (python-role.txt)");
  assert.match(context.referenceNotice, /Job #1 \(python-role\.txt\)/);
  assert.match(context.referenceNotice, /stored analysis/);
  assert.equal(context.canAsk, true);

  const third = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "What does the third job require?",
    result: SELECTED_RESULT,
  });
  assert.equal(third.targetLabel, "Job #3 (go-role.txt)");
  assert.match(third.referenceNotice, /Job #3 \(go-role\.txt\)/);
  assert.equal(third.canAsk, true);
});

test("chatContext derives a stable target label after an unrelated job is deleted", async () => {
  const jobs = await loadJobs();
  const before = jobs.jobDisplayLabel("job-3", DOCUMENTS);
  const after = jobs.jobDisplayLabel(
    "job-3",
    DOCUMENTS.filter((document) => document.id !== "job-1"),
  );

  assert.equal(before, "Job #3 (go-role.txt)");
  // Deleting an unrelated job shifts the displayed ordinal, so the UI must
  // recompute the label instead of reusing the label captured at submit time.
  assert.equal(after, "Job #2 (go-role.txt)");
  assert.equal(
    jobs.jobDisplayLabel("job-1", DOCUMENTS.filter((document) => document.id !== "job-1")),
    null,
  );
});

test("chatContext recognizes a reference to the currently selected job", async () => {
  const jobs = await loadJobs();
  const context = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "What does the second job require?",
    result: SELECTED_RESULT,
  });

  assert.equal(context.referenceStatus, "selected");
  assert.equal(context.targetLabel, "Job #2 (terraform-role.txt)");
  assert.match(context.referenceNotice, /references the selected job Job #2 \(terraform-role\.txt\)/);
  assert.equal(context.canAsk, true);
});

test("chatContext blocks ambiguous multiple references with actionable selection guidance", async () => {
  const jobs = await loadJobs();
  const context = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "Compare Job #1 with Job #2.",
    result: SELECTED_RESULT,
  });

  assert.equal(context.referenceStatus, "ambiguous");
  assert.deepEqual(context.referencedJobs.map((job) => job.id), ["job-1", "job-2"]);
  assert.match(context.referenceNotice, /multiple jobs \(Job #1, Job #2\)/);
  assert.match(context.referenceNotice, /one job at a time/);
  assert.equal(context.canAsk, false);
});

test("chatContext blocks unavailable references and lists current labels", async () => {
  const jobs = await loadJobs();
  const context = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "What about Job #4?",
    result: SELECTED_RESULT,
  });

  assert.equal(context.referenceStatus, "unavailable");
  assert.equal(context.targetJob, null);
  assert.match(context.referenceNotice, /Job #4 is not in your current job list/);
  assert.match(context.referenceNotice, /Job #1 \(python-role\.txt\)/);
  assert.match(context.referenceNotice, /Job #2 \(terraform-role\.txt\)/);
  assert.match(context.referenceNotice, /Job #3 \(go-role\.txt\)/);
  assert.equal(context.canAsk, false);
});

test("chatContext detects stale analysis when selected documents changed", async () => {
  const jobs = await loadJobs();
  const stale = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "Interview preparation?",
    result: { resume_id: "resume-1", job_id: "job-1" },
  });

  assert.equal(stale.staleAnalysis, true);
  assert.equal(stale.canAsk, false);
  assert.equal(stale.analysisLabel, null);
  assert.match(stale.staleNotice, /Analyze the selected job again/);

  const missing = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "Interview preparation?",
    result: null,
  });
  assert.equal(missing.staleAnalysis, false);
  assert.equal(missing.staleNotice, null);
  assert.equal(missing.canAsk, false);

  const staleReference = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "job-2",
    question: "How does my experience align with Job #1?",
    result: { resume_id: "resume-1", job_id: "job-1" },
  });
  assert.equal(staleReference.referenceStatus, "available");
  assert.equal(staleReference.staleAnalysis, true);
  assert.equal(staleReference.canAsk, false);
});

test("chatContext blocks chat when the selected resume or job is missing", async () => {
  const jobs = await loadJobs();
  const noJob = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "resume-1",
    jobId: "",
    question: "Interview preparation?",
    result: SELECTED_RESULT,
  });
  assert.equal(noJob.selectedJob, null);
  assert.equal(noJob.heading, "Ask about the selected job");
  assert.equal(noJob.canAsk, false);
  assert.equal(noJob.staleAnalysis, true);

  const noResume = jobs.chatContext({
    documents: DOCUMENTS,
    resumeId: "missing-resume",
    jobId: "job-2",
    question: "Interview preparation?",
    result: SELECTED_RESULT,
  });
  assert.equal(noResume.canAsk, false);
  assert.equal(noResume.staleAnalysis, true);
});
