# Demo limitations and verification

## Scope and limitations

- The supported demo is local and mock-only. Mock analysis compares literal words and has no score; mock chat is a fixed illustrative preview, not an AI answer. Shared words do not demonstrate skills, and absence of a word is not evidence that a person lacks a skill.
- The optional AI adapter calls Amazon Bedrock Runtime Converse directly through boto3. The intended pilot model is `amazon.nova-lite-v1:0` in `ap-southeast-2`. The current application and its output quality have not been verified by live Bedrock inference after the offline grounding corrections. Historical reports or saved responses do not establish current quality. This demo makes no AWS calls.
- Analysis prompts in AI mode include the selected resume and job, chunk-addressed resume text and a structured schema. The application validates the response and source spans; Python assigns weights and calculates the score rather than trusting a model-provided score. Provenance establishes source-text presence, not semantic correctness. Recommendations and free-form answers require human review.
- Chat uses BM25 lexical ranking on chunks of the selected documents. There are no embeddings or vector database; synonyms and relevant passages can be missed. Source references identify retrieved context, not verified support for every answer. Plain TXT and DOCX have no page numbers; section headings may not be recognized.
- PDF, DOCX and UTF-8 TXT extraction can fail on malformed, encrypted, image-only or unsupported files. There is no OCR. Size and parser limits apply; parsing is not process-isolated.
- The development identity header is spoofable and is not authentication. Documents, chunks and analyses are process-local and lost on restart; refreshing loses UI selections and displayed results. Locks and state are not coordinated across workers. There is no production deployment.
- Before production, separately design real authentication and authorization, durable storage and deletion, multi-worker consistency, parser isolation, operational controls and evaluated model safeguards. These are not delivered by this demo.

## Current offline checks

On 2026-12-02, using system Python because the existing `.venv` lacked the dependencies, and with `LLM_PROVIDER=mock`:

| Check | Result | Scope |
|---|---|---|
| Backend `python -m pytest -q` | 341 passed, 6 deprecation warnings | Offline tests and mocked providers; not live inference. |
| Frontend `npm.cmd test` | 5 passed | Vite local-binding configuration; not component or browser tests. |
| `npx.cmd tsc -b --pretty false` and `npm.cmd run build` | Passed | TypeScript check and Vite production build; not deployment approval. |
| `python scripts\evaluate_benchmark.py --mode deterministic` | 18/18 passed | Score arithmetic on fixture classifications only; classification and evidence quality were not measured. |
| Python source compilation | 26 files compiled in memory | Syntax only. |
| `git diff --check` | Passed | Tracked diff whitespace check; Git reported an existing line-ending warning for `backend/tests/test_api.py`. |

These are a snapshot of the working tree, not a guarantee for future changes. See the [evaluation plan](evaluation.md) for the distinction between deterministic checks and model evaluation.

## Local demonstration verification

The browser workflow was exercised against an isolated mock backend and frontend on loopback, using the synthetic fixtures. Both jobs remained selectable; changing jobs cleared the displayed first result and chat, and the second analysis and illustrative chat returned. Reanalysis cleared the old chat; deliberately mismatched and stale chat requests returned 409. An unsupported `.md` selection produced a visible error before upload. Expanded excerpts showed selected-document source information. At a 375-pixel viewport, the checked page did not overflow horizontally. A deliberately stalled browser request showed the disabled `Analyzing...` state; the interception itself timed out and is not evidence of a backend delay. A React root warning appeared during development hot reload after editing, but was not observed on a fresh page. The verification does not establish live model behavior or replace a human review of the recording.

The usual ports 8000 and 5173 were already occupied by existing processes, which were left untouched. For isolation, verification used the same loopback and disabled-proxy-header settings on backend port 8002, plus Vite on port 5175 with matching CORS. Thus the exact standard-port launcher sequence was not exercised in this shared environment. See the [demo script](demo-script.md) for the recording sequence and screenshot checklist.

Developer's own engineering motivations, personal contribution narrative and reflections require the developer's review and words.
