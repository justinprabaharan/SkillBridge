import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const API_ENTRY = fileURLToPath(new URL("../src/api.ts", import.meta.url));

function memoryStorage() {
  const values = new Map();
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      values.set(key, String(value));
    },
    removeItem(key) {
      values.delete(key);
    },
    clear() {
      values.clear();
    },
  };
}

async function loadApi(envValues = { VITE_DEV_IDENTITY: "test-user" }) {
  const result = await build({
    entryPoints: [API_ENTRY],
    bundle: true,
    write: false,
    format: "esm",
    platform: "neutral",
    target: "es2022",
    define: {
      "import.meta.env": JSON.stringify(envValues),
    },
  });
  const code = result.outputFiles[0].text;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
}

function mockFetch(handler) {
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const url = typeof input === "string" ? input : input.url;
    calls.push({ url, init });
    return handler(url, init);
  };
  return calls;
}

globalThis.sessionStorage = memoryStorage();

const MOCK_ANALYSIS = {
  resume_id: "resume-1",
  job_id: "job-1",
  generation_id: "gen-1",
  alignment_score: null,
  mode: "mock",
  requirements: [
    {
      skill: "Python",
      normalized_skill: "python",
      importance: "required",
      description: "Python experience",
      classification: "full",
      evidence: "Python",
      explanation: "The resume mentions Python.",
      weight: 2,
      evidence_source: null,
    },
  ],
  resume_recommendations: [],
  skills_to_develop: [],
};

test("upload validation rejects bad extensions and empty files before calling fetch", async () => {
  const api = await loadApi();
  const calls = mockFetch(() => new Response("{}", { status: 200 }));

  await assert.rejects(
    () => api.uploadDocument("resume", new File(["text"], "resume.exe", { type: "application/octet-stream" })),
    /Unsupported file/,
  );
  await assert.rejects(
    () => api.uploadDocument("resume", new File([], "resume.txt", { type: "text/plain" })),
    /This file is empty/,
  );
  assert.equal(calls.length, 0);
});

test("upload errors map to actionable messages", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify({ detail: "bad" }), { status: 415 }));

  await assert.rejects(
    () => api.uploadDocument("resume", new File(["hello"], "resume.txt", { type: "text/plain" })),
    /Unsupported file/,
  );
});

test("network failures report that the backend cannot be reached", async () => {
  const api = await loadApi();
  globalThis.fetch = async () => {
    throw new TypeError("fetch failed");
  };

  await assert.rejects(() => api.listDocuments(), /Cannot reach the backend/);
});

test("provider failures are not reported as success or mock output", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify({ detail: "provider failed" }), { status: 502 }));

  await assert.rejects(() => api.analyzeDocuments("resume-1", "job-1"), /provider could not complete/);
});

test("malformed document list responses are rejected", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify([{ id: "only-an-id" }]), { status: 200 }));

  await assert.rejects(() => api.listDocuments(), /unexpected document list/);
});

test("chat rejects an analysis that is bound to other documents", async () => {
  const api = await loadApi();
  const calls = mockFetch(() => new Response("{}", { status: 200 }));

  await assert.rejects(
    () => api.askQuestion("resume-2", "job-1", "Question?", MOCK_ANALYSIS),
    /Analyze the selected job/,
  );
  assert.equal(calls.length, 0);
});

test("analysis response validation accepts a well-formed mock result", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify(MOCK_ANALYSIS), { status: 200 }));

  const result = await api.analyzeDocuments("resume-1", "job-1");
  assert.equal(result.alignment_score, null);
  assert.equal(result.mode, "mock");
});

test("a 401 clears the session and asks the user to sign in again", async () => {
  const api = await loadApi();
  const storage = memoryStorage();
  storage.setItem("skillbridge.access_token", "stale");
  globalThis.sessionStorage = storage;
  mockFetch(() => new Response(JSON.stringify({ detail: "auth" }), { status: 401 }));

  await assert.rejects(() => api.listDocuments(), /session is missing or expired/i);
  assert.equal(storage.getItem("skillbridge.access_token"), null);
});

const INDEXING_STATUS = {
  status: "indexed",
  expected_chunks: 3,
  indexed_chunks: 3,
  retryable: false,
};

test("retryIndexing posts to the retry endpoint and validates the response", async () => {
  const api = await loadApi();
  const calls = mockFetch(() => new Response(JSON.stringify(INDEXING_STATUS), { status: 200 }));

  const result = await api.retryIndexing("resume-1");
  assert.equal(result.status, "indexed");
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/api\/documents\/resume-1\/indexing\/retry$/);
  assert.equal(calls[0].init.method, "POST");
});

test("retryIndexing rejects malformed indexing responses", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify({ status: "indexed" }), { status: 200 }));

  await assert.rejects(() => api.retryIndexing("resume-1"), /unexpected indexing status/);
});

test("indexing conflicts explain in-progress or not-enabled states", async () => {
  const api = await loadApi();
  mockFetch(() => new Response(JSON.stringify({ detail: "conflict" }), { status: 409 }));

  await assert.rejects(() => api.retryIndexing("resume-1"), /already in progress or vector indexing is not enabled/);
});
