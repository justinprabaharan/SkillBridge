# Assignment demo script (3-4 minutes)

Use the mock-only local commands in the [README](../README.md#run-locally). Confirm `LOCAL MOCK PREVIEW` after analysis. Use only the three synthetic files in `demo-data`; do not log in to AWS, use Bedrock, upload personal documents, or expose a server beyond loopback. Start with a fresh backend if it is your own process; restarting deletes its in-memory documents. Do not stop or change another user's running service.

## Suggested recording sequence

| Time | Show and do | Suggested narration |
|---|---|---|
| 0:00-0:25 | Landing screen and demo notice. | "SkillBridge helps candidates compare one resume with multiple job descriptions for preparation, not hiring decisions. This local demo uses a deterministic mock, not AI; both comparison and chat are illustrative." |
| 0:25-0:55 | Upload `sample-resume.txt`, then `sample-job.txt` and `sample-job-2.txt` one at a time. Select `sample-job.txt`. | "These documents are synthetic. Both jobs remain available, and the selected resume can be reused." |
| 0:55-1:25 | Click **Analyze selected job**. Show the selected filenames, **LOCAL MOCK PREVIEW**, and one shared word and one unmatched line. | "This is literal word overlap, not a skill assessment. A shared word is not proof of proficiency; an unmatched word does not prove a candidate lacks a skill. Mock mode returns no alignment score." |
| 1:25-1:50 | Select `sample-job-2.txt`. Show that the old result disappears and chat requires a new analysis; analyze again. | "Changing the selected job clears the displayed result and answer. The server also rejects a stale or mismatched analysis for chat." |
| 1:50-2:25 | Ask `What Python experience is in the resume?` and expand **Retrieved document excerpts**. Show a resume and a job excerpt. | "This mock response is a fixed illustrative preview, not a genuine answer to my question. The references show the filename, section when recognized, and chunk ID; TXT has no page number. They identify retrieved source text, not proof that any interpretation or answer is correct." |
| 2:25-3:05 | Show the architecture diagram below or [architecture documentation](architecture.md). | "React and TypeScript call FastAPI. The backend extracts and chunks documents. Chat uses selected-document BM25 lexical retrieval; structured AI analysis instead sends the selected documents and chunk-addressed evidence to the configured provider. A provider boundary supports the offline mock and a direct boto3 Bedrock Converse adapter. For AI output, Python validates structure and provenance and calculates the weighted score." |
| 3:05-3:35 | Return to the app; optionally choose an unsupported file to show the error. | "The demo runs locally with in-memory storage and no real authentication. BM25 is not semantic retrieval, and provenance is not proof of correctness. Live Bedrock behavior and quality after the current changes remain unverified. A production version needs authentication, persistence, and coordinated multi-worker state." |
| 3:35-3:45 | Closing screen. | "This is a reproducible prototype for candidate preparation, with limitations clearly shown and human review required." |

If time is tight, prepare the three file paths before recording. Selecting the repository's `README.md` demonstrates the unsupported-extension error; the frontend rejects it before upload.

## Architecture visual

```text
Browser: React + TypeScript + Vite
           |
           v
FastAPI -> validation, extraction, page/section-aware chunks -> in-memory store
           |                                           |
           | selected resume + job                     +-> BM25 lexical chat excerpts
           v
Provider boundary -> mock preview OR boto3 Bedrock Runtime Converse
           |
           v
AI mode: structured validation + source-span checks + Python score
Mock mode: literal word overlap, no score; illustrative chat
```

In AI mode, provenance checks reconstruct quotes from validated selected-resume chunks, but do not establish semantic correctness. Chat excerpts are retrieved context, not independently verified citations for every answer claim. In mock mode the displayed shared words have no analysis source reference; demonstrate source information using the chat excerpts instead.

## Screenshot checklist

Capture these yourself during the mock run; this checklist does not assert that new screenshots have been taken.

- [ ] Landing screen including the demo notice.
- [ ] Synthetic resume and both synthetic jobs in the document lists.
- [ ] First or second job's `LOCAL MOCK PREVIEW` results, with selected filenames.
- [ ] Expanded chat excerpts with filename, section and chunk information.
- [ ] Follow-up chat with its illustrative mock response label.
- [ ] Architecture diagram above or the architecture documentation.

Existing images in `docs/screenshots` are historical; inspect them before reuse and do not assume they depict the current UI or this verification.

## Do not claim

Do not present the mock output as model-generated analysis or conversational intelligence, a hiring decision, a skill-gap diagnosis, or an alignment score. Do not say BM25 uses embeddings, source presence proves semantic truth, live Bedrock quality is verified, or the prototype is deployed or production-ready. The developer should supply their own personal decisions and reflections; do not invent them.
