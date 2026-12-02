import { StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { analyzeDocuments, askQuestion, deleteDocument, listDocuments, uploadDocument } from "./api";
import type { Analysis, ChatResponse, Classification, DocumentReference, UploadKind } from "./api";
import "./style.css";

const groups: { classification: Classification; title: string; empty: string }[] = [
  { classification: "full", title: "Fully demonstrated", empty: "No fully demonstrated skills identified." },
  { classification: "partial", title: "Partially demonstrated", empty: "No partially demonstrated skills identified." },
  { classification: "missing", title: "No supporting resume evidence", empty: "No skills without supporting evidence identified." },
];

function App() {
  const [documents, setDocuments] = useState<DocumentReference[]>([]);
  const [resumeId, setResumeId] = useState("");
  const [jobId, setJobId] = useState("");
  const [pending, setPending] = useState<string | null>("documents");
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Analysis | null>(null);
  const [question, setQuestion] = useState("");
  const [chat, setChat] = useState<ChatResponse | null>(null);
  const locked = useRef(false);
  const resume = documents.find((item) => item.id === resumeId);
  const job = documents.find((item) => item.id === jobId);

  useEffect(() => {
    let active = true;
    listDocuments().then((items) => {
      if (active) { setDocuments(items); setPending(null); }
    }).catch((reason: unknown) => {
      if (active) { setError(reason instanceof Error ? reason.message : "Could not load documents. Refresh the page to retry."); setPending(null); }
    });
    return () => { active = false; };
  }, []);

  function clearResults() {
    setResult(null);
    setChat(null);
    setError(null);
  }

  async function run(label: string, action: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setPending(label);
    setError(null);
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `${label} failed.`);
    } finally {
      locked.current = false;
      setPending(null);
    }
  }

  function upload(kind: UploadKind, file: File) {
    const replacesDocumentId = kind === "resume" ? resumeId : jobId;
    void run("upload", async () => {
      const item = await uploadDocument(kind, file, replacesDocumentId || undefined);
      setDocuments((previous) => [...previous, item]);
      if (kind === "resume") setResumeId(item.id);
      else setJobId(item.id);
      clearResults();
    });
  }

  function remove(item: DocumentReference) {
    void run("delete", async () => {
      await deleteDocument(item.id);
      setDocuments((previous) => previous.filter((entry) => entry.id !== item.id));
      if (item.id === resumeId) setResumeId("");
      if (item.id === jobId) setJobId("");
      if (item.id === resumeId || item.id === jobId) clearResults();
    });
  }

  function documentCard(kind: UploadKind, title: string) {
    const type = kind === "resume" ? "resume" : "job";
    const selected = kind === "resume" ? resumeId : jobId;
    const items = documents.filter((item) => item.document_type === type);
    return (
      <section className="card">
        <h2>{title}</h2>
        <p>Upload PDF, DOCX, or UTF-8 TXT. {kind === "jobs" && "Upload jobs one at a time; each remains available."}</p>
        <label className="file-label" htmlFor={`${kind}-file`}>Upload {title.toLowerCase()}</label>
        <input id={`${kind}-file`} type="file" accept=".pdf,.docx,.txt" disabled={pending !== null}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (file) upload(kind, file);
          }} />
        <label className="file-label" htmlFor={`${kind}-select`}>Select {title.toLowerCase()}</label>
        <select id={`${kind}-select`} value={selected} disabled={pending !== null}
          onChange={(event) => {
            if (kind === "resume") setResumeId(event.target.value);
            else setJobId(event.target.value);
            clearResults();
          }}>
          <option value="">Select a document</option>
          {items.map((item) => <option value={item.id} key={item.id}>{item.filename}</option>)}
        </select>
        {items.length > 0 && <ul>{items.map((item) => (
          <li key={item.id}>{item.filename}{" "}
            <button type="button" className="secondary" disabled={pending !== null}
              onClick={() => remove(item)} aria-label={`Delete ${item.filename}`}>Delete</button>
          </li>
        ))}</ul>}
      </section>
    );
  }

  return (
    <main>
      <header>
        <span className="eyebrow">SKILLBRIDGE AI</span>
        <h1>Understand your fit. Discover your next steps.</h1>
        <p>Compare one resume with multiple job descriptions for career preparation.</p>
        <p className="notice">Assignment demo: configure the local mock provider. Mock comparisons and chat are illustrative, not AI; the active result mode is shown after analysis.</p>
      </header>
      <section aria-labelledby="documents-heading">
        <h2 id="documents-heading">Your documents</h2>
        <div className="grid">
          {documentCard("resume", "Resume")}
          {documentCard("jobs", "Job description")}
        </div>
      </section>
      <section className="action-panel" aria-label="Run analysis">
        <div><h2>Selected job: {job?.filename ?? "none"}</h2>
          <p>Resume: {resume?.filename ?? "none"}</p></div>
        <button type="button" disabled={pending !== null || !resume || !job}
          onClick={() => void run("analysis", async () => {
            setResult(null);
            setChat(null);
            setResult(await analyzeDocuments(resumeId, jobId));
          })}>{pending === "analysis" ? "Analyzing..." : "Analyze selected job"}</button>
      </section>
      {pending && <p className="notice" role="status">{pending} in progress...</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {result && (
        <section className="results" aria-labelledby="results-heading">
          <div className="score card">
            <div>
              <span className="eyebrow">{result.mode === "mock" ? "LOCAL MOCK PREVIEW" : "YOUR RESULTS"}</span>
              <h2 id="results-heading">{result.mode === "mock" ? "Literal text comparison" : "Resume-job alignment"}</h2>
              <p>Based on {resume?.filename} and {job?.filename}.</p>
              {result.mode === "mock"
                ? <p>This is not AI analysis. Shared words do not prove skills or experience; missing words do not prove a gap. Review every line manually.</p>
                : <p>This score measures alignment, not your probability of being hired. Assessments with evidence show a source-verified excerpt, but its interpretation is not independently fact-checked; recommendations are suggestions, not candidate evidence. Review all AI output against the documents.</p>}
            </div>
            {result.mode === "ai" && <strong className="percentage">{result.alignment_score}%</strong>}
          </div>
          <h2>{result.mode === "mock" ? "Job lines and shared words" : "Skill assessments"}</h2>
          {groups.map((group) => {
            const requirements = result.requirements.filter((item) => item.classification === group.classification);
            if (result.mode === "mock" && group.classification === "full") return null;
            return (
              <section className="assessment-group" key={group.classification}>
                <h3>{result.mode === "mock" ? (group.classification === "partial" ? "Shared word found" : "No shared word found") : group.title} <span className="count">{requirements.length}</span></h3>
                {requirements.length === 0 ? <p>{group.empty}</p> : (
                  <div className="assessment-list">{requirements.map((item, index) => (
                    <article className="assessment" key={`${item.normalized_skill}-${index}`}>
                      <div className="assessment-title"><h4>{item.skill}</h4>{result.mode === "ai" && <span className="badge">{item.importance}</span>}</div>
                      {result.mode === "ai" && <p>{item.description}</p>}
                      {item.evidence ? <blockquote><strong>{result.mode === "mock" ? "Shared word in resume" : "Resume evidence"}</strong><br />{item.evidence}</blockquote>
                        : <p>{result.mode === "mock" ? "No shared word found by this check." : "No supporting evidence found by this check."}</p>}
                      {result.mode === "ai" && item.evidence_source && (
                        <p className="source-reference">
                          Source: {item.evidence_source.filename ?? "selected resume"}
                          {item.evidence_source.page_number ? `, page ${item.evidence_source.page_number}` : ""}
                          {item.evidence_source.section ? `, ${item.evidence_source.section}` : ""}
                          {`, chunk ${item.evidence_source.chunk_id}`}
                        </p>
                      )}
                      <p><strong>Assessment:</strong> {item.explanation}</p>
                    </article>
                  ))}</div>
                )}
              </section>
            );
          })}
          {result.mode === "ai" && <div className="grid recommendations">
            <section className="card"><h2>Resume improvements</h2>
              {result.resume_recommendations.length ? <ul>{result.resume_recommendations.map((item, index) => <li key={index}>{item}</li>)}</ul> : <p>No resume recommendations returned.</p>}</section>
            <section className="card"><h2>Skills to develop</h2>
              {result.skills_to_develop.length ? <ul>{result.skills_to_develop.map((item, index) => <li key={index}><strong>{item.skill}</strong><br />{item.recommendation}<br /><span>{item.rationale}</span></li>)}</ul> : <p>No development suggestions returned.</p>}</section>
          </div>}
        </section>
      )}
      <section className="card chat" aria-labelledby="chat-heading">
        <h2 id="chat-heading">Ask about {job?.filename ?? "the selected job"}</h2>
        <p>Ask about missing skills, experience alignment, strengths, weaknesses, or interview preparation.</p>
        {result?.mode === "mock" && <p>Mock chat is illustrative and does not reliably answer questions.</p>}
        {!result && <p>Analyze the selected job and resume before asking a question.</p>}
        <form onSubmit={(event) => {
          event.preventDefault();
          if (!question.trim() || !result || result.resume_id !== resumeId || result.job_id !== jobId) return;
          void run("chat", async () => {
            setChat(null);
            setChat(await askQuestion(resumeId, jobId, question.trim(), result));
          });
        }}>
          <label htmlFor="question">Your question</label>
          <textarea id="question" value={question} maxLength={2000} onChange={(event) => setQuestion(event.target.value)} />
          <button type="submit" disabled={pending !== null || !resume || !job || !result || result.resume_id !== resumeId || result.job_id !== jobId || !question.trim()}>
            {pending === "chat" ? "Answering..." : "Ask question"}
          </button>
        </form>
        {chat && <div className="chat-answer" aria-live="polite">
          <h3>{result?.mode === "mock" ? "Illustrative mock response" : "Answer"} for {job?.filename}</h3>
          <p>{chat.answer}</p>
          {chat.evidence.length > 0 && <details><summary>Retrieved document excerpts (source-verified; not proof that every answer claim is supported)</summary>
            {chat.evidence.map((item) => <blockquote key={item.chunk_id}><strong>{item.source}</strong><br />{item.quote}</blockquote>)}</details>}
        </div>}
      </section>
      <footer>Candidate-facing guidance only. SkillBridge AI does not make hiring decisions.</footer>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
