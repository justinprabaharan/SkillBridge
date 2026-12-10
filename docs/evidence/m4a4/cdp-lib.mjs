// Minimal Chrome DevTools Protocol driver for M4a.4 evidence capture.
// Uses only Node built-ins (global WebSocket/fetch) and an already-installed Chrome.
// No project dependency is added.

import fs from "node:fs";
import path from "node:path";

export async function targetWs(port = 9222) {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((t) => t.type === "page");
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch {
      /* chrome not listening yet */
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`No CDP page target on port ${port}`);
}

export async function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error("CDP websocket failed"));
  });
  let nextId = 0;
  const pending = new Map();
  ws.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) reject(new Error(`${message.error.message}`));
      else resolve(message.result);
    }
  };
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = (nextId += 1);
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
  return { ws, send, close: () => ws.close() };
}

export function makeHelpers(cdp, shotDir) {
  const evaluate = async (expression) => {
    const result = await cdp.send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) {
      throw new Error(`evaluate failed: ${JSON.stringify(result.exceptionDetails)}`);
    }
    return result.result.value;
  };

  const waitFor = async (expression, label, timeoutMs = 15000) => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (await evaluate(expression)) return true;
      await new Promise((r) => setTimeout(r, 150));
    }
    throw new Error(`Timed out waiting for: ${label}`);
  };

  const screenshot = async (name) => {
    fs.mkdirSync(shotDir, { recursive: true });
    const metrics = await cdp.send("Page.getLayoutMetrics");
    const size = metrics.cssContentSize ?? metrics.contentSize;
    const { data } = await cdp.send("Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: true,
      clip: { x: 0, y: 0, width: Math.ceil(size.width), height: Math.ceil(Math.min(size.height, 4000)), scale: 1 },
    });
    const file = path.join(shotDir, `${name}.png`);
    fs.writeFileSync(file, Buffer.from(data, "base64"));
    return file;
  };

  const clickSelector = async (selector) => {
    const visible = await evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return false;
      el.scrollIntoView({ block: "center" });
      return true;
    })()`);
    if (!visible) throw new Error(`No element for ${selector}`);
    await new Promise((r) => setTimeout(r, 150));
    const point = await evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      const r = el.getBoundingClientRect();
      return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
    })()`);
    const base = { x: point.x, y: point.y, button: "left", clickCount: 1 };
    await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: base.x, y: base.y });
    await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", ...base });
    await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", ...base });
  };

  const key = async (keyName) => {
    const map = {
      Enter: { code: "Enter", vk: 13, text: "\r" },
      " ": { code: "Space", vk: 32, text: " " },
      Tab: { code: "Tab", vk: 9 },
      Escape: { code: "Escape", vk: 27 },
      ArrowDown: { code: "ArrowDown", vk: 40 },
    };
    const spec = map[keyName];
    if (!spec) throw new Error(`Unsupported key ${keyName}`);
    const common = { key: keyName, code: spec.code, windowsVirtualKeyCode: spec.vk, nativeVirtualKeyCode: spec.vk };
    await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", ...common, ...(spec.text ? { text: spec.text } : {}) });
    await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", ...common });
  };

  const tabKey = async (shift = false) => {
    const common = {
      key: "Tab",
      code: "Tab",
      windowsVirtualKeyCode: 9,
      nativeVirtualKeyCode: 9,
      modifiers: shift ? 8 : 0,
    };
    await cdp.send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...common });
    await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", ...common });
  };

  const typeText = async (text) => {
    await cdp.send("Input.insertText", { text });
  };

  const setFile = async (selector, filePath) => {
    const doc = await cdp.send("DOM.getDocument", { depth: 1 });
    const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: doc.root.nodeId, selector });
    if (!nodeId) throw new Error(`No file input for ${selector}`);
    await cdp.send("DOM.setFileInputFiles", { files: [filePath], nodeId });
  };

  const selectValue = async (selector, value) =>
    evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return false;
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      setter.call(el, ${JSON.stringify(value)});
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);

  const text = async () => evaluate("document.body.innerText");

  return { evaluate, waitFor, screenshot, clickSelector, key, tabKey, typeText, setFile, selectValue, text };
}
