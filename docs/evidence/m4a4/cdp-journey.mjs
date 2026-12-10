// M4a.4 T0 browser journey (C.3 steps 1-12) plus indexing and forced-error evidence.
// Run with: node docs/evidence/m4a4/cdp-journey.mjs
// Requires Chrome started with --remote-debugging-port=9222 and the loopback T0 servers running.

import path from "node:path";
import { targetWs, connect, makeHelpers } from "./cdp-lib.mjs";

const REPO = path.resolve(import.meta.dirname, "..", "..", "..");
const SHOTS = path.join(REPO, "docs", "evidence", "m4a4", "screenshots");
const FIXTURES = path.join(REPO, "demo-data");
const APP = "http://127.0.0.1:5173/";

const log = (label, value) => console.log(`${label}: ${typeof value === "string" ? value : JSON.stringify(value)}`);
const check = (label, condition, detail = "") => {
  console.log(`${condition ? "PASS" : "FAIL"} ${label}${detail ? ` :: ${detail}` : ""}`);
  if (!condition) process.exitCode = 1;
};

const cdp = await connect(await targetWs());
const h = makeHelpers(cdp, SHOTS);
await cdp.send("Page.enable");
await cdp.send("Runtime.enable");
await cdp.send("DOM.enable");

const docIds = {};

async function selectOption(selector) {
  return h.evaluate(`document.querySelector(${JSON.stringify(selector)})?.value ?? ""`);
}

async function documentIds() {
  return h.evaluate(`(() => {
    const select = document.querySelector("#jobs-select");
    return Array.from(select?.options ?? []).map((o) => ({ value: o.value, text: o.textContent }));
  })()`);
}

const listCount = () => h.evaluate("document.querySelectorAll('.document-list li').length");

// Upload via the real file input. Retries only to absorb React mount/re-render timing;
// a user cannot trigger this race because the input is disabled while loading.
async function uploadFile(selector, file, expectedCount, label) {
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    await h.setFile(selector, file);
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if ((await listCount()) === expectedCount) return;
      await new Promise((r) => setTimeout(r, 150));
    }
    console.log(`retry upload ${label} (attempt ${attempt})`);
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error(`Upload never appeared in the document list: ${label}`);
}

// ---- Step 1: load the application -----------------------------------------
await cdp.send("Page.navigate", { url: APP });
await h.waitFor("!!document.querySelector('h1')", "app heading");
await h.waitFor(
  "!!document.querySelector('#resume-file') && !document.querySelector('#resume-file').disabled",
  "initial document load complete",
);
await new Promise((r) => setTimeout(r, 500));
log("STEP 1 heading", await h.evaluate("document.querySelector('h1').textContent"));
log("STEP 1 empty notice", await h.evaluate(
  "document.querySelector('section[aria-labelledby=documents-heading] .empty-state')?.innerText ?? ''",
));
check("STEP 1 no error alert on first load",
  await h.evaluate("document.querySelectorAll('[role=alert]').length === 0"));
await h.screenshot("01-initial-load");

// ---- Steps 2-5: uploads ----------------------------------------------------
await uploadFile("#resume-file", path.join(FIXTURES, "sample-resume.txt"), 1, "resume");
log("STEP 2 resume select value set", !!(await selectOption("#resume-select")));
docIds.resume = await selectOption("#resume-select");
await h.screenshot("02-resume-uploaded");

await uploadFile("#jobs-file", path.join(FIXTURES, "sample-job.txt"), 2, "first job");
docIds.job1 = await selectOption("#jobs-select");
await h.screenshot("03-first-job-uploaded");

await uploadFile("#jobs-file", path.join(FIXTURES, "sample-job-2.txt"), 3, "second job");
docIds.job2 = await selectOption("#jobs-select");

const options = await documentIds();
log("STEP 4 job options", options.map((o) => o.text));
check("STEP 4 both jobs remain listed and selectable", options.length === 3, `options=${options.length}`);
check("STEP 4 new job is selected", docIds.job2 !== docIds.job1 && docIds.job2 !== docIds.resume);
check("STEP 3-5 three documents present", (await listCount()) === 3);
check("STEP 3-5 each document shows vector indexing disabled",
  await h.evaluate(
    "document.querySelectorAll('.document-list .indexing').length === 3 && " +
    "Array.from(document.querySelectorAll('.document-list .indexing')).every((el) => el.innerText === 'Vector indexing not enabled.')",
  ));
check("STEP 9 no retry control is offered",
  await h.evaluate("!/retry/i.test(document.body.innerText) && document.querySelectorAll('.document-list button').length === 3"));
await h.screenshot("04-two-jobs-retained");

// ---- Steps 6-7: analysis and chat on the first job -------------------------
await h.selectValue("#jobs-select", docIds.job1);
await h.waitFor(`document.querySelector('[aria-label=\"Run analysis\"] h2').innerText.includes('sample-job.txt')`, "first job selected");
log("STEP 6 selected job heading", await h.evaluate("document.querySelector('[aria-label=\"Run analysis\"] h2').innerText"));

await h.clickSelector('[aria-label="Run analysis"] button');
await h.waitFor("document.body.innerText.includes('LOCAL MOCK PREVIEW')", "mock analysis result");
const analysisText = await h.evaluate("document.querySelector('.results').innerText");
log("STEP 6 results mode label", analysisText.split("\n").slice(0, 4).join(" | "));
check("STEP 6 mock label present", analysisText.includes("LOCAL MOCK PREVIEW"));
check("STEP 6 no percentage shown", !/\d+\s?%/.test(analysisText));
check("STEP 6 synthetic/deterministic wording",
  analysisText.includes("not AI analysis") && analysisText.includes("Review every line manually"));
check("STEP 6 no hiring/employability claim",
  !/(probability of being hired|employability|likely to be hired)/i.test(analysisText));
check("STEP 6 result bound to first job",
  analysisText.includes("sample-job.txt") && !analysisText.includes("sample-job-2.txt"));
await h.screenshot("05-mock-analysis-first-job");

await h.clickSelector("#question");
await h.typeText("How does my experience align with this job?");
await h.clickSelector('form button[type="submit"]');
await h.waitFor("!!document.querySelector('.chat-answer')", "mock chat answer");
const chatText = await h.evaluate("document.querySelector('.chat-answer').innerText");
log("STEP 7 chat label", chatText.split("\n")[0]);
check("STEP 7 labelled as illustrative mock",
  chatText.includes("Illustrative mock response") && chatText.includes("sample-job.txt"));
check("STEP 7 preview wording not an AI answer", chatText.includes("Local mock preview (not AI analysis)"));
check("STEP 7 no citation claim when cited_chunk_ids is empty",
  chatText.includes("No excerpt is cited in this response"));
check("STEP 7 retrieved excerpts kept under a disclosure",
  await h.evaluate("!!document.querySelector('.chat-answer details > summary')"));
check("STEP 7 retrieval block absent in lexical mode",
  await h.evaluate("document.querySelectorAll('.chat-answer .retrieval').length === 0"));
check("STEP 7 no Cited badge fabricated", await h.evaluate("document.querySelectorAll('.citation-badge').length === 0"));
log("STEP 7 retrieved excerpt count", await h.evaluate("document.querySelectorAll('.chat-answer blockquote').length"));
await h.screenshot("06-mock-chat-first-job");

// ---- Steps 8-10: second job selection, analysis, chat ----------------------
await h.selectValue("#jobs-select", docIds.job2);
await h.waitFor("!document.body.innerText.includes('LOCAL MOCK PREVIEW')", "result cleared on selection change");
check("STEP 8 previous result and chat cleared",
  await h.evaluate("document.querySelectorAll('.results').length === 0 && document.querySelectorAll('.chat-answer').length === 0"));
check("STEP 8 chat blocked until analysis",
  await h.evaluate("document.querySelector('form button[type=\"submit\"]').disabled === true"));

await h.clickSelector('[aria-label="Run analysis"] button');
await h.waitFor("document.body.innerText.includes('LOCAL MOCK PREVIEW')", "second analysis result");
const secondText = await h.evaluate("document.querySelector('.results').innerText");
check("STEP 9 result bound to second job",
  secondText.includes("sample-job-2.txt") && !secondText.includes("sample-job.txt"));
log("STEP 9 second analysis heading", secondText.split("\n")[1]);
await h.screenshot("07-mock-analysis-second-job");

await h.clickSelector("#question");
await h.typeText("What skills am I missing for this role?");
await h.clickSelector('form button[type="submit"]');
await h.waitFor("!!document.querySelector('.chat-answer')", "second chat answer");
const secondChat = await h.evaluate("document.querySelector('.chat-answer').innerText");
check("STEP 10 chat answer names the second job", secondChat.includes("sample-job-2.txt"));
await h.screenshot("08-mock-chat-second-job");

// ---- Step 12a: delete cancellation ----------------------------------------
log("STEP 12 documents before delete", await h.evaluate("document.querySelectorAll('.document-list li').length"));
await h.clickSelector('[aria-label="Delete sample-job-2.txt"]');
await h.waitFor("!!document.querySelector('[role=dialog]')", "delete dialog");
check("STEP 12a dialog names the file",
  (await h.evaluate("document.querySelector('[role=dialog]').innerText")).includes("sample-job-2.txt"));
check("STEP 12a dialog explains the consequence",
  (await h.evaluate("document.querySelector('[role=dialog]').innerText")).includes("clears any analysis or chat"));
await h.screenshot("09-delete-confirmation");
await h.clickSelector('[role=dialog] .dialog-actions button:first-child');
await h.waitFor("!document.querySelector('[role=dialog]')", "dialog closed on cancel");
check("STEP 12a cancelling keeps the document", (await listCount()) === 3);
await h.screenshot("10-delete-cancelled-document-retained");

// ---- Step 12b: delete confirmation ---------------------------------------
await h.clickSelector('[aria-label="Delete sample-job-2.txt"]');
await h.waitFor("!!document.querySelector('[role=dialog]')", "delete dialog reopened");
await h.clickSelector('[role=dialog] .dialog-actions button:last-child');
await h.waitFor("document.querySelectorAll('.document-list li').length === 2", "document deleted");
const afterDelete = await documentIds();
log("STEP 12b remaining job options", afterDelete.map((o) => o.text));
check("STEP 12b deleted document removed and other job retained",
  afterDelete.length === 2 && afterDelete.some((o) => o.text === "sample-job.txt"));
check("STEP 12b selected job cleared after its deletion",
  (await h.evaluate("document.querySelector('[aria-label=\"Run analysis\"] h2').innerText")).includes("none"));
check("STEP 12b results and chat cleared after deletion",
  await h.evaluate("document.querySelectorAll('.results').length === 0 && document.querySelectorAll('.chat-answer').length === 0"));
await h.screenshot("11-after-delete-consistent-state");

// ---- Step 18: forced error path (invalid PDF -> backend 422) --------------
const badPdf = path.join(FIXTURES, "tmp-m4a4-invalid.pdf");
const { writeFileSync, rmSync } = await import("node:fs");
writeFileSync(badPdf, "this is not a pdf");
for (let attempt = 1; attempt <= 3; attempt += 1) {
  await h.setFile("#jobs-file", badPdf);
  try {
    await h.waitFor("!!document.querySelector('[role=alert]')", "upload error alert", 4000);
    break;
  } catch (error) {
    if (attempt === 3) throw error;
  }
}
const alertText = await h.evaluate("document.querySelector('[role=alert]').innerText");
log("STEP 18 error alert", alertText);
check("STEP 18 invalid PDF shows actionable 422 guidance",
  alertText.includes("could not be processed") && alertText.includes("UTF-8 TXT"));
check("STEP 18 demo state not corrupted", (await listCount()) === 2);
await h.screenshot("12-forced-error-invalid-pdf");
rmSync(badPdf, { force: true });

log("JOURNEY_RESULT", process.exitCode === 1 ? "FAILURES PRESENT" : "ALL CHECKS PASSED");
cdp.close();
