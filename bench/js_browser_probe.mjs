/**
 * DragonScale browser probe — human-play smoke + tick-rate probe for a
 * starship-build sandbox (Playwright, headless chromium).
 *
 * Usage:  node bench/js_browser_probe.mjs <sandbox>
 *
 * Serves the sandbox over HTTP on a free localhost port, loads index.html in
 * headless chromium, and drives the REAL page: real key presses, real canvas,
 * real Web Audio. Prints one JSON object on stdout:
 *
 *   {"ok": true, "checks": {...}, "detail": {...}, "flap_rate": {...}}
 *
 * Checks (all required for ok):
 *   load                 page loads and window.__starship is exposed
 *   console_clean        no console errors / page errors / HTTP >= 400
 *   canvas_present       a <canvas> exists
 *   canvas_nonblank      the canvas has real content (not one flat colour)
 *   idle_tick_advanced   state().tick advances with NO input (time is live)
 *   idle_frame_changed   the canvas changes with NO input
 *   thrust_key           W x4 -> thrust 1.0
 *   takeoff              4x W + ticks -> status FLYING, ship climbs
 *   tilt_sign            D x6 -> vx > 0 (ship flies right)
 *   restart              R -> tick 0, status READY
 *   audio_ready          audio.ready true, 4 buffers decoded after a key press
 *
 * flap_rate: tick rate in an idle window vs a key-burst window. A play loop
 * that calls controller.step() per key event IN ADDITION to the timer tick
 * accelerates the world under keypresses; the defect is the burst tick rate
 * EXCEEDING 1.3 x nominal TICK_RATE.
 */

import { spawn, execSync } from "node:child_process";
import net from "node:net";
import path from "node:path";
import { createRequire } from "node:module";

const sandbox = path.resolve(process.argv[2] || ".");

const out = {
  ok: false,
  checks: {},
  detail: {},
  flap_rate: { verdict: "unverifiable", detail: "probe did not run" },
  errors: [],
};

function loadPlaywright() {
  try {
    return require("playwright");
  } catch {
    /* fall through to the global install */
  }
  const root = execSync("npm root -g", { encoding: "utf8" }).trim();
  const req = createRequire(path.join(root, "noop.js"));
  return req("playwright");
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
  });
}

async function waitForServer(url, timeoutMs = 10000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const r = await fetch(url);
      if (r.ok) return true;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  return false;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let server = null;
let browser = null;
try {
  const { chromium } = loadPlaywright();
  const port = await freePort();
  server = spawn("python3", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], {
    cwd: sandbox,
    stdio: "ignore",
  });
  const base = `http://127.0.0.1:${port}`;
  const up = await waitForServer(`${base}/index.html`);
  if (!up) throw new Error("http.server did not come up");

  browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1100, height: 700 } });

  const consoleErrors = [];
  const badResponses = [];
  page.on("console", (m) => {
    if (m.type() === "error") consoleErrors.push(m.text());
  });
  page.on("pageerror", (e) => consoleErrors.push(`pageerror: ${e.message}`));
  page.on("response", (r) => {
    // a browser's automatic /favicon.ico probe is not a game defect
    if (r.status() >= 400 && !r.url().endsWith("/favicon.ico")) {
      badResponses.push(`${r.status()} ${r.url()}`);
    }
  });

  await page.goto(`${base}/index.html`, { waitUntil: "load", timeout: 15000 });

  let handle = false;
  try {
    await page.waitForFunction(
      () => window.__starship && window.__starship.controller,
      null,
      { timeout: 10000 }
    );
    handle = true;
  } catch {
    handle = false;
  }
  out.checks.load = handle;
  out.detail.load = handle ? "window.__starship exposed" : "window.__starship missing";

  const canvasStats = () =>
    page.evaluate(() => {
      const c = document.querySelector("canvas");
      if (!c) return { present: false };
      try {
        const ctx = c.getContext("2d");
        const w = c.width, h = c.height;
        const d = ctx.getImageData(0, 0, w, h).data;
        let hash = 0, nonBg = 0, n = 0;
        const colors = new Set();
        const bg = (d[0] << 16) | (d[1] << 8) | d[2];
        for (let i = 0; i < d.length; i += 4 * 53) {
          const px = (d[i] << 16) | (d[i + 1] << 8) | d[i + 2];
          colors.add(px);
          if (px !== bg) nonBg++;
          n++;
          hash = (hash * 31 + px) >>> 0;
        }
        return { present: true, w, h, hash, distinct: colors.size,
                 nonBgFrac: n ? nonBg / n : 0 };
      } catch (e) {
        return { present: true, error: `${e.name}: ${e.message}` };
      }
    });

  const readState = () => page.evaluate(() => window.__starship.state());

  // Poll a state predicate instead of sleeping a fixed time: under load a
  // correct game can be slower than the nominal 60 Hz, and a fixed sleep
  // would false-fail it (observed as a flake in the full bench suite).
  const waitState = async (pred, timeoutMs, intervalMs = 50) => {
    const t0 = Date.now();
    let st = await readState();
    while (!pred(st) && Date.now() - t0 < timeoutMs) {
      await sleep(intervalMs);
      st = await readState();
    }
    return st;
  };

  if (handle) {
    // --- canvas present + non-blank (poll: the first rAF paint can lag) ---
    const nonblank = (c) => !!c.present && !c.error
      && (c.distinct >= 5 || c.nonBgFrac > 0.02);
    let cs = await canvasStats();
    for (let i = 0; i < 50 && !nonblank(cs); i++) {
      await sleep(100);
      cs = await canvasStats();
    }
    out.checks.canvas_present = !!cs.present;
    out.checks.canvas_nonblank = nonblank(cs);
    out.detail.canvas = cs;

    // --- idle: tick advances + frame changes with NO input ---------------
    // Poll up to 4s: under load the page can run below the nominal 60 Hz.
    const k0 = (await readState()).tick;
    const f0 = await canvasStats();
    let k1 = k0;
    let f1 = f0;
    for (let i = 0; i < 40; i++) {
      await sleep(100);
      k1 = (await readState()).tick;
      f1 = await canvasStats();
      if (k1 - k0 >= 6 && f0.hash !== f1.hash) break;
    }
    out.checks.idle_tick_advanced = k1 - k0 >= 6;
    out.checks.idle_frame_changed = !!f0.hash && f0.hash !== f1.hash;
    out.detail.idle = { tick0: k0, tick1: k1, frame_changed: f0.hash !== f1.hash };

    // --- W x4 -> thrust 1.0 ----------------------------------------------
    const y0 = (await readState()).ship.y;
    for (let i = 0; i < 4; i++) {
      await page.keyboard.press("w");
      await sleep(40);
    }
    const sThrust = await waitState((s) => Math.abs(s.ship.thrust - 1) < 1e-6, 3000);
    out.checks.thrust_key = Math.abs(sThrust.ship.thrust - 1) < 1e-6;
    out.detail.thrust = { thrust: sThrust.ship.thrust };

    // --- takeoff ----------------------------------------------------------
    const sFly = await waitState((s) => s.status === "FLYING" && s.ship.y > y0 + 1, 4000);
    out.checks.takeoff = sFly.status === "FLYING" && sFly.ship.y > y0 + 1;
    out.detail.takeoff = { status: sFly.status, y0, y: sFly.ship.y };

    // --- tilt sign: D -> flies right --------------------------------------
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press("d");
      await sleep(40);
    }
    const sTilt = await waitState((s) => s.ship.tilt > 0 && s.ship.vx > 0, 3000);
    out.checks.tilt_sign = sTilt.ship.tilt > 0 && sTilt.ship.vx > 0;
    out.detail.tilt = { tilt: sTilt.ship.tilt, vx: sTilt.ship.vx };

    // --- audio: ready + 4 buffers after the first key press ---------------
    let audio = { ready: false, buffers: [] };
    for (let i = 0; i < 80; i++) {
      audio = await page.evaluate(() => {
        const a = window.__starship.audio;
        return a ? { ready: !!a.ready, buffers: Object.keys(a.buffers || {}) } : { ready: false, buffers: [] };
      });
      if (audio.ready) break;
      await sleep(100);
    }
    const want = ["thrust", "wind", "land", "crash"];
    out.checks.audio_ready = audio.ready && want.every((k) => audio.buffers.includes(k));
    out.detail.audio = audio;

    // --- restart ----------------------------------------------------------
    const sBeforeR = await readState();
    await page.keyboard.press("r");
    const sR = await waitState(
      (s) => s.status === "READY" && s.tick < sBeforeR.tick, 1500);
    out.checks.restart = sR.status === "READY" && sR.tick < sBeforeR.tick;
    out.detail.restart = { status: sR.status, tick_before: sBeforeR.tick, tick: sR.tick };

    // --- thrust step discipline: one press = one 25% step ------------------
    // A play loop that repeats the action every tick while a key is HELD
    // turns the discrete 25% step into a continuous ramp (0 -> 100% in
    // ~70 ms; Hy4.1 2026-12-25: nextAction() returned the held key's action
    // every tick). Hold W for 150 ms: a conforming build applies exactly
    // one THRUST_UP (thrust 0.25); a self-repeating loop saturates to 1.0.
    await page.keyboard.down("w");
    await sleep(150);
    await page.keyboard.up("w");
    await sleep(150);
    const sStep = await readState();
    out.checks.thrust_step = Math.abs(sStep.ship.thrust - 0.25) < 1e-6;
    out.detail.thrust_step = { thrust: sStep.ship.thrust, expected: 0.25 };

    // --- tick-rate probe: idle window vs key-burst window ------------------
    const nominal = await page.evaluate(
      () => (window.__starship.controller && window.__starship.controller.tickRate) || 60
    );
    const t0 = Date.now();
    const a0 = (await readState()).tick;
    await sleep(500);
    const a1 = (await readState()).tick;
    const t1 = Date.now();
    const idleRate = (a1 - a0) / ((t1 - t0) / 1000);

    const b0 = (await readState()).tick;
    const tb0 = Date.now();
    await page.evaluate(async () => {
      for (let i = 0; i < 30; i++) {
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "w", bubbles: true }));
        await new Promise((r) => setTimeout(r, 15));
      }
    });
    const b1 = (await readState()).tick;
    const tb1 = Date.now();
    const burstRate = (b1 - b0) / ((tb1 - tb0) / 1000);

    const fr = {
      verdict: "ok",
      idle_tick_rate: Math.round(idleRate * 10) / 10,
      burst_tick_rate: Math.round(burstRate * 10) / 10,
      nominal: nominal,
      detail: "",
    };
    if (burstRate > 1.3 * nominal) {
      fr.verdict = "accelerates";
      fr.detail = `tick rate under keypresses ${burstRate.toFixed(1)}/s exceeds nominal ${nominal}/s (idle ${idleRate.toFixed(1)}/s)`;
    } else {
      fr.detail = `tick rate under keypresses ${burstRate.toFixed(1)}/s (idle ${idleRate.toFixed(1)}/s; nominal ${nominal}/s)`;
    }
    out.flap_rate = fr;
  }

  out.checks.console_clean = consoleErrors.length === 0 && badResponses.length === 0;
  out.detail.console_errors = consoleErrors.slice(0, 10);
  out.detail.bad_responses = badResponses.slice(0, 10);

  const required = ["load", "console_clean", "canvas_present", "canvas_nonblank",
    "idle_tick_advanced", "idle_frame_changed", "thrust_key", "takeoff",
    "tilt_sign", "restart", "thrust_step", "audio_ready"];
  out.ok = required.every((k) => out.checks[k] === true);
} catch (e) {
  out.errors.push(`${e.name}: ${e.message}`);
  out.ok = false;
} finally {
  try {
    if (browser) await browser.close();
  } catch { /* ignore */ }
  try {
    if (server) server.kill("SIGKILL");
  } catch { /* ignore */ }
}

console.log(JSON.stringify(out));
