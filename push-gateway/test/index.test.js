import assert from "node:assert/strict";
import test from "node:test";
import worker from "../src/index.js";
import { sha256, validSendToken } from "../src/crypto.js";

class FakeStatement {
  constructor(database, sql, values = []) {
    this.database = database;
    this.sql = sql.replace(/\s+/g, " ").trim();
    this.values = values;
  }

  bind(...values) {
    return new FakeStatement(this.database, this.sql, values);
  }

  run() {
    return this.database.execute(this.sql, this.values);
  }

  first() {
    return this.database.first(this.sql, this.values);
  }
}

class FakeDB {
  constructor(deviceTokenHash) {
    this.devices = new Map([[deviceTokenHash, { token_hash: deviceTokenHash, enabled: 1 }]]);
    this.sessions = new Map();
    this.senders = new Map();
  }

  prepare(sql) {
    return new FakeStatement(this, sql);
  }

  async batch(statements) {
    const results = [];
    for (const statement of statements) results.push(await statement.run());
    return results;
  }

  async execute(sql, values) {
    if (sql.startsWith("DELETE FROM push_install_sessions WHERE expires_at")) {
      let changes = 0;
      for (const [codeHash, session] of this.sessions) {
        if (session.expires_at < values[0]) {
          this.sessions.delete(codeHash);
          changes += 1;
        }
      }
      return result(changes);
    }
    if (sql.startsWith("DELETE FROM push_install_sessions WHERE device_token_hash")) {
      let changes = 0;
      for (const [codeHash, session] of this.sessions) {
        if (session.device_token_hash === values[0]) {
          this.sessions.delete(codeHash);
          changes += 1;
        }
      }
      return result(changes);
    }
    if (sql.startsWith("INSERT INTO push_install_sessions")) {
      const [codeHash, expiresAt, createdAt, deviceTokenHash] = values;
      const device = this.devices.get(deviceTokenHash);
      if (!device?.enabled) return result(0);
      this.sessions.set(codeHash, {
        device_token_hash: deviceTokenHash,
        expires_at: expiresAt,
        created_at: createdAt
      });
      return result(1);
    }
    if (sql.startsWith("INSERT INTO push_senders")) {
      const [senderHash, createdAt, codeHash, now] = values;
      const session = this.sessions.get(codeHash);
      const device = session && this.devices.get(session.device_token_hash);
      if (!session || session.expires_at < now || !device?.enabled) return result(0);
      this.senders.set(senderHash, {
        device_token_hash: session.device_token_hash,
        created_at: createdAt
      });
      return result(1);
    }
    if (sql.startsWith("DELETE FROM push_install_sessions WHERE code_hash")) {
      const changes = this.sessions.delete(values[0]) ? 1 : 0;
      return result(changes);
    }
    throw new Error(`Unhandled fake D1 statement: ${sql}`);
  }

  async first(sql, values) {
    throw new Error(`Unhandled fake D1 query: ${sql} (${values.length} values)`);
  }
}

function result(changes) {
  return { success: true, meta: { changes } };
}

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

test("installation command is short, device-scoped, and redeemable only once", async () => {
  const deviceToken = `rsp_${"A".repeat(43)}`;
  const deviceTokenHash = await sha256(deviceToken);
  const database = new FakeDB(deviceTokenHash);
  const response = await worker.fetch(new Request(
    "https://rootshell.tofly.app/v1/installations",
    { method: "POST", headers: { authorization: `Bearer ${deviceToken}` } }
  ), { DB: database });

  assert.equal(response.status, 201);
  const installation = await response.json();
  assert.match(installation.code, /^[A-Za-z0-9_-]{22}$/);
  assert.equal(JSON.stringify(installation).includes(deviceToken), false);
  assert.equal(database.sessions.size, 1);
  const code = installation.code;
  assert.equal(database.sessions.has(code), false);

  const scriptResponse = await worker.fetch(
    new Request(`https://rootshell.tofly.app/i/${code}`),
    { DB: database }
  );
  assert.equal(scriptResponse.status, 200);
  assert.equal(scriptResponse.headers.get("cache-control"), "no-store");
  const script = await scriptResponse.text();
  assert.match(
    script,
    /raw\.githubusercontent\.com\/Yorick-Ryu\/rootshell\/main\/plugins\/rootshell-codex-notify\/scripts\/rootshell_codex_notify\.py/
  );
  const encoded = script.match(/--install-config-base64 '([^']+)'/)[1];
  const config = JSON.parse(Buffer.from(encoded, "base64url").toString());
  assert.equal(config.gatewayUrl, "https://rootshell.tofly.app");
  assert.equal(validSendToken(config.token), true);
  assert.notEqual(config.token, deviceToken);
  assert.equal(database.senders.has(await sha256(config.token)), true);
  assert.equal(database.sessions.size, 0);

  const reusedResponse = await worker.fetch(
    new Request(`https://rootshell.tofly.app/i/${code}`),
    { DB: database }
  );
  const reusedScript = await reusedResponse.text();
  assert.match(reusedScript, /expired or was already used/);
  assert.equal(reusedScript.includes("--install-config-base64"), false);
});

test("installation endpoint rejects unregistered device tokens", async () => {
  const token = `rsp_${"B".repeat(43)}`;
  const database = new FakeDB(await sha256(`rsp_${"A".repeat(43)}`));
  const response = await worker.fetch(new Request(
    "https://rootshell.tofly.app/v1/installations",
    { method: "POST", headers: { authorization: `Bearer ${token}` } }
  ), { DB: database });
  assert.equal(response.status, 401);
  assert.equal(database.sessions.size, 0);
});
