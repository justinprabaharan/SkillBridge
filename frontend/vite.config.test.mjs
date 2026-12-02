import assert from "node:assert/strict";
import { test } from "node:test";
import { resolveConfig } from "vite";

test("the development and preview configurations bind to loopback", async () => {
  const config = await resolveConfig({ logLevel: "silent" }, "serve");
  assert.equal(config.server.host, "127.0.0.1");
  assert.equal(config.preview.host, "127.0.0.1");
});

for (const options of [
  { server: { host: "0.0.0.0" } },
  { server: { host: true } },
  { preview: { host: "0.0.0.0" } },
  { preview: { host: true } },
]) {
  test(`rejects unsafe host override ${JSON.stringify(options)}`, async () => {
    await assert.rejects(
      resolveConfig({ logLevel: "silent", ...options }, "serve"),
      /assignment demo requires frontend dev and preview servers to bind to 127\.0\.0\.1/,
    );
  });
}
