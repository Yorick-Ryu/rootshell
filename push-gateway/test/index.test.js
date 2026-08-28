import assert from "node:assert/strict";
import test from "node:test";
import worker from "../src/index.js";

test("health endpoint is public and does not expose configuration", async () => {
  const response = await worker.fetch(new Request("https://push.example.com/health"), {});
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { ok: true });
  assert.equal(response.headers.get("cache-control"), "no-store");
});

test("notification endpoint rejects requests before touching storage", async () => {
  const response = await worker.fetch(new Request(
    "https://push.example.com/v1/notifications/codex-complete",
    { method: "POST", body: "{}" }
  ), {});
  assert.equal(response.status, 401);
  assert.deepEqual(await response.json(), { error: "unauthorized" });
});
