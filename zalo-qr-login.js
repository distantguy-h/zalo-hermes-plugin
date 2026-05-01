#!/usr/bin/env node
/**
 * Zalo QR Login Bridge for Hermes Agent (v2).
 *
 * Saves full session including secretKey, imei, apiType, apiVersion
 * so Python adapter can use AES encode/decode without re-login.
 *
 * Usage:
 *   node zalo-qr-login.js              # Interactive QR login
 *   node zalo-qr-login.js --check      # Check if session is valid
 */

const { Zalo } = require("zca-js");
const fs = require("fs");
const path = require("path");
const os = require("os");

const SESSION_FILE = path.join(
  process.env.HERMES_HOME || path.join(os.homedir(), ".hermes"),
  "zalo_session.json"
);

function saveSession(data) {
  fs.writeFileSync(SESSION_FILE, JSON.stringify(data, null, 2));
  console.error(`[bridge] Session saved to ${SESSION_FILE}`);
}

function loadSession() {
  if (fs.existsSync(SESSION_FILE)) {
    try {
      return JSON.parse(fs.readFileSync(SESSION_FILE, "utf-8"));
    } catch (e) {
      return null;
    }
  }
  return null;
}

async function loginQR() {
  console.error("[bridge] Starting QR login...");
  const zalo = new Zalo();

  try {
    const api = await zalo.loginQR();

    const ownId = await api.getOwnId();
    console.error(`[bridge] Logged in! UID: ${ownId}`);

    // Extract context from listener (stores ctx with secretKey, imei, etc.)
    const ctx = api.listener ? api.listener.ctx : {};
    const secretKey = ctx.secretKey || "";
    const imei = ctx.imei || "";
    const apiType = ctx.API_TYPE || 30;
    const apiVersion = ctx.API_VERSION || 671;

    console.error(`[bridge] secretKey: ${secretKey ? secretKey.substring(0, 20) + "..." : "NONE"}`);
    console.error(`[bridge] imei: ${imei}`);

    const cookies = api.getCookie ? api.getCookie() : {};

    const session = {
      uid: String(ownId),
      cookies,
      savedAt: new Date().toISOString(),
      source: "zca-js-qr-login",
      secretKey,
      imei,
      apiType,
      apiVersion,
    };

    try {
      const accountInfo = await api.fetchAccountInfo();
      if (accountInfo) {
        session.phone = accountInfo.phoneNumber || "";
        session.name = accountInfo.name || "";
      }
    } catch (e) {
      // Non-critical
    }

    saveSession(session);

    console.log(JSON.stringify({
      success: true,
      uid: String(ownId),
      hasSecretKey: !!secretKey,
      imei,
    }));

  } catch (e) {
    console.error(`[bridge] QR login failed: ${e.message}`);
    console.log(JSON.stringify({ success: false, error: e.message }));
    process.exit(1);
  }
}

async function checkSession() {
  const session = loadSession();
  if (!session) {
    console.log(JSON.stringify({ valid: false, error: "No session file" }));
    return;
  }

  if (session.uid && session.cookies) {
    const age = Date.now() - new Date(session.savedAt).getTime();
    const hours = Math.floor(age / 3600000);
    console.log(JSON.stringify({
      valid: true,
      uid: session.uid,
      name: session.name || "",
      phone: session.phone || "",
      ageHours: hours,
      hasSecretKey: !!session.secretKey,
      hasImei: !!session.imei,
    }));
  } else {
    console.log(JSON.stringify({ valid: false, error: "Invalid session structure" }));
  }
}

// Main
const args = process.argv.slice(2);

if (args.includes("--check")) {
  checkSession();
} else {
  loginQR();
}
