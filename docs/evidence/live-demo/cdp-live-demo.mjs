// Genuine live-mode browser capture for SkillBridge AI.
//
// Run with: node docs/evidence/live-demo/cdp-live-demo.mjs
// Requires Chrome on --remote-debugging-port=9222, the backend in live Bedrock
// mode on 127.0.0.1:8000, and the Vite dev server on 127.0.0.1:5173.
//
// This script only drives the real application; it does not stub the API.  A
// failure is reported instead of being replaced by mock-mode evidence.

import path from "node:path";
import fs from "node:fs";
import { targetWs, connect, makeHelpers } from "../m4a4/cdp-lib.mjs";

const REPO = path.resolve(import.meta.dirname, "..", "..", "..");
const SHOTS = path.join(REPO, "docs", "evidence", "live-demo", "screenshots");
const FIXTURES = path.join(REPO, "demo-data");
const APP = "http://127.0.0.1:5173/";
const TRANSCRIPT = path.join(REPO, "docs", "evidence", "live-demo", "ui-transcript.txt");

const lines = [];
const log = (label, value) => {
  const rendered = typeof value === "string" ? value : JSON.stringify(value);
  const line = `${label}: ${rendered}`;
  lines.push(line);
  console.log(line);
};
const check = (label, condition, detail = "") => {
  const line = `${condition ? "PASS" : "FAIL"} ${label}${detail ? ` :: ${detail}` : ""}`;
  lines.push(line);
  console.log(line);
  if (!condition) process.exitCode = 1;
};

const cdp = await connect(await targetWs());
const h = makeHelpers(cdp, SHOTS);
await cdp.send("Page.enable");
await cdp.send("Runtime.enable");
await cdp.send("DOM.enable");
await cdp.send("Emulation.setDeviceMetricsOverride", {
  width: 1280,
  height: 1000,
  deviceScaleFactor: 1,
  mobile: false,
});

// Capture a single element at full height.  The page is taller than the CDP
// clip limit, so whole-page captures would cut the chat off.
async function screenshotElement(name, selector) {
  const rect = await h.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return null;
    el.scrollIntoView({ block: "start" });
    const r = el.getBoundingClientRect();
    return {
      x: r.x + window.scrollX,
      y: r.y + window.scrollY,
      width: r.width,
      height: r.height,
    };
  })()`);
  if (!rect) throw new Error(`No element to capture: ${selector}`);
  const { data } = await cdp.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
    clip: {
      x: rect.x,
      y: rect.y,
      width: Math.ceil(rect.width),
      height: Math.ceil(rect.height),
      scale: 1,
    },
  });
  const file = path.join(SHOTS, `${name}.png`);
  fs.mkdirSync(SHOTS, { recursive: true });
  fs.writeFileSync(file, Buffer.from(data, "base64"));
  return file;
}

const listCount = () => h.evaluate("document.querySelectorAll('.document-list li').length");

async function uploadFile(selector, file, expectedCount, label) {
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    await h.setFile(selector, file);
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      if ((await listCount()) === expectedCount) return;
      const alert = await h.evaluate(
        "document.querySelector('[role=alert]')?.innerText ?? ''",
      );
      if (alert) throw new Error(`Upload ${label} failed: ${alert}`);
      await new Promise((r) => setTimeout(r, 300));
    }
    log(`UPLOAD_RETRY ${label}`, attempt);
  }
  throw new Error(`Upload never appeared in the document list: ${label}`);
}

// ---- Landing / dashboard ------------------------------------------------
await cdp.send("Page.navigate", { url: APP });
await h.waitFor("!!document.querySelector('h1')", "app heading", 30000);
await h.waitFor(
  "!!document.querySelector('#resume-file') && !document.querySelector('#resume-file').disabled",
  "initial load complete",
  30000,
);
await new Promise((r) => setTimeout(r, 500));
log("STEP 1 heading", await h.evaluate("document.querySelector('h1').textContent"));
log("STEP 1 mode notice", await h.evaluate("document.querySelector('.notice')?.innerText ?? ''"));
check(
  "STEP 1 no error alert on first load",
  await h.evaluate("document.querySelectorAll('[role=alert]').length === 0"),
);
await h.screenshot("01-landing-dashboard");

// ---- Synthetic uploads --------------------------------------------------
await uploadFile("#resume-file", path.join(FIXTURES, "sample-resume.txt"), 1, "resume");
log(
  "STEP 2 resume indexing line",
  await h.evaluate("document.querySelector('.document-list .indexing')?.innerText ?? ''"),
);
await uploadFile("#jobs-file", path.join(FIXTURES, "sample-job.txt"), 2, "job");
check("STEP 3 two documents uploaded", (await listCount()) === 2);
await h.screenshot("02-document-upload");
const resumeId = await h.evaluate("document.querySelector('#resume-select')?.value ?? ''");
const jobId = await h.evaluate("document.querySelector('#jobs-select')?.value ?? ''");
check("STEP 3 resume and job selected", Boolean(resumeId && jobId));

// ---- Live structured analysis ------------------------------------------
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let errorScreenshotTaken = false;

async function captureProviderError(label, message) {
  log(`${label} provider error`, message);
  check(
    `${label} provider error is surfaced and not replaced by mock output`,
    /provider|invalid output|failed|unavailable/i.test(message),
    message,
  );
  if (!errorScreenshotTaken) {
    await h.screenshot("06-live-provider-error");
    errorScreenshotTaken = true;
  }
}

async function runLiveAnalysis(maxAttempts = 2) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const started = Date.now();
    const hadErrorBefore = await h.evaluate(
      "document.querySelector('[role=alert]')?.innerText ?? ''",
    );
    await h.clickSelector('[aria-label="Run analysis"] button');
    const deadline = Date.now() + 240000;
    let alert = "";
    while (Date.now() < deadline) {
      const currentAlert = await h.evaluate(
        "document.querySelector('[role=alert]')?.innerText ?? ''",
      );
      if (currentAlert && currentAlert !== hadErrorBefore) {
        alert = currentAlert;
        break;
      }
      if (await h.evaluate("!!document.querySelector('.results')")) break;
      await sleep(250);
    }
    if (!alert) {
      return ((Date.now() - started) / 1000).toFixed(1);
    }
    await captureProviderError(`STEP 4 analysis attempt ${attempt}`, alert);
    await sleep(2000);
  }
  throw new Error("Live analysis failed after retries; stopping instead of using mock mode.");
}

const elapsed = await runLiveAnalysis();
const resultsText = await h.evaluate("document.querySelector('.results')?.innerText ?? ''");
log("STEP 4 analysis elapsed seconds", elapsed);
log("STEP 4 eyebrow", await h.evaluate("document.querySelector('.results .eyebrow')?.innerText ?? ''"));
check(
  "STEP 4 result is AI mode, not mock",
  resultsText.includes("YOUR RESULTS") && resultsText.includes("Resume-job alignment"),
);
check("STEP 4 alignment score rendered", await h.evaluate("!!document.querySelector('.percentage')"));
log("STEP 4 score", await h.evaluate("document.querySelector('.percentage')?.innerText ?? ''"));
check(
  "STEP 4 at least one verified resume evidence quote rendered",
  await h.evaluate("document.querySelectorAll('.results blockquote').length > 0"),
);
log(
  "STEP 4 evidence sources",
  await h.evaluate("document.querySelectorAll('.results .source-reference').length"),
);
check(
  "STEP 4 skill assessments rendered",
  await h.evaluate("document.querySelectorAll('.results .assessment-title h4').length > 0"),
);
log(
  "STEP 4 skills",
  await h.evaluate(
    "Array.from(document.querySelectorAll('.results .assessment-title h4')).map((el) => el.textContent)",
  ),
);
log("STEP 4 recommendations", await h.evaluate("document.querySelectorAll('.results .recommendations .card').length"));
check(
  "STEP 4 evidence-backed recommendations rendered",
  await h.evaluate("document.querySelectorAll('.results .recommendations .card').length === 2"),
);
await screenshotElement("03-live-analysis-evidence", ".results");

// ---- Live grounded RAG chat --------------------------------------------
async function askLiveQuestion(question, label, maxAttempts = 3) {
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const beforeAnswer = await h.evaluate(
      "document.querySelector('.chat-answer')?.innerText ?? ''",
    );
    const beforeAlert = await h.evaluate(
      "document.querySelector('[role=alert]')?.innerText ?? ''",
    );
    await h.clickSelector("#question");
    await h.evaluate("document.querySelector('#question').select()");
    await h.typeText(question);
    await h.clickSelector('form button[type="submit"]');
    const deadline = Date.now() + 180000;
    let outcome = null;
    let sawAlertClear = false;
    while (Date.now() < deadline) {
      const alert = await h.evaluate(
        "document.querySelector('[role=alert]')?.innerText ?? ''",
      );
      if (!alert) sawAlertClear = true;
      // A retried request clears the error first, so identical error text still
      // counts as a new failure once the alert has been observed clearing.
      if (alert && (alert !== beforeAlert || sawAlertClear)) {
        outcome = { error: alert };
        break;
      }
      const answer = await h.evaluate(
        "document.querySelector('.chat-answer')?.innerText ?? ''",
      );
      if (answer && answer !== beforeAnswer) {
        outcome = { answer };
        break;
      }
      await sleep(250);
    }
    if (!outcome) throw new Error(`Timed out waiting for ${label}`);
    if (outcome.error) {
      await captureProviderError(`${label} attempt ${attempt}`, outcome.error);
      await sleep(2000);
      continue;
    }
    return outcome.answer;
  }
  throw new Error(`${label} failed after retries; stopping instead of using mock mode.`);
}

// Source-attribution question: the live pilot's most reliable grounded shape.
const chatText = await askLiveQuestion(
  "Which resume passage mentions AWS services?",
  "STEP 5 chat",
);
log("STEP 5 chat answer", chatText);
check(
  "STEP 5 retrieval summary present (hybrid RAG)",
  await h.evaluate("!!document.querySelector('.chat-answer .retrieval')"),
);
check(
  "STEP 5 at least one cited excerpt marked Cited",
  await h.evaluate("document.querySelectorAll('.chat-answer .citation-badge').length > 0"),
);
check(
  "STEP 5 cited excerpt count",
  await h.evaluate("document.querySelectorAll('.chat-answer blockquote').length > 0"),
);
// Expand the retrieved-excerpt disclosure so the Cited badge is visible.
await h.evaluate(
  "document.querySelectorAll('.chat-answer details').forEach((el) => { el.open = true; })",
);
await screenshotElement("04-live-rag-chat-citations", ".chat-answer");

// ---- Abstention on unsupported evidence --------------------------------
const secondText = await askLiveQuestion(
  "Does the candidate have quantum chemistry experience?",
  "STEP 6 insufficient-evidence chat",
);
log("STEP 6 insufficient-evidence answer", secondText);
check(
  "STEP 6 unsupported question abstains instead of inventing evidence",
  /cannot answer reliably|insufficient|not enough evidence/i.test(secondText),
);
await screenshotElement("05-live-insufficient-evidence", ".chat-answer");

fs.writeFileSync(TRANSCRIPT, lines.join(String.fromCharCode(10)) + String.fromCharCode(10), "utf8");
log("LIVE_UI_RESULT", process.exitCode === 1 ? "FAILURES PRESENT" : "ALL CHECKS PASSED");
cdp.close();
