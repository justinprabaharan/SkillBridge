// M4a.4 / C.5 backend restart and browser recovery evidence.
// Phase "pre":   build document + analysis + chat state, capture it.
// (operator stops the backend process here)
// Phase "down":  confirm a pending action fails with a recoverable message.
// (operator starts a new backend process here)
// Phase "after": reload the browser, confirm the empty/lost-memory state, recover by re-uploading.
// Run with: node docs/evidence/m4a4/cdp-restart.mjs <pre|down|after>

import path from "node:path";
import { targetWs, connect, makeHelpers } from "./cdp-lib.mjs";

const phase = process.argv[2];
if (!["pre", "down", "after"].includes(phase)) {
  throw new Error("Pass one of: pre, down, after");
}

const REPO = path.resolve(import.meta.dirname, "..", "..", "..");
const SHOTS = path.join(REPO, "docs", "evidence", "m4a4", "screenshots");
const FIXTURES = path.join(REPO, "demo-data");
const APP = "http://127.0.0.1:5173/";

const check = (label, condition, detail = "") => {
  console.log(`${condition ? "PASS" : "FAIL"} ${label}${detail ? ` :: ${detail}` : ""}`);
  if (!condition) process.exitCode = 1;
};

const cdp = await connect(await targetWs());
const h = makeHelpers(cdp, SHOTS);
for (const method of ["Page.enable", "Runtime.enable", "DOM.enable"]) await cdp.send(method);

const ready = () =>
  h.waitFor(
    "!!document.querySelector('#resume-file') && !document.querySelector('#resume-file').disabled",
    "app loaded",
  );

const upload = async (selector, file, expected) => {
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    await h.setFile(selector, file);
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      if ((await h.evaluate("document.querySelectorAll('.document-list li').length")) === expected) return;
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  throw new Error(`upload did not appear: ${file}`);
};

const optionsFor = (id) =>
  h.evaluate(`Array.from(document.querySelector(${JSON.stringify(id)}).options).map((o) => o.textContent)`);

if (phase === "pre") {
  await cdp.send("Page.navigate", { url: APP });
  await ready();
  await new Promise((r) => setTimeout(r, 400));
  const count = await h.evaluate("document.querySelectorAll('.document-list li').length");
  check("PRE documents are listed before restart", count >= 2, `count=${count}`);

  const resumeValue = await h.evaluate("document.querySelector('#resume-select').options[1].value");
  const jobValue = await h.evaluate("document.querySelector('#jobs-select').options[1].value");
  await h.selectValue("#resume-select", resumeValue);
  await h.selectValue("#jobs-select", jobValue);
  await h.clickSelector('[aria-label="Run analysis"] button');
  await h.waitFor("document.body.innerText.includes('LOCAL MOCK PREVIEW')", "analysis before restart", 20000);

  await h.clickSelector("#question");
  await h.typeText("How does my experience align with this job?");
  await h.clickSelector('form button[type="submit"]');
  await h.waitFor("!!document.querySelector('.chat-answer')", "chat before restart", 20000);

  const state = {
    documents: await h.evaluate("Array.from(document.querySelectorAll('.document-list .filename')).map((el) => el.innerText)"),
    jobOptions: await optionsFor("#jobs-select"),
    analysis: await h.evaluate("document.querySelector('.results')?.innerText.split('\\n')[0] ?? null"),
    chat: await h.evaluate("document.querySelector('.chat-answer h3')?.innerText ?? null"),
  };
  console.log("PRE_STATE", JSON.stringify(state));
  check("PRE analysis and chat are present before the restart",
    state.analysis === "LOCAL MOCK PREVIEW" && !!state.chat);
  await h.screenshot("18-before-backend-restart");
}

if (phase === "down") {
  check("DOWN browser still shows the pre-restart documents",
    (await h.evaluate("document.querySelectorAll('.document-list li').length")) >= 2);
  await h.clickSelector('[aria-label="Run analysis"] button');
  await h.waitFor("!!document.querySelector('[role=alert]')", "network error alert", 15000);
  const alert = await h.evaluate("document.querySelector('[role=alert]').innerText");
  console.log("DOWN_ALERT", alert);
  check("DOWN failing action shows a clear recoverable message",
    alert.includes("Cannot reach the backend") && alert.includes("retry"));
  check("DOWN no result is presented as available while the backend is down",
    (await h.evaluate("document.querySelectorAll('.results').length")) === 0);
  await h.screenshot("19-backend-stopped-error");
}

if (phase === "after") {
  await cdp.send("Page.navigate", { url: APP });
  await ready();
  await new Promise((r) => setTimeout(r, 600));
  const emptyState = {
    listCount: await h.evaluate("document.querySelectorAll('.document-list li').length"),
    jobOptions: await optionsFor("#jobs-select"),
    resumeOptions: await optionsFor("#resume-select"),
    notice: await h.evaluate("document.querySelector('section[aria-labelledby=documents-heading] .empty-state')?.innerText ?? ''"),
    results: await h.evaluate("document.querySelectorAll('.results').length"),
    chat: await h.evaluate("document.querySelectorAll('.chat-answer').length"),
    alerts: await h.evaluate("document.querySelectorAll('[role=alert]').length"),
  };
  console.log("AFTER_RELOAD_STATE", JSON.stringify(emptyState));
  check("AFTER reload shows an empty document list", emptyState.listCount === 0);
  check("AFTER no stale document options remain",
    emptyState.jobOptions.length === 1 && emptyState.resumeOptions.length === 1);
  check("AFTER empty state explains that memory-mode state was lost",
    emptyState.notice.includes("process memory") && emptyState.notice.includes("lost when the backend restarts"));
  check("AFTER no stale analysis or chat is presented",
    emptyState.results === 0 && emptyState.chat === 0 && emptyState.alerts === 0);
  await h.screenshot("20-after-restart-empty-state");

  await upload("#resume-file", path.join(FIXTURES, "sample-resume.txt"), 1);
  await upload("#jobs-file", path.join(FIXTURES, "sample-job.txt"), 2);
  check("AFTER re-upload after restart succeeds",
    (await h.evaluate("document.querySelectorAll('.document-list li').length")) === 2);
  const resumeValue = await h.evaluate("document.querySelector('#resume-select').value");
  const jobValue = await h.evaluate("document.querySelector('#jobs-select').value");
  check("AFTER re-uploaded documents are selected automatically", resumeValue !== "" && jobValue !== "");
  await h.clickSelector('[aria-label="Run analysis"] button');
  await h.waitFor("document.body.innerText.includes('LOCAL MOCK PREVIEW')", "analysis after recovery", 20000);
  check("AFTER a subsequent analysis works after recovery",
    (await h.evaluate("document.querySelectorAll('.results').length")) === 1);
  await h.screenshot("21-recovered-after-restart");
}

console.log(`RESTART_RESULT[${phase}]`, process.exitCode === 1 ? "FAILURES PRESENT" : "ALL CHECKS PASSED");
cdp.close();
