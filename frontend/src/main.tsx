import { StrictMode, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { analyzeDocuments, uploadDocument } from "./api";
import type { Analysis, Classification, DocumentReference, UploadKind } from "./api";
import "./style.css";

type UploadState = {
  file: File | null;
  document: DocumentReference | null;
  error: string | null;
};

const emptyUpload = (): UploadState => ({ file: null, document: null, error: null });
const groups: { classification: Classification; title: string; empty: string }[] = [
  { classification: "full", title: "Fully demonstrated", empty: "No fully demonstrated skills identified." },
  { classification: "partial", title: "Partially demonstrated", empty: "No partially demonstrated skills identified." },
  { classification: "missing", title: "No supporting resume evidence", empty: "No skills without supporting evidence identified." },
];

function App() {
  const [resume, setResume] = useState<UploadState>(emptyUpload);
  const [job, setJob] = useState<UploadState>(emptyUpload);
  const [pending, setPending] = useState<UploadKind | "analysis" | null>(null);
  const [result, setResult] = useState<Analysis | null>(null);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const locked = useRef(false);

  async function upload(kind: UploadKind, file: File) {
    if (locked.current) return;
    locked.current = true;
    const setUpload = kind === "resume" ? setResume : setJob;
    setUpload({ file, document: null, error: null });
    setResult(null);
    setAnalysisError(null);
    setPending(kind);
    try {
      const document = await uploadDocument(kind, file);
      setUpload({ file, document, error: null });
    } catch (error) {
      setUpload({ file, document: null, error: error instanceof Error ? error.message : "Upload failed. Please retry." });
    } finally {
      locked.current = false;
      setPending(null);
    }
  }

  async function analyze() {
    if (locked.current || !resume.document || !job.document) return;
    locked.current = true;
    setPending("analysis");
    setResult(null);
    setAnalysisError(null);
    try {
      setResult(await analyzeDocuments(resume.document.id, job.document.id));
    } catch (error) {
      setAnalysisError(error instanceof Error ? error.message : "Analysis failed. Please retry.");
    } finally {
      locked.current = false;
      setPending(null);
    }
  }

  function reset() {
    if (locked.current) return;
    setResume(emptyUpload());
    setJob(emptyUpload());
    setResult(null);
    setAnalysisError(null);
  }

  function uploadCard(kind: UploadKind, state: UploadState, title: string, step: string) {
    const inputId = `${kind}-file`;
    return (
      <section className="card" aria-labelledby={`${kind}-heading`}>
        <span className="eyebrow">{step}</span>
        <h2 id={`${kind}-heading`}>{title}</h2>
        <p>Choose one PDF, DOCX, or TXT file.</p>
        <label className="file-label" htmlFor={inputId}>{state.file ? `Replace ${title.toLowerCase()} file` : `Choose ${title.toLowerCase()} file`}</label>
        <input id={inputId} type="file" accept=".pdf,.docx,.txt" disabled={pending !== null}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) void upload(kind, file);
          }} />
        <div className="upload-status" aria-live="polite">
          {!state.file && <p>No file selected yet.</p>}
          {state.file && <p className="filename">{state.file.name}</p>}
          {pending === kind && <p>Uploading and processing...</p>}
          {state.document && <p className="success">Uploaded and ready</p>}
          {state.error && <p className="error" role="alert">{state.error}</p>}
        </div>
        {state.error && state.file && (
          <button type="button" className="secondary" disabled={pending !== null}
            onClick={() => void upload(kind, state.file!)}>Retry upload</button>
        )}
      </section>
    );
  }

  return (
    <main>
      <header>
        <span className="eyebrow">SKILLBRIDGE AI</span>
        <h1>Understand your fit. Discover your next steps.</h1>
        <p>Compare your resume with a job description for evidence-backed career preparation.</p>
      </header>
      <section aria-labelledby="documents-heading">
        <h2 id="documents-heading">Your documents</h2>
        <p>Upload one resume and one job description to begin. Files are processed by the backend.</p>
        <div className="grid">
          {uploadCard("resume", resume, "Resume", "01")}
          {uploadCard("jobs", job, "Job description", "02")}
        </div>
      </section>
      <section className="action-panel" aria-label="Run analysis">
        <div>
          <h2>Ready to compare?</h2>
          <p>Both documents must finish uploading before you can analyze them.</p>
        </div>
        <button type="button" onClick={() => void analyze()}
          disabled={pending !== null || !resume.document || !job.document}>
          {pending === "analysis" ? "Analyzing..." : analysisError ? "Retry analysis" : "Analyze"}
        </button>
      </section>
      {pending === "analysis" && <p className="notice" role="status">Analyzing your documents. This may take a little while.</p>}
      {analysisError && <p className="notice error" role="alert">{analysisError}</p>}
      {!result && !analysisError && pending !== "analysis" && (
        <p className="notice">{resume.document && job.document
          ? "Both documents are ready. Select Analyze to see your results."
          : "Your analysis will appear here after both uploads are complete."}</p>
      )}
      {result && (
        <section className="results" aria-labelledby="results-heading">
          <div className="score card">
            <div>
              <span className="eyebrow">YOUR RESULTS</span>
              <h2 id="results-heading">Resume-job alignment</h2>
              <p>This score measures alignment with the job description, not your probability of being hired.</p>
              <p>Based on {resume.document?.filename} and {job.document?.filename}.</p>
            </div>
            <strong className="percentage">{result.alignment_score}%</strong>
          </div>
          <h2>Skill assessments</h2>
          <p>Missing evidence means it was not found in the resume, not that you lack the skill.</p>
          {groups.map((group) => {
            const requirements = result.requirements.filter((item) => item.classification === group.classification);
            return (
              <section className="assessment-group" key={group.classification}>
                <h3>{group.title} <span className="count">{requirements.length}</span></h3>
                {requirements.length === 0 ? <p>{group.empty}</p> : (
                  <div className="assessment-list">
                    {requirements.map((item, index) => (
                      <article className="assessment" key={`${item.normalized_skill}-${index}`}>
                        <div className="assessment-title"><h4>{item.skill}</h4><span className="badge">{item.importance}</span></div>
                        <p>{item.description}</p>
                        {item.evidence ? <blockquote><strong>Resume evidence</strong><br />{item.evidence}</blockquote>
                          : <p>No supporting evidence found in the resume.</p>}
                        <p><strong>Assessment:</strong> {item.explanation}</p>
                      </article>
                    ))}
                  </div>
                )}
              </section>
            );
          })}
          <div className="grid recommendations">
            <section className="card">
              <h2>Resume improvements</h2>
              {result.resume_recommendations.length ? <ul>{result.resume_recommendations.map((item, index) => <li key={index}>{item}</li>)}</ul>
                : <p>No resume recommendations returned.</p>}
            </section>
            <section className="card">
              <h2>Skills to develop</h2>
              {result.skills_to_develop.length ? <ul>{result.skills_to_develop.map((item, index) => (
                <li key={index}><strong>{item.skill}</strong><br />{item.recommendation}<br /><span>{item.rationale}</span></li>
              ))}</ul> : <p>No development suggestions returned.</p>}
            </section>
          </div>
        </section>
      )}
      <button type="button" className="secondary reset" onClick={reset} disabled={pending !== null}>Start a new analysis</button>
      <footer>Candidate-facing guidance only. SkillBridge AI does not make hiring decisions.</footer>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
