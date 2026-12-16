import { StrictMode, useEffect, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import { createRoot } from "react-dom/client";
import { analyzeDocuments, askQuestion, deleteDocument, getIndexingStatus, listDocuments, retryIndexing, uploadDocument } from "./api";
import type { Analysis, ChatResponse, Classification, DocumentReference, IndexingStatus, UploadKind } from "./api";
import { chatContext, displayedJobs, jobDisplayLabel } from "./jobs";
import {
  completeSignInIfNeeded,
  googleSignInAvailable,
  hasSession,
  oidcConfigured,
  setUnauthorizedHandler,
  signIn,
  signInWithGoogle,
  signOut,
} from "./auth";
import "./style.css";

const groups: { classification: Classification; title: string; empty: string }[] = [
  { classification: "full", title: "Fully demonstrated", empty: "No fully demonstrated skills identified." },
  { classification: "partial", title: "Partially demonstrated", empty: "No partially demonstrated skills identified." },
  { classification: "missing", title: "No supporting resume evidence", empty: "No skills without supporting evidence identified." },
];

const pendingText: Record<string, string> = {
  documents: "Loading documents",
  upload: "Uploading document",
  analysis: "Analyzing selected job",
  chat: "Answering question",
  delete: "Deleting document",
  indexing: "Retrying vector indexing",
};

const relevanceText: Record<"relevant" | "uncertain" | "none", string> = {
  relevant: "the retrieved excerpts were judged relevant",
  uncertain: "relevance was uncertain",
  none: "no relevant excerpts were found",
};

function indexingDescription(indexing: IndexingStatus | null): string {
  if (!indexing) return "Indexing status unavailable.";
  switch (indexing.status) {
    case "not_requested":
      return "Vector indexing not enabled.";
    case "pending":
      return `Vector indexing pending: ${indexing.indexed_chunks} of ${indexing.expected_chunks} chunks ready.`;
    case "indexed":
      return `Vector indexing complete: ${indexing.indexed_chunks} of ${indexing.expected_chunks} chunks.`;
    case "partial":
      return `Vector indexing partial: ${indexing.indexed_chunks} of ${indexing.expected_chunks} chunks.`;
    case "failed":
      return `Vector indexing failed: ${indexing.indexed_chunks} of ${indexing.expected_chunks} chunks.`;
  }
}

function IndexingStatusLine({ indexing }: { indexing: IndexingStatus | null }) {
  const unavailable = indexing === null;
  return (
    <p className={unavailable ? "indexing unavailable" : `indexing ${indexing.status}`}>
      {indexingDescription(indexing)}
    </p>
  );
}

function ChatAnswer({ chat, label }: { chat: ChatResponse; label: string }) {
  const citedIds = new Set(chat.cited_chunk_ids);
  return (
    <div className="chat-answer" aria-live="polite">
      <h3>{label}</h3>
      <p>{chat.answer}</p>
      {chat.retrieval && (
        <p className="retrieval">
          Retrieval check: {relevanceText[chat.retrieval.relevance_status]}; {chat.retrieval.lexical_candidates} keyword
          {chat.retrieval.lexical_candidates === 1 ? " candidate" : " candidates"},{" "}
          {chat.retrieval.vector_candidates} vector
          {chat.retrieval.vector_candidates === 1 ? " candidate" : " candidates"},{" "}
          {chat.retrieval.unembedded_chunks} unindexed
          {chat.retrieval.unembedded_chunks === 1 ? " chunk" : " chunks"}
          {chat.retrieval.degraded ? "; search ran in a degraded state" : ""}
          {chat.retrieval.insufficient_evidence ? "; the evidence was judged insufficient" : ""}.
        </p>
      )}
      {chat.evidence.length === 0 && <p className="empty-state">No document excerpts were retrieved for this question.</p>}
      {chat.evidence.length > 0 && (
        <p className="citation-summary">
          {chat.cited_chunk_ids.length > 0
            ? `${chat.cited_chunk_ids.length} cited excerpt${chat.cited_chunk_ids.length === 1 ? "" : "s"} of ${chat.evidence.length} retrieved. Cited excerpts are badged; the full retrieved list is below.`
            : "No excerpt is cited in this response. The retrieved excerpts below are keyword matches, not proof that the answer is correct."}
        </p>
      )}
      {chat.evidence.length > 0 && (
        <details>
          <summary>Retrieved document excerpts ({chat.evidence.length})</summary>
          {chat.evidence.map((item) => {
            const cited = citedIds.has(item.chunk_id);
            return (
              <blockquote key={item.chunk_id} className={cited ? "cited" : undefined}>
                <strong>{item.source}</strong>
                {cited && <span className="badge citation-badge">Cited</span>}
                <br />{item.quote}
              </blockquote>
            );
          })}
        </details>
      )}
    </div>
  );
}

function App() {
  const [authenticated, setAuthenticated] = useState(!oidcConfigured || hasSession());
  const [documents, setDocuments] = useState<DocumentReference[]>([]);
  const [resumeId, setResumeId] = useState("");
  const [jobId, setJobId] = useState("");
  const [pending, setPending] = useState<string | null>("documents");
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<Analysis | null>(null);
  const [question, setQuestion] = useState("");
  const [chat, setChat] = useState<ChatResponse | null>(null);
  const [chatTargetLabel, setChatTargetLabel] = useState<string | null>(null);
  const [chatTargetJobId, setChatTargetJobId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentReference | null>(null);
  const locked = useRef(false);
  const deleteTrigger = useRef<HTMLButtonElement | null>(null);
  const cancelButton = useRef<HTMLButtonElement | null>(null);
  const confirmButton = useRef<HTMLButtonElement | null>(null);
  const documentsHeading = useRef<HTMLHeadingElement | null>(null);
  const resume = documents.find((item) => item.id === resumeId);
  const job = documents.find((item) => item.id === jobId);
  const selectedJobLabel = job ? jobDisplayLabel(job.id, documents) : null;
  const chatState = chatContext({ documents, resumeId, jobId, question, result });

  useEffect(() => {
    setUnauthorizedHandler(() => setAuthenticated(false));
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        await completeSignInIfNeeded();
      } catch (reason) {
        // Surface the sign-in failure even if StrictMode's effect replay has
        // already marked this load stale: otherwise the callback error is
        // cleaned from the URL and the user sees an unexplained sign-in gate.
        setError(reason instanceof Error ? reason.message : "Sign-in failed. Try again.");
        setPending(null);
        setLoaded(true);
        setAuthenticated(false);
        return;
      }
      if (!active) return;
      if (oidcConfigured && !hasSession()) {
        setAuthenticated(false);
        setPending(null);
        setLoaded(true);
        return;
      }
      setAuthenticated(true);
      try {
        const items = await listDocuments();
        const detailed = await Promise.all(items.map(async (item) => {
          try {
            return { ...item, indexing: await getIndexingStatus(item.id) };
          } catch {
            return item;
          }
        }));
        if (active) { setDocuments(detailed); setPending(null); setLoaded(true); }
      } catch (reason) {
        if (active) {
          setError(reason instanceof Error ? reason.message : "Could not load documents. Refresh the page to retry.");
          setPending(null);
          setLoaded(true);
        }
      }
    }
    void load();
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (deleteTarget) cancelButton.current?.focus();
  }, [deleteTarget]);

  function clearResults() {
    setResult(null);
    setChat(null);
    setChatTargetLabel(null);
    setChatTargetJobId(null);
    setQuestion("");
    setError(null);
  }

  async function run(label: string, action: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setPending(label);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `${pendingText[label] ?? "Action"} failed.`);
    } finally {
      locked.current = false;
      setPending(null);
    }
  }

  function upload(kind: UploadKind, file: File) {
    void run("upload", async () => {
      const item = await uploadDocument(kind, file);
      setDocuments((previous) => [...previous, item]);
      if (kind === "resume") setResumeId(item.id);
      else setJobId(item.id);
      clearResults();
      setNotice(`Uploaded ${item.filename}.`);
    });
  }

  function requestDelete(item: DocumentReference, trigger: HTMLButtonElement) {
    deleteTrigger.current = trigger;
    setDeleteTarget(item);
  }

  function closeDeleteConfirmation() {
    setDeleteTarget(null);
    requestAnimationFrame(() => deleteTrigger.current?.focus());
  }

  function confirmDelete() {
    const item = deleteTarget;
    if (!item) return;
    void run("delete", async () => {
      await deleteDocument(item.id);
      setDocuments((previous) => previous.filter((entry) => entry.id !== item.id));
      if (item.id === resumeId) setResumeId("");
      if (item.id === jobId) setJobId("");
      if (item.id === resumeId || item.id === jobId) clearResults();
      // A chat answer about the deleted job is no longer valid. For an
      // unrelated deletion the render derives the target label from the
      // current job numbering, so ordinals cannot go stale.
      if (item.id === chatTargetJobId) {
        setChat(null);
        setChatTargetLabel(null);
        setChatTargetJobId(null);
      }
      setDeleteTarget(null);
      setNotice(`Deleted ${item.filename}.`);
      requestAnimationFrame(() => documentsHeading.current?.focus());
    });
  }

  function handleDialogKeyDown(event: ReactKeyboardEvent<HTMLElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeDeleteConfirmation();
      return;
    }
    if (event.key !== "Tab") return;
    const cancel = cancelButton.current;
    const confirm = confirmButton.current;
    if (!cancel || !confirm) return;
    if (event.shiftKey && document.activeElement === cancel) {
      event.preventDefault();
      confirm.focus();
    } else if (!event.shiftKey && document.activeElement === confirm) {
      event.preventDefault();
      cancel.focus();
    }
  }

  function retryItemIndexing(item: DocumentReference) {
    void run("indexing", async () => {
      const indexing = await retryIndexing(item.id);
      setDocuments((previous) => previous.map((entry) => (
        entry.id === item.id ? { ...entry, indexing } : entry
      )));
      setNotice(`Indexing status updated for ${item.filename}.`);
    });
  }

  function documentCard(kind: UploadKind, title: string) {
    const type = kind === "resume" ? "resume" : "job";
    const selected = kind === "resume" ? resumeId : jobId;
    const items = documents.filter((item) => item.document_type === type);
    const jobLabels = new Map(displayedJobs(documents).map((entry) => [entry.id, entry]));
    return (
      <section className="card" aria-labelledby={`${kind}-heading`}>
        <h2 id={`${kind}-heading`}>{title}</h2>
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
            setNotice(null);
          }}>
          <option value="">Select a document</option>
          {items.map((item) => (
            <option value={item.id} key={item.id}>
              {type === "job" ? (jobLabels.get(item.id)?.displayLabel ?? item.filename) : item.filename}
            </option>
          ))}
        </select>
        {items.length === 0 && (
          <p className="empty-state">
            No {type === "resume" ? "resume" : "job descriptions"} yet. Upload a synthetic document to begin.
          </p>
        )}
        {items.length > 0 && <ul className="document-list">{items.map((item) => (
          <li key={item.id}>
            <div className="document-title">
              <span className="filename">{item.filename}</span>
              <span className="badge">{type === "job" ? (jobLabels.get(item.id)?.label ?? "job") : "resume"}</span>
            </div>
            <IndexingStatusLine indexing={item.indexing} />
            {item.indexing?.retryable && (
              <button type="button" className="secondary" disabled={pending !== null}
                onClick={() => retryItemIndexing(item)}
                aria-label={`Retry indexing for ${item.filename}`}>
                {pending === "indexing" ? "Retrying..." : "Retry indexing"}
              </button>
            )}
            <button type="button" className="secondary" disabled={pending !== null}
              onClick={(event) => requestDelete(item, event.currentTarget)}
              aria-label={`Delete ${item.filename}`}>Delete</button>
          </li>
        ))}</ul>}
      </section>
    );
  }

  if (oidcConfigured && !authenticated) {
    return (
      <main className="auth-gate">
        <header>
          <span className="eyebrow">SKILLBRIDGE AI</span>
          <h1>Sign in to continue</h1>
          <p>Your resume and job documents are private to your account.</p>
        </header>
        <section className="card" aria-labelledby="signin-heading">
          <h2 id="signin-heading">Account</h2>
          <p>Sign in with the organization account you use for SkillBridge AI.</p>
          <button type="button" onClick={() => void signIn()}>Sign in with email</button>
          {googleSignInAvailable && (
            <button type="button" className="secondary" onClick={() => void signInWithGoogle()}>
              Continue with Google
            </button>
          )}
          {error && <p className="notice error" role="alert">{error}</p>}
        </section>
      </main>
    );
  }

  return (
    <main>
      <header>
        <span className="eyebrow">SKILLBRIDGE AI</span>
        <h1>Understand your fit. Discover your next steps.</h1>
        <p>Compare one resume with multiple job descriptions for career preparation.</p>
        <p className="notice">Result mode is explicit: LOCAL MOCK PREVIEW is a deterministic text comparison, not AI; YOUR RESULTS is AI analysis that still requires review against the source documents.</p>
        {oidcConfigured && (
          <p className="auth-status">
            Signed in.{" "}
            <button type="button" className="secondary" onClick={() => void signOut()}>Sign out</button>
          </p>
        )}
      </header>
      <section aria-labelledby="documents-heading">
        <h2 id="documents-heading" ref={documentsHeading} tabIndex={-1}>Your documents</h2>
        {pending === "documents" && <p className="notice" role="status">Loading documents...</p>}
        {loaded && pending === null && documents.length === 0 && !error && (
          <p className="notice empty-state">
            No documents are loaded. Upload a synthetic resume and job description to begin. The default memory
            store clears uploaded documents and analyses when the backend restarts; PostgreSQL mode preserves them.
          </p>
        )}
        <div className="grid">
          {documentCard("resume", "Resume")}
          {documentCard("jobs", "Job description")}
        </div>
      </section>
      <section className="action-panel" aria-label="Run analysis">
        <div><h2>Selected job: {selectedJobLabel ?? "none"}</h2>
          <p>Resume: {resume?.filename ?? "none"}</p></div>
        <button type="button" disabled={pending !== null || !resume || !job}
          onClick={() => void run("analysis", async () => {
            setResult(null);
            setChat(null);
            setResult(await analyzeDocuments(resumeId, jobId));
          })}>{pending === "analysis" ? "Analyzing..." : "Analyze selected job"}</button>
      </section>
      {pending && <p className="notice" role="status">{pendingText[pending] ?? pending} in progress...</p>}
      {notice && <p className="notice success" role="status">{notice}</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {result && (
        <section className="results" aria-labelledby="results-heading">
          <div className="score card">
            <div>
              <span className="eyebrow">{result.mode === "mock" ? "LOCAL MOCK PREVIEW" : "YOUR RESULTS"}</span>
              <h2 id="results-heading">{result.mode === "mock" ? "Literal text comparison" : "Resume-job alignment"}</h2>
              <p>Based on {resume?.filename} and {jobDisplayLabel(result.job_id, documents) ?? selectedJobLabel ?? job?.filename}.</p>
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
        <h2 id="chat-heading">{chatState.heading}</h2>
        <p id="chat-context">{chatState.contextLine}</p>
        {chatState.analysisLabel && <p>Analysis prepared for {chatState.analysisLabel}.</p>}
        <p>Ask about missing skills, experience alignment, strengths, weaknesses, or interview preparation. Name a displayed job such as Job #2 to ask about that job&#39;s stored analysis.</p>
        {result?.mode === "mock" && <p>Mock chat is illustrative and does not reliably answer questions.</p>}
        {!result && <p>Analyze the selected job and resume before asking a question.</p>}
        {chatState.staleNotice && <p className="notice error" role="alert">{chatState.staleNotice}</p>}
        {chatState.referenceNotice && (
          <p className="notice" id="chat-reference-notice" role="status" aria-live="polite">
            {chatState.referenceNotice}
          </p>
        )}
        <form onSubmit={(event) => {
          event.preventDefault();
          const trimmed = question.trim();
          if (!trimmed || !result || !chatState.canAsk) return;
          const submittedTargetLabel = chatState.targetLabel;
          void run("chat", async () => {
            setChat(null);
            setChatTargetLabel(submittedTargetLabel);
            setChatTargetJobId(chatState.targetJob?.id ?? null);
            setChat(await askQuestion(resumeId, jobId, trimmed, result));
          });
        }}>
          <label htmlFor="question">Your question</label>
          <textarea id="question" value={question} maxLength={2000}
            aria-describedby={chatState.referenceNotice ? "chat-context chat-reference-notice" : "chat-context"}
            placeholder="Ask about the selected job, or name a displayed job such as Job #2."
            onChange={(event) => setQuestion(event.target.value)} />
          <button type="submit" disabled={pending !== null || !chatState.canAsk || !question.trim()}>
            {pending === "chat" ? "Answering..." : "Ask question"}
          </button>
        </form>
        {chat && (
          <ChatAnswer
            chat={chat}
            label={`${result?.mode === "mock" ? "Illustrative mock response" : "Answer"} about ${
              (chatTargetJobId ? jobDisplayLabel(chatTargetJobId, documents) : null)
                ?? chatTargetLabel ?? selectedJobLabel ?? job?.filename ?? "the selected job"
            }`}
          />
        )}
      </section>
      <footer>Candidate-facing guidance only. SkillBridge AI does not make hiring decisions.</footer>
      {deleteTarget && (
        <div className="dialog-backdrop">
          <section className="dialog" role="dialog" aria-modal="true" aria-labelledby="delete-dialog-title"
            aria-describedby="delete-dialog-description" onKeyDown={handleDialogKeyDown}>
            <h2 id="delete-dialog-title">Delete &ldquo;{deleteTarget.filename}&rdquo;?</h2>
            <p id="delete-dialog-description">
              This removes the {deleteTarget.document_type} from the backend and clears any analysis or chat that
              uses it. This cannot be undone.
            </p>
            <div className="dialog-actions">
              <button type="button" className="secondary" ref={cancelButton} onClick={closeDeleteConfirmation}>Cancel</button>
              <button type="button" ref={confirmButton} onClick={confirmDelete} disabled={pending !== null}>Delete document</button>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
