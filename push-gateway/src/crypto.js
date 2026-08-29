const encoder = new TextEncoder();

export function base64URL(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

export function randomBase64URL(byteCount) {
  const bytes = new Uint8Array(byteCount);
  crypto.getRandomValues(bytes);
  return base64URL(bytes);
}

export function makeSendToken() {
  return `rsp_${randomBase64URL(32)}`;
}

export async function sha256(value) {
  return base64URL(new Uint8Array(
    await crypto.subtle.digest("SHA-256", encoder.encode(value))
  ));
}

export function validSendToken(value) {
  return typeof value === "string" && /^rsp_[A-Za-z0-9_-]{43}$/.test(value);
}

export function bearerToken(request) {
  const header = request.headers.get("authorization") ?? "";
  return header.startsWith("Bearer ") ? header.slice(7).trim() : "";
}
