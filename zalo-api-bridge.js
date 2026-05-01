#!/usr/bin/env node
/**
 * Zalo API Bridge — generic proxy to zca-js.
 *
 * All 146+ zca-js methods are available via this bridge.
 * Python calls: node zalo-api-bridge.js <method> [json_args]
 *
 * Modes:
 *   1. Single call:  node zalo-api-bridge.js fetchAccountInfo
 *   2. With args:    node zalo-api-bridge.js getUserInfo '{"userId":"123"}'
 *   3. Batch (stdin): echo '[{"m":"getAllFriends"},{"m":"getAllGroups"}]' | node zalo-api-bridge.js --batch
 *   4. Server mode:  node zalo-api-bridge.js --serve  (reads JSON-RPC from stdin, writes to stdout)
 */

const { Zalo } = require("zca-js");
const fs = require("fs");
const path = require("path");

// Suppress zca-js INFO logs to keep stdout clean
const origConsoleInfo = console.info;
console.info = (...args) => {
  const msg = args.join(" ");
  if (msg.startsWith("INFO") || msg.startsWith("BRIDGE")) {
    process.stderr.write(msg + "\n");
    return;
  }
  origConsoleInfo(...args);
};

const SESSION_FILE = process.env.ZALO_SESSION ||
  path.join(process.env.HERMES_HOME || path.join(require("os").homedir(), ".hermes"), "zalo_session.json");

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0";
const TIMEOUT_MS = 30000;

let _api = null;

async function getApi() {
  if (_api) return _api;
  const session = JSON.parse(fs.readFileSync(SESSION_FILE, "utf-8"));
  const zalo = new Zalo({ logging: false, checkUpdate: false });
  _api = await zalo.login({
    cookie: session.cookies,
    imei: session.imei,
    userAgent: UA,
    language: "vi",
  });
  return _api;
}

async function callMethod(method, args) {
  const api = await getApi();
  const fn = api[method];
  if (!fn || typeof fn !== "function") {
    return { __bridge_error: `Unknown method: ${method}`, __available: false };
  }
  // Call with args: if args is array → spread, if object → single arg
  if (Array.isArray(args)) {
    return await fn(...args);
  } else if (args !== undefined && args !== null) {
    return await fn(args);
  } else {
    return await fn();
  }
}

// ── Mode 1 & 2: CLI single call ──
async function cliMode() {
  const method = process.argv[2];
  if (!method || method.startsWith("--")) {
    console.error("Usage: zalo-api-bridge.js <method> [json_args]");
    console.error("       echo 'batch_json' | zalo-api-bridge.js --batch");
    console.error("       zalo-api-bridge.js --serve");
    process.exit(1);
  }

  let args = undefined;
  if (process.argv[3]) {
    try {
      args = JSON.parse(process.argv[3]);
    } catch {
      args = process.argv[3];
    }
  }

  try {
    const result = await callMethod(method, args);
    if (result && typeof result === "object" && result.__bridge_error) {
      console.error(result.__bridge_error);
      process.exit(1);
    }
    console.log(JSON.stringify(result));
  } catch (e) {
    console.error(`Error in ${method}: ${e.message}`);
    process.exit(1);
  }
}

// ── Mode 3: Batch ──
async function batchMode() {
  const input = fs.readFileSync("/dev/stdin", "utf-8");
  let calls;
  try {
    calls = JSON.parse(input);
  } catch {
    console.error("Invalid JSON input");
    process.exit(1);
  }

  const results = [];
  for (const call of calls) {
    const { m: method, a: args } = call;
    try {
      const result = await callMethod(method, args);
      results.push({ ok: true, data: result });
    } catch (e) {
      results.push({ ok: false, error: e.message });
    }
  }
  console.log(JSON.stringify(results));
}

// ── Mode 4: Server (persistent, JSON-RPC over stdin/stdout) ──
async function serveMode() {
  const readline = require("readline");
  const rl = readline.createInterface({ input: process.stdin });
  // Suppress INFO logs on stderr
  process.stderr.write = (() => {
    const orig = process.stderr.write.bind(process.stderr);
    return (chunk, ...rest) => {
      if (typeof chunk === "string" && chunk.startsWith("INFO")) return true;
      return orig(chunk, ...rest);
    };
  })();

  // Pre-warm API
  try {
    await getApi();
    // Signal ready
    process.stderr.write("BRIDGE_READY\n");
  } catch (e) {
    process.stderr.write(`BRIDGE_ERROR: ${e.message}\n`);
    process.exit(1);
  }

  rl.on("line", async (line) => {
    if (!line.trim()) return;
    try {
      const { id, method, args } = JSON.parse(line);
      const result = await callMethod(method, args);
      process.stdout.write(JSON.stringify({ id, ok: true, data: result }) + "\n");
    } catch (e) {
      const id = (() => { try { return JSON.parse(line).id; } catch { return null; } })();
      process.stdout.write(JSON.stringify({ id, ok: false, error: e.message }) + "\n");
    }
  });

  rl.on("close", () => process.exit(0));
}

// ── Main ──
const mode = process.argv[2];
if (mode === "--batch") {
  batchMode();
} else if (mode === "--serve") {
  serveMode();
} else {
  cliMode();
}
