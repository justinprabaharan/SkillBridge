# Nova Lite grounding audit

## Previous professional-experience misclassification

The repository does not contain the exact prompt, response, or resume from the earlier Nova Lite demonstration, so the historical response cannot be attributed conclusively to one model invocation. The current implementation does contain a reproducible defect that can produce the same result.

`Chunk.section` exists, but ingestion never populates it. The analysis prompt sends each resume chunk's text and IDs, but omits its filename, page number, and section. A chunk can therefore contain multiple resume sections without telling the model which section a passage belongs to. After generation, `_is_personal_context` searches 180 characters before and 80 characters after a cited passage for terms such as “personal project”; it does not stop at section headings. `_refine_classification` then changes a full assessment to partial and replaces its explanation with “The cited passage describes a personal project, not professional experience.” Thus a valid quote in “Professional Experience” can be misclassified when an adjacent project section falls inside that fixed window. The same missing section metadata also leaves the model free to confuse sections before validation.

This is the most precise repository-level root cause available; it is not proof that the historical output took this path. The correction must preserve section boundaries and use source-section metadata rather than proximity across arbitrary text.

## Existing flow and limits at audit time

| Stage | Current behavior and grounding limit |
|---|---|
| Extraction | TXT and DOCX text are extracted as a single page-less text unit; PDFs retain page numbers. Paragraph/line text is retained, but section names and styles are not modeled. |
| Chunking | Chunks preserve document ID, page where available, offsets, and stable chunk ID. They do not have a section label and may span section boundaries. |
| Retrieval | Analysis does **not** use BM25: it sends the full selected resume and job plus all resume chunks. Chat uses owner-, type-, and document-filtered BM25 to select up to three chunks from each selected document. |
| Analysis prompt | It requests structured JSON and chunk-local evidence references, and treats document text as untrusted. It does not pass source filename/page/section in each evidence record. |
| Schema and evidence validation | Pydantic rejects malformed/extra fields and invalid classifications. Referenced evidence must belong to the selected resume and valid chunk offsets; the public quote is reconstructed from that chunk. Legacy quote-only evidence is accepted if it is an exact substring of a selected source. These checks prove provenance, not semantic support, correct section, job relevance, or explanation truth. |
| Classification checks | Version floors, stated duration requirements, AWS specificity, skills headings, and personal-project wording have deterministic safeguards. Skills and project checks rely on text heuristics; the project heuristic can cross headings. Dates are not used to calculate tenure, but arbitrary model-generated duration claims are not generally checked. |
| Chat context | The API rejects missing, stale, altered, or mismatched analysis and rechecks document identity/version after generation. It retrieves from the exact selected resume and job, but sends only the question and retrieved excerpts, not the validated analysis. Free-form chat text is not checked against those excerpts; it can still make unsupported claims. |
| Presentation | The UI labels MockProvider output as non-AI and avoids showing an AI score for it. AI evidence quotes are displayed without their validated source metadata, and the chat UI calls retrieved excerpts “not verified citations.” |

The backend's ownership checks, selected-document filters, generation-ID equality, document-version checks, output-schema validation, and sanitized logging were valuable existing safeguards and remain in place. Offline tests mock Bedrock; this audit did not authenticate, create an AWS client for live use, or invoke the service.

## Offline corrections

The implementation now recognizes common experience, project, education, certification, and skills headings; splits chunks at recognized section boundaries; and carries the filename, page, section name/type, document ID, and chunk ID through analysis and chat prompts. Source metadata returned to the frontend is built from the validated chunk, not accepted from the model. The analysis validator checks job membership and exact named-skill support, downgrades keyword-only evidence, distinguishes section types, rejects ambiguous/forged provenance, and refuses to infer tenure from dates. Chat receives the server-validated analysis for the exact selected documents, and an unselected-job comparison request requires selection and fresh analysis instead of silently switching context.

These are deterministic safeguards, not proof of semantic entailment or live Nova Lite quality. Headings outside the recognized set may remain unlabeled; lexical BM25 can miss relevant phrasing; free-form follow-up answers and recommendation quality still require review against the synthetic source documents.

## December 2 live-validation false negative

The saved API result for the synthetic production-services case contains the explanation emitted when a **non-missing** model assessment has a valid citation or quote, but neither the expanded citation nor any resume chunk matches the entire model-supplied skill name. The model named the requirement `build and maintain production APIs with Python and FastAPI`; the source instead says `Built and maintained production services using Python and FastAPI on AWS`. Exact whole-name matching therefore changed the assessment to missing. AWS was separately recognized by the AWS-specific matcher. The original model JSON was not retained, so its exact classification and selected span cannot be determined. The saved upload and the pipeline show that analysis passes all selected resume chunks and the full selected documents, not BM25 results; the synthetic professional passage was in the prompt.

Analysis now recognizes the two technology names in the supported combined-requirement forms independently, requires both in one source passage for a complete match, and searches selected, ownership-checked chunks when a citation is irrelevant or omitted. A single technology yields at most partial evidence. An uncited model assessment is treated as unverified, not accepted on its own. The narrow deterministic full fallback requires a recognized professional section, both technologies and the explicit production-use wording, with no extra unverified requirement in the description; other recovered mentions remain partial. Invalid or forged references are still rejected, and negated mentions do not count as evidence. The score continues to be computed only after these checks.

This is not general semantic verification: other phrasings or unrecognized headings may remain partial or missing, separate passages are not combined to prove a paired requirement, and recommendations and free-form chat may still need human review. The live model's behavior after the fix has not been tested; no additional inference is implied by these offline checks.

## December 2 professional-experience false positive

An additional false positive was confirmed: a requirement for professional experience could remain full when its validated evidence came from a summary or another non-employment section, if the passage itself contained the words “professional experience.” That literal phrase did not establish the passage's section, and an unrelated action verb alongside a technology mention could make the passage appear stronger than it was.

Classification now requires validated `professional_experience` section metadata for a full assessment of an explicit professional-experience requirement. The phrase in the evidence no longer bypasses that restriction. Requirement matching also recognizes a named technology or technology pair within wording such as “professional Python and FastAPI experience.” A valid citation must still support the named skill; an unrelated citation is rejected or replaced only through the existing validated evidence-recovery path. Recognized alternative employment headings continue to classify as professional experience.

Offline regression coverage checks summaries, skills lists, personal projects, unknown headings, unrelated citations, and valid evidence under professional-experience headings. Non-professional or unrecognized sections may support partial assessments when the cited passage actually supports the requirement, but cannot independently establish full professional experience. Unrecognized employment headings remain a conservative limitation; no live model behavior or semantic entailment is implied.
