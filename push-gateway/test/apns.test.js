import assert from "node:assert/strict";
import test from "node:test";
import { completionPayload, payloadBytes, sendCompletionPush } from "../src/apns.js";
import { validSendToken } from "../src/crypto.js";

test("send tokens are strictly device scoped values", () => {
  assert.equal(validSendToken(`rsp_${"A".repeat(43)}`), true);
  assert.equal(validSendToken(`rsp_${"A".repeat(42)}`), false);
  assert.equal(validSendToken("not-a-token"), false);
});

test("completion payload matches the previous title and body style", () => {
  const payload = completionPayload(
    { locale: "en" },
    {
      eventId: "turn-1",
      sessionId: "session-1",
      title: "Notification styling",
      summary: "Finished the implementation. api_key=secret",
      tmuxPaneId: "%0",
      terminalId: "12345678-1234-4abc-8def-1234567890ab"
    }
  );
  assert.equal(payload.aps.alert.title, "Notification styling");
  assert.equal("subtitle" in payload.aps.alert, false);
  assert.equal(payload.aps.alert.body, "Finished the implementation. api_key=[redacted]");
  assert.equal(payload.rootshell_kind, "codex_completion");
  assert.equal(payload.tmux_pane_id, "%0");
  assert.equal(
    payload.terminal_id,
    "12345678-1234-4abc-8def-1234567890ab"
  );
});

test("plain terminal payload carries its terminal identity", () => {
  const payload = completionPayload(
    { locale: "en" },
    {
      eventId: "turn-plain",
      sessionId: "session-plain",
      title: "Task complete",
      summary: "Done",
      terminalId: "12345678-1234-4abc-8def-1234567890ab"
    }
  );
  assert.equal(payload.terminal_id, "12345678-1234-4abc-8def-1234567890ab");
  assert.equal("tmux_pane_id" in payload, false);
});

test("completion text is truncated to the APNs 4096-byte limit", () => {
  const payload = completionPayload(
    { locale: "zh-Hans" },
    {
      eventId: "turn-2",
      sessionId: "session-2",
      title: "项目".repeat(1000),
      summary: "不应出现在通知中".repeat(1000)
    }
  );
  assert.ok(payloadBytes(payload) <= 4096);
  assert.match(payload.aps.alert.body, /…$/);
});

test("APNs request uses a cached ES256 provider token and production endpoint", async () => {
  const keyPair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"]
  );
  const pkcs8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", keyPair.privateKey));
  const privateKey = `-----BEGIN PRIVATE KEY-----\n${Buffer.from(pkcs8).toString("base64")}\n-----END PRIVATE KEY-----`;
  let cacheWrites = 0;
  const env = {
    APNS_TEAM_ID: "TEAM123456",
    APNS_KEY_ID: "KEY1234567",
    APNS_PRIVATE_KEY: privateKey,
    APNS_TOKEN_CACHE: {
      async get() { return null; },
      async put() { cacheWrites += 1; }
    }
  };
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    return new Response(null, { status: 200, headers: { "apns-id": "apns-1" } });
  };
  const device = {
    token_hash: "hash",
    apns_token: "a".repeat(64),
    apns_topic: "com.kk2.rootshell",
    apns_environment: "production",
    locale: "en"
  };
  const event = { eventId: "turn-1", sessionId: "session-1", title: "Task complete" };

  assert.equal(await sendCompletionPush(env, device, event, fetchImpl), "apns-1");
  assert.equal(await sendCompletionPush(env, device, event, fetchImpl), "apns-1");
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, `https://api.push.apple.com/3/device/${"a".repeat(64)}`);
  assert.equal(calls[0].options.headers["apns-topic"], "com.kk2.rootshell");
  const jwt = calls[0].options.headers.authorization.replace(/^bearer /, "");
  assert.equal(jwt.split(".").length, 3);
  assert.equal(jwt.split(".")[2].length, 86);
  assert.equal(cacheWrites, 1);
});
