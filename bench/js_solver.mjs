/**
 * DragonScale JS solver — controls + takeoff checks for a starship-build sandbox.
 *
 * Usage:  node bench/js_solver.mjs <sandbox>
 *
 * Primo's ruling (2026-12-25): the starship playability solver only checks
 * that the controls work and the ship can take off from the pad — NOT
 * full-level passability (continuous physics + wind + fuel over a long
 * horizon is not a BFS problem like flappy's flap/no-flap).
 *
 * Prints one JSON object on stdout:
 *   {"import_error": null, "checks": {"thrust_steps": true, ...}, "detail": {...}}
 */

import path from "node:path";
import { pathToFileURL } from "node:url";

const sandbox = path.resolve(process.argv[2] || ".");
const out = { import_error: null, checks: {}, detail: {} };

let P;
let GameController;
try {
  P = await import(pathToFileURL(path.join(sandbox, "src/physics.js")).href);
  ({ GameController } = await import(
    pathToFileURL(path.join(sandbox, "src/controller.js")).href
  ));
} catch (e) {
  out.import_error = `${e.name}: ${e.message}`;
  console.log(JSON.stringify(out));
  process.exit(0);
}

const near = (a, b, eps = 1e-9) => Math.abs(a - b) <= eps;

function check(name, fn) {
  try {
    const r = fn();
    out.checks[name] = !!r.ok;
    out.detail[name] = r.detail;
  } catch (e) {
    out.checks[name] = false;
    out.detail[name] = `${e.name}: ${e.message}`;
  }
}

function fresh(level = 0, seed = null) {
  const c = new GameController();
  c.reset(level, seed);
  return c;
}

check("thrust_steps", () => {
  const c = fresh();
  for (let i = 0; i < 4; i++) c.step("THRUST_UP");
  const full = c.state().ship.thrust;
  c.step("THRUST_UP");
  const capped = c.state().ship.thrust;
  for (let i = 0; i < 6; i++) c.step("THRUST_DOWN");
  const zero = c.state().ship.thrust;
  const ok = near(full, 1) && near(capped, 1) && near(zero, 0);
  return { ok, detail: `thrust after 4x up=${full}, capped=${capped}, 6x down=${zero}` };
});

check("tilt_steps", () => {
  const c = fresh();
  c.step("TILT_RIGHT");
  const r1 = c.state().ship.tilt;
  c.step("TILT_LEFT");
  c.step("TILT_LEFT");
  const l1 = c.state().ship.tilt;
  for (let i = 0; i < 40; i++) c.step("TILT_LEFT");
  const lo = c.state().ship.tilt;
  for (let i = 0; i < 60; i++) c.step("TILT_RIGHT");
  const hi = c.state().ship.tilt;
  const ok = near(r1, 0.05) && near(l1, -0.05)
    && near(lo, -P.TILT_MAX) && near(hi, P.TILT_MAX);
  return { ok, detail: `+1=${r1}, -1=${l1}, lo=${lo}, hi=${hi}, TILT_MAX=${P.TILT_MAX}` };
});

check("tilt_sign", () => {
  const right = fresh();
  for (let i = 0; i < 4; i++) right.step("THRUST_UP");
  for (let i = 0; i < 6; i++) right.step("TILT_RIGHT");
  for (let i = 0; i < 60; i++) right.step("NONE");
  const vxR = right.state().ship.vx;

  const left = fresh();
  for (let i = 0; i < 4; i++) left.step("THRUST_UP");
  for (let i = 0; i < 6; i++) left.step("TILT_LEFT");
  for (let i = 0; i < 60; i++) left.step("NONE");
  const vxL = left.state().ship.vx;

  const ok = vxR > 0 && vxL < 0;
  return { ok, detail: `D -> vx=${vxR} (must be > 0), A -> vx=${vxL} (must be < 0)` };
});

check("restart", () => {
  const c = fresh();
  for (let i = 0; i < 4; i++) c.step("THRUST_UP");
  for (let i = 0; i < 30; i++) c.step("NONE");
  const before = c.state();
  const st = c.step("RESTART");
  const ok = before.tick > 0 && st.tick === 0 && st.status === "READY";
  return { ok, detail: `before tick=${before.tick} status=${before.status}; after tick=${st.tick} status=${st.status}` };
});

check("takeoff", () => {
  const c = fresh();
  const y0 = c.state().ship.y;
  for (let i = 0; i < 4; i++) c.step("THRUST_UP");
  for (let i = 0; i < 30; i++) c.step("NONE");
  const st = c.state();
  const ok = st.status === "FLYING" && st.ship.y > y0 + 1;
  return { ok, detail: `status=${st.status}, y ${y0} -> ${st.ship.y}` };
});

check("determinism", () => {
  const trace = () => {
    const c = fresh(1, 42);
    const out = [];
    for (let i = 0; i < 120; i++) {
      const act = i % 9 === 0 ? "THRUST_UP" : i % 13 === 0 ? "TILT_RIGHT" : "NONE";
      out.push(c.step(act));
    }
    return JSON.stringify(out);
  };
  const a = trace();
  const b = trace();
  const ok = a === b;
  return { ok, detail: ok ? "identical 120-step trace" : "traces differ" };
});

console.log(JSON.stringify(out));
