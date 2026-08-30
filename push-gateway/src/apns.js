import { base64URL, sha256 } from "./crypto.js";

const encoder = new TextEncoder();
const providerTokenLifetimeSeconds = 50 * 60;
let memoryProviderToken = null;

export class APNSError extends Error {
  constructor(status, reason) {
    super(`APNs rejected the notification (${status}: ${reason || "unknown"})`);
    this.name = "APNSError";
    this.status = status;
    this.reason = reason;
  }
}

export async function sendCompletionPush(env, device, event, fetchImpl = fetch) {
  const production = device.apns_environment === "production";
  const host = production
    ? "https://api.push.apple.com"
    : "https://api.sandbox.push.apple.com";
  const now = Math.floor(Date.now() / 1000);
  const collapseID = (await sha256(`${device.token_hash}:${event.eventId}`)).slice(0, 64);
  const payload = completionPayload(device, event);

  const response = await fetchImpl(`${host}/3/device/${device.apns_token}`, {
    method: "POST",
    headers: {
      authorization: `bearer ${await providerToken(env, now)}`,
      "apns-topic": device.apns_topic,
      "apns-push-type": "alert",
      "apns-priority": "10",
      "apns-expiration": String(now + 3600),
      "apns-collapse-id": collapseID,
      "content-type": "application/json"
    },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    let reason = "";
    try {
      const body = await response.json();
      reason = typeof body.reason === "string" ? body.reason : "";
    } catch {
      reason = await response.text().catch(() => "");
    }
    throw new APNSError(response.status, reason);
  }

  return response.headers.get("apns-id") ?? "";
}

export function completionPayload(device, event) {
  const chinese = String(device.locale ?? "").toLowerCase().startsWith("zh");
  const title = truncateScalars(
    compactNotificationText(redact(String(event.title ?? ""))).replace(/\s+/g, " ")
      || (chinese ? "任务完成" : "Task complete"),
    72
  );
  const summary = compactNotificationText(redact(String(event.summary ?? "")));
  const fallback = chinese ? "打开 Rootshell 查看结果。" : "Open Rootshell to review the result.";

  const makePayload = (body) => {
    const payload = {
      aps: {
        alert: { title, body },
        category: "com.rootshell.codexCompletion",
        sound: "default",
        "thread-id": `codex-${truncateScalars(event.sessionId || "completion", 96)}`
      },
      rootshell_kind: "codex_completion",
      event_id: truncateScalars(event.eventId, 128)
    };
    if (event.terminalId) payload.terminal_id = event.terminalId;
    if (event.tmuxPaneId) payload.tmux_pane_id = event.tmuxPaneId;
    return payload;
  };

  const desiredBody = summary || fallback;
  let payload = makePayload(desiredBody);
  if (payloadBytes(payload) <= 4096) return payload;

  const scalars = Array.from(desiredBody);
  let low = 0;
  let high = scalars.length;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    const candidate = makePayload(`${scalars.slice(0, middle).join("")}…`);
    if (payloadBytes(candidate) <= 4096) low = middle;
    else high = middle - 1;
  }
  return makePayload(`${scalars.slice(0, low).join("")}…`);
}

export function payloadBytes(payload) {
  return encoder.encode(JSON.stringify(payload)).byteLength;
}

async function providerToken(env, now) {
  const cacheKey = `apns-jwt:${env.APNS_TEAM_ID}:${env.APNS_KEY_ID}`;
  const cached = await readCachedProviderToken(env, cacheKey);
  if (cached && now - cached.createdAt < providerTokenLifetimeSeconds) {
    return cached.token;
  }

  const header = base64URL(encoder.encode(JSON.stringify({
    alg: "ES256",
    kid: env.APNS_KEY_ID
  })));
  const claims = base64URL(encoder.encode(JSON.stringify({
    iss: env.APNS_TEAM_ID,
    iat: now
  })));
  const key = await importPrivateKey(env.APNS_PRIVATE_KEY);
  const signature = new Uint8Array(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    key,
    encoder.encode(`${header}.${claims}`)
  ));
  const value = { token: `${header}.${claims}.${base64URL(signature)}`, createdAt: now };
  memoryProviderToken = { key: cacheKey, ...value };
  if (env.APNS_TOKEN_CACHE) {
    await env.APNS_TOKEN_CACHE.put(cacheKey, JSON.stringify(value), {
      expirationTtl: 55 * 60
    });
  }
  return value.token;
}

async function readCachedProviderToken(env, cacheKey) {
  if (memoryProviderToken?.key === cacheKey) return memoryProviderToken;
  if (!env.APNS_TOKEN_CACHE) return null;
  try {
    const value = await env.APNS_TOKEN_CACHE.get(cacheKey, "json");
    if (value && typeof value.token === "string" && Number.isInteger(value.createdAt)) {
      memoryProviderToken = { key: cacheKey, ...value };
      return value;
    }
  } catch {
    // A cache outage should not suppress a completion notification.
  }
  return null;
}

async function importPrivateKey(pem) {
  if (typeof pem !== "string" || !pem.includes("BEGIN PRIVATE KEY")) {
    throw new Error("APNS_PRIVATE_KEY is missing or invalid");
  }
  const body = pem
    .replace(/-----BEGIN PRIVATE KEY-----/g, "")
    .replace(/-----END PRIVATE KEY-----/g, "")
    .replace(/\\n/g, "")
    .replace(/\s+/g, "");
  const binary = atob(body);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return crypto.subtle.importKey(
    "pkcs8",
    bytes,
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["sign"]
  );
}

function truncateScalars(value, limit) {
  return Array.from(String(value ?? "")).slice(0, limit).join("");
}

function compactNotificationText(value) {
  return value
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .join("\n");
}

function redact(value) {
  return value
    .replace(/([A-Za-z0-9_]*api[_-]?key[A-Za-z0-9_]*=)[^\s&]+/gi, "$1[redacted]")
    .replace(/([A-Za-z0-9_]*token[A-Za-z0-9_]*=)[^\s&]+/gi, "$1[redacted]")
    .replace(/([A-Za-z0-9_]*password[A-Za-z0-9_]*=)[^\s&]+/gi, "$1[redacted]")
    .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [redacted]");
}
