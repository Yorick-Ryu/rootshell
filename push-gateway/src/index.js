import { APNSError, sendCompletionPush } from "./apns.js";
import {
  bearerToken,
  base64URL,
  makeSendToken,
  randomBase64URL,
  sha256,
  validSendToken
} from "./crypto.js";

const maxRequestBytes = 16 * 1024;
const installationLifetimeSeconds = 10 * 60;
const installerURL = "https://raw.githubusercontent.com/Yorick-Ryu/rootshell/feature/async-codex-completion-push/plugins/rootshell-codex-notify/scripts/rootshell_codex_notify.py";
const encoder = new TextEncoder();

export default {
  async fetch(request, env) {
    try {
      const url = new URL(request.url);
      if (request.method === "GET" && url.pathname === "/health") {
        return json({ ok: true });
      }
      if (request.method === "PUT" && url.pathname === "/v1/devices/current") {
        return registerDevice(request, env);
      }
      if (request.method === "DELETE" && url.pathname === "/v1/devices/current") {
        return removeDevice(request, env);
      }
      if (request.method === "POST" && url.pathname === "/v1/installations") {
        return createInstallation(request, env, url.origin);
      }
      if (request.method === "GET") {
        const match = url.pathname.match(/^\/i\/([A-Za-z0-9_-]{22})$/);
        if (match) return redeemInstallation(env, url.origin, match[1]);
      }
      if (request.method === "POST" && url.pathname === "/v1/notifications/codex-complete") {
        return sendCodexCompletion(request, env);
      }
      return json({ error: "not_found" }, 404);
    } catch (error) {
      console.error("[push-gateway] request failed", error?.name ?? "Error");
      return json({ error: "internal_error" }, 500);
    }
  }
};

async function registerDevice(request, env) {
  const token = bearerToken(request);
  if (!validSendToken(token)) return json({ error: "unauthorized" }, 401);
  const body = await requestJSON(request);
  if (!body) return json({ error: "invalid_json" }, 400);

  const apnsToken = string(body.apnsToken);
  const topic = string(body.topic);
  const environment = body.environment === "sandbox" ? "sandbox" : "production";
  const locale = string(body.locale).slice(0, 16) || "en";
  if (!/^[a-fA-F0-9]{32,512}$/.test(apnsToken) || apnsToken.length % 2 !== 0) {
    return json({ error: "invalid_apns_token" }, 400);
  }
  if (!allowedTopics(env).has(topic)) return json({ error: "invalid_apns_topic" }, 400);

  const tokenHash = await sha256(token);
  const now = Math.floor(Date.now() / 1000);
  await env.DB.prepare(`
    INSERT INTO push_devices
      (token_hash, apns_token, apns_topic, apns_environment, locale, enabled, created_at, updated_at)
    VALUES (?, ?, ?, ?, ?, 1, ?, ?)
    ON CONFLICT(token_hash) DO UPDATE SET
      apns_token = excluded.apns_token,
      apns_topic = excluded.apns_topic,
      apns_environment = excluded.apns_environment,
      locale = excluded.locale,
      enabled = 1,
      updated_at = excluded.updated_at
  `).bind(tokenHash, apnsToken, topic, environment, locale, now, now).run();
  return json({ ok: true });
}

async function removeDevice(request, env) {
  const token = bearerToken(request);
  if (!validSendToken(token)) return json({ error: "unauthorized" }, 401);
  await env.DB.prepare("DELETE FROM push_devices WHERE token_hash = ?")
    .bind(await sha256(token))
    .run();
  return json({ ok: true });
}

async function createInstallation(request, env, origin) {
  const token = bearerToken(request);
  if (!validSendToken(token)) return json({ error: "unauthorized" }, 401);

  const deviceTokenHash = await sha256(token);
  const code = randomBase64URL(16);
  const codeHash = await sha256(code);
  const now = Math.floor(Date.now() / 1000);
  const expiresAt = now + installationLifetimeSeconds;
  const results = await env.DB.batch([
    env.DB.prepare("DELETE FROM push_install_sessions WHERE expires_at < ?")
      .bind(now),
    env.DB.prepare("DELETE FROM push_install_sessions WHERE device_token_hash = ?")
      .bind(deviceTokenHash),
    env.DB.prepare(`
      INSERT INTO push_install_sessions (code_hash, device_token_hash, expires_at, created_at)
      SELECT ?, token_hash, ?, ?
      FROM push_devices
      WHERE token_hash = ? AND enabled = 1
    `).bind(codeHash, expiresAt, now, deviceTokenHash)
  ]);
  if (results[2]?.meta?.changes !== 1) return json({ error: "unauthorized" }, 401);

  return json({
    code,
    expiresAt
  }, 201);
}

async function redeemInstallation(env, origin, code) {
  const codeHash = await sha256(code);
  const senderToken = makeSendToken();
  const senderHash = await sha256(senderToken);
  const now = Math.floor(Date.now() / 1000);
  const results = await env.DB.batch([
    env.DB.prepare(`
      INSERT INTO push_senders (sender_hash, device_token_hash, created_at)
      SELECT ?, session.device_token_hash, ?
      FROM push_install_sessions AS session
      JOIN push_devices AS device ON device.token_hash = session.device_token_hash
      WHERE session.code_hash = ? AND session.expires_at >= ? AND device.enabled = 1
    `).bind(senderHash, now, codeHash, now),
    env.DB.prepare("DELETE FROM push_install_sessions WHERE code_hash = ?")
      .bind(codeHash),
    env.DB.prepare("DELETE FROM push_install_sessions WHERE expires_at < ?")
      .bind(now)
  ]);
  if (results[0]?.meta?.changes !== 1) {
    return installationShellError("This Rootshell installation command has expired or was already used.");
  }

  const configuration = base64URL(encoder.encode(JSON.stringify({
    gatewayUrl: origin,
    token: senderToken
  })));
  return installationShell(configuration);
}

function installationShell(configuration) {
  const shell = `#!/bin/sh
set -eu
rootshell_codex_home="\${CODEX_HOME:-\$HOME/.codex}"
rootshell_notify_dir="\$rootshell_codex_home/rootshell-notify"
install -d -m 700 "\$rootshell_notify_dir"
curl -fsSL --proto '=https' '${installerURL}' -o "\$rootshell_notify_dir/rootshell_codex_notify.py"
chmod 700 "\$rootshell_notify_dir/rootshell_codex_notify.py"
python3 "\$rootshell_notify_dir/rootshell_codex_notify.py" --install-config-base64 '${configuration}' --send-test
`;
  return shellResponse(shell);
}

function installationShellError(message) {
  return shellResponse(`#!/bin/sh\nprintf '%s\\n' '${message}' >&2\nexit 1\n`);
}

function shellResponse(shell) {
  return new Response(shell, {
    headers: {
      "content-type": "text/x-shellscript; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff"
    }
  });
}

async function sendCodexCompletion(request, env) {
  const token = bearerToken(request);
  if (!validSendToken(token)) return json({ error: "unauthorized" }, 401);
  const body = await requestJSON(request);
  if (!body) return json({ error: "invalid_json" }, 400);

  const eventId = string(body.eventId).slice(0, 128);
  if (!eventId) return json({ error: "event_id_required" }, 400);
  const presentedTokenHash = await sha256(token);
  const device = await env.DB.prepare(`
    SELECT device.token_hash, device.apns_token, device.apns_topic,
           device.apns_environment, device.locale
    FROM push_devices AS device
    WHERE device.enabled = 1 AND device.token_hash = COALESCE(
      (SELECT sender.device_token_hash
       FROM push_senders AS sender
       WHERE sender.sender_hash = ?),
      ?
    )
  `).bind(presentedTokenHash, presentedTokenHash).first();
  if (!device) return json({ error: "unauthorized" }, 401);
  const tokenHash = device.token_hash;

  const now = Math.floor(Date.now() / 1000);
  const inserted = await env.DB.prepare(`
    INSERT OR IGNORE INTO push_deliveries (token_hash, event_id, created_at)
    VALUES (?, ?, ?)
  `).bind(tokenHash, eventId, now).run();
  if (!inserted.meta?.changes) return json({ accepted: true, duplicate: true }, 202);

  const paneId = tmuxPaneId(body.tmuxPaneId);
  const event = {
    eventId,
    sessionId: string(body.sessionId).slice(0, 128),
    title: string(body.title).slice(0, 160),
    summary: string(body.summary).slice(0, 500),
    terminalId: uuid(body.terminalId),
    tmuxPaneId: paneId,
  };

  try {
    const apnsId = await sendCompletionPush(env, device, event);
    try {
      await env.DB.prepare("DELETE FROM push_deliveries WHERE created_at < ?")
        .bind(now - 2 * 24 * 60 * 60)
        .run();
    } catch (error) {
      // Delivery already succeeded. A housekeeping failure must not delete the
      // idempotency row and cause a duplicate notification on hook retry.
      console.error("[push-gateway] delivery cleanup failed", error?.name ?? "Error");
    }
    return json({ accepted: true, apnsId }, 202);
  } catch (error) {
    if (error instanceof APNSError && error.status === 410) {
      await env.DB.prepare("DELETE FROM push_devices WHERE token_hash = ?")
        .bind(tokenHash)
        .run();
    }
    if (!(error instanceof APNSError) || error.status === 429 || error.status >= 500) {
      await env.DB.prepare("DELETE FROM push_deliveries WHERE token_hash = ? AND event_id = ?")
        .bind(tokenHash, eventId)
        .run();
    }
    console.error("[push-gateway] APNs delivery failed", error?.status ?? "network", error?.reason ?? "");
    return json({ error: "delivery_failed" }, 502);
  }
}

async function requestJSON(request) {
  const declaredLength = Number(request.headers.get("content-length") ?? "0");
  if (declaredLength > maxRequestBytes) return null;
  const raw = await request.text();
  if (new TextEncoder().encode(raw).byteLength > maxRequestBytes) return null;
  try {
    const value = JSON.parse(raw);
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

function allowedTopics(env) {
  return new Set(String(env.APNS_ALLOWED_TOPICS ?? "")
    .split(",")
    .map((topic) => topic.trim())
    .filter(Boolean));
}

function string(value) {
  return typeof value === "string" ? value.trim() : "";
}

function uuid(value) {
  const candidate = string(value).toLowerCase();
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(candidate)
    ? candidate
    : "";
}

function tmuxPaneId(value) {
  const candidate = string(value);
  return /^%[0-9]+$/.test(candidate) && candidate.length <= 32 ? candidate : "";
}

function json(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store"
    }
  });
}
