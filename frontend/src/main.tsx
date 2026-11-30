import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

type UploadKind = "resume" | "jobs";

function App() {
  const [message, setMessage] = useState("Upload a resume and one or more job descriptions to begin.");
  const [busy, setBusy] = useState(false);

  async function upload(kind: UploadKind, files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      for (const file of Array.from(files)) {
        const form = new FormData();
        form.append("file", file);
        const response = await fetch(`http://localhost:8000/api/documents/${kind}`, { method: "POST", body: form });
        if (!response.ok) throw new Error(await response.text());
      }
      setMessage(`${files.length} ${kind === "resume" ? "resume" : "job"} file(s) processed successfully.`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <header><span className="eyebrow">SKILLBRIDGE AI</span><h1>Understand your fit. Discover your gaps.</h1><p>Evidence-backed career preparation for your next opportunity.</p></header>
      <section className="grid">
        <label className="card"><span className="icon">01</span><h2>Upload your resume</h2><p>PDF, DOCX, or TXT up to 10 MB.</p><input type="file" accept=".pdf,.docx,.txt" onChange={(event) => upload("resume", event.target.files)} disabled={busy} /></label>
        <label className="card"><span className="icon">02</span><h2>Add job descriptions</h2><p>Select multiple roles to compare your fit.</p><input type="file" multiple accept=".pdf,.docx,.txt" onChange={(event) => upload("jobs", event.target.files)} disabled={busy} /></label>
      </section>
      <section className="status"><strong>{busy ? "Processing..." : "Workspace status"}</strong><p>{message}</p></section>
      <footer>Candidate-facing guidance only. SkillBridge AI does not make hiring decisions.</footer>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
