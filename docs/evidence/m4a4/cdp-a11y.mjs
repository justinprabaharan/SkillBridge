// M4a.4 M4A-AC-026 accessibility verification (H.7) against the running T0 app.
// Keyboard-only navigation, visible focus, dialog focus management, AX tree snapshot.
// Run with: node docs/evidence/m4a4/cdp-a11y.mjs

import fs from "node:fs";
import path from "node:path";
import { targetWs, connect, makeHelpers } from "./cdp-lib.mjs";

const REPO = path.resolve(import.meta.dirname, "..", "..", "..");
const SHOTS = path.join(REPO, "docs", "evidence", "m4a4", "screenshots");
const AX_FILE = path.join(REPO, "docs", "evidence", "m4a4", "accessibility-tree.json");
const APP = "http://127.0.0.1:5173/";

const check = (label, condition, detail = "") => {
  console.log(`${condition ? "PASS" : "FAIL"} ${label}${detail ? ` :: ${detail}` : ""}`);
  if (!condition) process.exitCode = 1;
};

const cdp = await connect(await targetWs());
const h = makeHelpers(cdp, SHOTS);
for (const method of ["Page.enable", "Runtime.enable", "DOM.enable", "Accessibility.enable"]) {
  await cdp.send(method);
}

const activeInfo = () =>
  h.evaluate(`(() => {
    const el = document.activeElement;
    if (!el || el === document.body) return { tag: "body" };
    const style = getComputedStyle(el);
    return {
      tag: el.tagName.toLowerCase(),
      id: el.id || null,
      type: el.getAttribute("type"),
      role: el.getAttribute("role"),
      name: el.getAttribute("aria-label") || el.labels?.[0]?.innerText || el.innerText?.slice(0, 40) || null,
      outline: style.outlineStyle === "none" ? "none" : \`\${style.outlineStyle} \${style.outlineWidth} \${style.outlineColor}\`,
      focusVisible: el.matches(":focus-visible"),
    };
  })()`);

const focusSelector = async (selector) => {
  const ok = await h.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return false;
    el.focus();
    return document.activeElement === el;
  })()`);
  if (!ok) throw new Error(`Could not focus ${selector}`);
};

// ---- Load a known state ----------------------------------------------------
await cdp.send("Page.navigate", { url: APP });
await h.waitFor(
  "!!document.querySelector('#resume-file') && !document.querySelector('#resume-file').disabled",
  "app loaded",
);
await new Promise((r) => setTimeout(r, 400));

// ---- Logical tab order -----------------------------------------------------
await h.evaluate("document.body.focus(); document.activeElement?.blur()");
const tabOrder = [];
for (let step = 0; step < 14; step += 1) {
  await h.tabKey(false);
  const info = await activeInfo();
  tabOrder.push(info);
  console.log(`TAB ${step + 1}: ${JSON.stringify(info)}`);
}
const bodyStops = tabOrder.filter((item) => item.tag === "body").length;
check("TAB no control is unreachable; at most one wrap stop at the page boundary", bodyStops <= 1,
  `body stops=${bodyStops}`);
check(
  "TAB every focused control has a visible focus indicator",
  tabOrder.filter((item) => item.tag !== "body").every((item) => item.focusVisible && item.outline !== "none"),
  tabOrder.filter((i) => i.tag !== "body" && (!i.focusVisible || i.outline === "none")).map((i) => i.id || i.name).join(","),
);
const ids = tabOrder.map((item) => item.id).filter(Boolean);
check("TAB order reaches resume controls before job controls",
  ids.indexOf("resume-file") >= 0 && ids.indexOf("resume-file") < ids.indexOf("jobs-select"),
  ids.join(" > "));
check("TAB reaches the chat question field and the delete controls",
  ids.includes("question") && tabOrder.some((i) => i.name === "Delete sample-job.txt"));
console.log("TAB analysis button state", JSON.stringify(await h.evaluate(`(() => {
  const el = document.querySelector('[aria-label="Run analysis"] button');
  return { exists: !!el, disabled: el?.disabled ?? null };
})()`)));

// Reverse tab direction.
await h.tabKey(true);
const backward = await activeInfo();
check("TAB Shift+Tab moves focus backwards", backward.tag !== "body", JSON.stringify(backward));
await h.screenshot("13-keyboard-focus-indicator");

// ---- Keyboard-only selection and analysis ---------------------------------
await focusSelector("#resume-select");
await h.key("ArrowDown");
await new Promise((r) => setTimeout(r, 400));
await h.key("Escape");
const resumeValue = await h.evaluate("document.querySelector('#resume-select').value");
check("KEYBOARD resume selection changes with the arrow key", resumeValue !== "", resumeValue);

await focusSelector("#jobs-select");
await h.key("ArrowDown");
await new Promise((r) => setTimeout(r, 400));
await h.key("Escape");
const jobValue = await h.evaluate("document.querySelector('#jobs-select').value");
const jobLabel = await h.evaluate("document.querySelector('[aria-label=\"Run analysis\"] h2').innerText");
check("KEYBOARD job selection changes with the arrow key", jobValue !== "", jobValue);
console.log(`KEYBOARD selected job after ArrowDown: ${jobLabel}`);
await h.screenshot("14-keyboard-job-selected");

console.log("KEYBOARD analysis button state", JSON.stringify(await h.evaluate(`(() => {
  const el = document.querySelector('[aria-label="Run analysis"] button');
  return { exists: !!el, disabled: el?.disabled ?? null, job: document.querySelector('#jobs-select').value !== "" };
})()`)));

// Sample live regions while the action is in flight.
await h.evaluate(`(() => {
  window.__m4a4Seen = [];
  window.__m4a4Timer = setInterval(() => {
    document.querySelectorAll('[role=status],[role=alert],[aria-live]').forEach((el) => {
      const entry = { role: el.getAttribute('role'), live: el.getAttribute('aria-live'), text: el.innerText.trim().slice(0, 90) };
      if (entry.text && !window.__m4a4Seen.some((s) => s.text === entry.text)) window.__m4a4Seen.push(entry);
    });
  }, 40);
  return true;
})()`);
await focusSelector('[aria-label="Run analysis"] button');
await h.key(" ");
await h.waitFor("document.body.innerText.includes('LOCAL MOCK PREVIEW')", "keyboard analysis", 20000);
const seen = await h.evaluate("(() => { clearInterval(window.__m4a4Timer); return window.__m4a4Seen; })()");
console.log("LIVE_REGIONS", JSON.stringify(seen));
check("STATUS loading state is announced through a status region",
  seen.some((entry) => entry.role === "status" && /Analyzing selected job/.test(entry.text)));
check("KEYBOARD Space activates analysis exactly once",
  (await h.evaluate("document.querySelectorAll('.results').length")) === 1);
await h.screenshot("15-keyboard-analysis");



// ---- Dialog: focus management, trap, Escape -------------------------------
const countBefore = await h.evaluate("document.querySelectorAll('.document-list li').length");
await focusSelector('[aria-label="Delete sample-job.txt"]');
await h.key("Enter");
await h.waitFor("!!document.querySelector('[role=dialog]')", "dialog opened by keyboard");
const initial = await activeInfo();
check("DIALOG initial focus is on Cancel", initial.name === "Cancel", JSON.stringify(initial));
await h.screenshot("16-keyboard-delete-dialog");

await h.tabKey(false);
const afterTab = await activeInfo();
check("DIALOG Tab moves to the confirm button", afterTab.name?.includes("Delete document"), JSON.stringify(afterTab));

await h.tabKey(false);
const wrapped = await activeInfo();
check("DIALOG Tab from the confirm button wraps back to Cancel", wrapped.name === "Cancel", JSON.stringify(wrapped));

await h.tabKey(true);
const backWrapped = await activeInfo();
check("DIALOG Shift+Tab from Cancel wraps to the confirm button",
  backWrapped.name?.includes("Delete document"), JSON.stringify(backWrapped));

await h.key("Escape");
await h.waitFor("!document.querySelector('[role=dialog]')", "dialog closed by Escape");
await new Promise((r) => setTimeout(r, 250));
const afterEscape = await activeInfo();
check("DIALOG Escape cancels and restores focus to the Delete trigger",
  afterEscape.name === "Delete sample-job.txt", JSON.stringify(afterEscape));
check("DIALOG Escape leaves the document present",
  (await h.evaluate("document.querySelectorAll('.document-list li').length")) === countBefore);

// Cancel path by keyboard.
await h.key("Enter");
await h.waitFor("!!document.querySelector('[role=dialog]')", "dialog reopened");
await h.key("Enter");
await h.waitFor("!document.querySelector('[role=dialog]')", "dialog cancelled");
await new Promise((r) => setTimeout(r, 250));
const afterCancel = await activeInfo();
check("DIALOG cancel keeps the document",
  (await h.evaluate("document.querySelectorAll('.document-list li').length")) === countBefore);
check("DIALOG cancel restores focus to the Delete trigger",
  afterCancel.name === "Delete sample-job.txt", JSON.stringify(afterCancel));

// Confirm path by keyboard.
await h.key("Enter");
await h.waitFor("!!document.querySelector('[role=dialog]')", "dialog reopened for confirm");
await h.tabKey(false);
const onConfirm = await activeInfo();
check("DIALOG focus can reach the confirm control by keyboard",
  onConfirm.name?.includes("Delete document"), JSON.stringify(onConfirm));
await h.key("Enter");
await h.waitFor(`document.querySelectorAll('.document-list li').length === ${countBefore - 1}`, "document deleted by keyboard");
const afterConfirm = await activeInfo();
const remaining = await h.evaluate("Array.from(document.querySelectorAll('.document-list .filename')).map((el) => el.innerText)");
const confirmNotice = await h.evaluate("document.querySelector('.notice.success')?.innerText ?? ''");
check("DIALOG confirm deletes the intended document",
  !remaining.includes("sample-job.txt") && remaining.includes("sample-resume.txt") &&
  confirmNotice === "Deleted sample-job.txt.", JSON.stringify({ remaining, confirmNotice }));
check("DIALOG focus moves to the documents heading after deletion",
  afterConfirm.tag === "h2" && afterConfirm.name?.includes("Your documents"), JSON.stringify(afterConfirm));
await h.screenshot("17-keyboard-after-delete");

// ---- Accessibility tree snapshot ------------------------------------------
const tree = await cdp.send("Accessibility.getFullAXTree");
fs.writeFileSync(AX_FILE, JSON.stringify(tree.nodes, null, 2));
const interesting = tree.nodes
  .filter((node) => ["dialog", "heading", "status", "alert", "button", "combobox", "textbox", "list", "listitem", "main", "contentinfo"].includes(node.role?.value))
  .map((node) => ({ role: node.role?.value, name: node.name?.value ?? "" }));
console.log("AX_ROLES", JSON.stringify(interesting.slice(0, 40)));
check("AX headings are present and named",
  interesting.some((n) => n.role === "heading" && n.name.includes("Your documents")));
check("AX controls have accessible names",
  interesting.filter((n) => ["button", "combobox", "textbox"].includes(n.role)).every((n) => n.name.length > 0));
check("AX main landmark is exposed", interesting.some((n) => n.role === "main"));
console.log("AX footer role", JSON.stringify(
  tree.nodes.filter((n) => (n.name?.value ?? "").startsWith("Candidate-facing")).map((n) => n.role?.value),
));

// Dialog description/title captured while open.
await focusSelector('[aria-label="Delete sample-resume.txt"]');
await h.key("Enter");
await h.waitFor("!!document.querySelector('[role=dialog]')", "dialog for AX capture");
const dialogTree = await cdp.send("Accessibility.getFullAXTree");
const dialogNode = dialogTree.nodes.find((n) => n.role?.value === "dialog");
fs.writeFileSync(AX_FILE.replace(".json", "-dialog.json"), JSON.stringify(dialogTree.nodes, null, 2));
console.log("AX_DIALOG", JSON.stringify({
  role: dialogNode?.role?.value,
  name: dialogNode?.name?.value,
  description: dialogNode?.description?.value,
}));
check("AX dialog exposes a name that includes the filename",
  (dialogNode?.name?.value ?? "").includes("sample-resume.txt"), dialogNode?.name?.value);
check("AX dialog exposes the consequence description",
  (dialogNode?.description?.value ?? "").includes("clears any analysis or chat"), dialogNode?.description?.value);
await h.key("Escape");

console.log("A11Y_RESULT", process.exitCode === 1 ? "FAILURES PRESENT" : "ALL CHECKS PASSED");
cdp.close();
