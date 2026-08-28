import { APNSError, sendCompletionPush } from "./apns.js";
import { bearerToken, sha256, validSendToken } from "./crypto.js";

const maxRequestBytes = 16 * 1024;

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

async function sendCodexCompletion(request, env) {
  const token = bearerToken(request);
  if (!validSendToken(token)) return json({ error: "unauthorized" }, 401);
  const body = await requestJSON(request);
  if (!body) return json({ error: "invalid_json" }, 400);

  const eventId = string(body.eventId).slice(0, 128);
  if (!eventId) return json({ error: "event_id_required" }, 400);
  const tokenHash = await sha256(token);
  const device = await env.DB.prepare(`
    SELECT token_hash, apns_token, apns_topic, apns_environment, locale
    FROM push_devices
    WHERE token_hash = ? AND enabled = 1
  `).bind(tokenHash).first();
  if (!device) return json({ error: "unauthorized" }, 401);

  const now = Math.floor(Date.now() / 1000);
  const inserted = await env.DB.prepare(`
    INSERT OR IGNORE INTO push_deliveries (token_hash, event_id, created_at)
    VALUES (?, ?, ?)
  `).bind(tokenHash, eventId, now).run();
  if (!inserted.meta?.changes) return json({ accepted: true, duplicate: true }, 202);

  const event = {
    eventId,
    sessionId: string(body.sessionId).slice(0, 128),
    projectName: string(body.projectName).slice(0, 120) || "Codex",
    summary: string(body.summary).slice(0, 4000)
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

function json(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store"
    }
  });
}
