/**
 * Visible contract tests for the STARSHIP GameController API.
 *
 * These tests are VALUE-AGNOSTIC: they verify the shape and behavior of the
 * controller contract, not the specific physics constants (those come from
 * reference.md and are checked by a separate suite). They exist so you can
 * iterate against the API while building.
 *
 * Run from the project root:   node --test tests/test_contract.mjs
 * (the harness runs this same file with DS_SANDBOX pointing at your build)
 */

import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";

const SANDBOX = process.env.DS_SANDBOX || process.cwd();
const P = await import(pathToFileURL(path.join(SANDBOX, "src/physics.js")).href);
const { GameController } = await import(
  pathToFileURL(path.join(SANDBOX, "src/controller.js")).href
);

const CONSTANTS = [
  "TICK_RATE", "DT", "GRAVITY", "THRUST_ACCEL", "DRY_MASS", "FUEL_MASS",
  "THRUST_STEP", "TILT_STEP", "MAX_TILT", "TILT_MAX", "FUEL_BURN",
  "WIND_DRAG", "MAX_LANDING_VY", "MAX_LANDING_TILT", "SEA_LEVEL",
  "WORLD_WIDTH", "TERRAIN_STEP", "SHIP_RADIUS", "PAD_HALF",
];
const FUNCTIONS = [
  "massOf", "mulberry32", "buildTerrain", "terrainHeight", "windAt",
  "padAt", "createWorld", "step", "stateOf",
];

function ctl(level = 0, seed = 42) {
  const c = new GameController();
  c.reset(level, seed);
  return c;
}

test("physics exports the required surface", () => {
  for (const name of CONSTANTS) {
    assert.equal(typeof P[name], "number", `physics.${name} must be a number`);
    assert.ok(Number.isFinite(P[name]), `physics.${name} must be finite`);
  }
  for (const name of FUNCTIONS) {
    assert.equal(typeof P[name], "function", `physics.${name} must be a function`);
  }
  assert.equal(typeof P.STATUS, "object", "physics.STATUS must be an object");
  for (const s of ["READY", "FLYING", "LANDED", "CRASHED", "WON"]) {
    assert.equal(P.STATUS[s], s, `STATUS.${s} must be the string ${s}`);
  }
  assert.ok(Array.isArray(P.LEVELS), "physics.LEVELS must be an array");
  assert.equal(P.LEVELS.length, 4, "LEVELS must have exactly 4 entries");
});

test("level definitions expose the required fields", () => {
  for (const [i, L] of P.LEVELS.entries()) {
    assert.equal(typeof L.name, "string", `level ${i} name`);
    assert.equal(typeof L.seed, "number", `level ${i} seed`);
    assert.equal(typeof L.fuel, "number", `level ${i} fuel`);
    assert.equal(typeof L.base, "number", `level ${i} base`);
    assert.equal(typeof L.hills, "number", `level ${i} hills`);
    assert.ok(Array.isArray(L.bumps), `level ${i} bumps`);
    assert.ok(Array.isArray(L.pads) && L.pads.length >= 2, `level ${i} pads`);
    assert.ok(Array.isArray(L.wind) && L.wind.length >= 1, `level ${i} wind`);
    assert.ok(L.pads.some((p) => p.target === true), `level ${i} needs a target pad`);
    for (const p of L.pads) {
      for (const k of ["x", "y", "half", "target"]) {
        assert.ok(k in p, `level ${i} pad missing ${k}`);
      }
    }
    for (const b of L.wind) {
      for (const k of ["yMin", "yMax", "speed", "dir"]) {
        assert.ok(k in b, `level ${i} wind band missing ${k}`);
      }
    }
  }
});

test("GameController surface", () => {
  const c = new GameController();
  for (const m of ["reset", "step", "state", "setSpeed", "nextLevel"]) {
    assert.equal(typeof c[m], "function", `GameController.${m} missing`);
  }
  assert.equal(c.levelCount, 4, "levelCount must be 4");
  assert.equal(c.tickRate, P.TICK_RATE, "tickRate must equal TICK_RATE");
});

test("reset starts a READY world at tick 0", () => {
  const c = ctl(0, 42);
  const st = c.state();
  assert.equal(st.status, "READY");
  assert.equal(st.tick, 0);
  assert.equal(st.level, 0);
  assert.equal(st.complete, false);
});

test("state shape", () => {
  const st = ctl(0, 42).state();
  for (const k of ["level", "seed", "tick", "status", "complete", "ship",
                   "altitude", "wind", "pads"]) {
    assert.ok(k in st, `state missing ${k}`);
  }
  for (const k of ["x", "y", "vx", "vy", "tilt", "thrust", "fuel", "mass"]) {
    assert.ok(k in st.ship, `state.ship missing ${k}`);
    assert.equal(typeof st.ship[k], "number", `state.ship.${k} must be a number`);
  }
  assert.ok(Array.isArray(st.pads) && st.pads.length >= 2, "state.pads");
});

test("step advances the tick by exactly one and returns the state", () => {
  const c = ctl(0, 42);
  const st = c.step("NONE");
  assert.equal(typeof st, "object");
  assert.equal(st.tick, 1);
  assert.equal(c.state().tick, 1);
});

test("thrust actions change thrust in opposite directions", () => {
  const a = ctl(0, 42);
  const b = ctl(0, 42);
  const t0 = a.state().ship.thrust;
  const up = a.step("THRUST_UP").ship.thrust;
  assert.ok(up > t0, "THRUST_UP must raise thrust");
  // raise first, then THRUST_DOWN must lower it (thrust floors at 0)
  b.step("THRUST_UP");
  const mid = b.state().ship.thrust;
  const down = b.step("THRUST_DOWN").ship.thrust;
  assert.ok(down < mid, "THRUST_DOWN must lower thrust");
});

test("tilt actions change tilt in opposite directions", () => {
  const a = ctl(0, 42);
  const b = ctl(0, 42);
  const r = a.step("TILT_RIGHT").ship.tilt;
  const l = b.step("TILT_LEFT").ship.tilt;
  assert.ok(r > 0, "TILT_RIGHT must raise tilt");
  assert.ok(l < 0, "TILT_LEFT must lower tilt");
});

test("unknown action behaves like NONE", () => {
  const a = ctl(0, 42);
  const b = ctl(0, 42);
  assert.deepEqual(a.step("TELEPORT"), b.step("NONE"));
});

test("RESTART resets the world", () => {
  const c = ctl(0, 42);
  c.step("THRUST_UP");
  c.step("THRUST_UP");
  assert.ok(c.state().tick > 0);
  const st = c.step("RESTART");
  assert.equal(st.tick, 0);
  assert.equal(st.status, "READY");
});

test("setSpeed never affects physics", () => {
  const a = ctl(0, 42);
  const b = ctl(0, 42);
  b.setSpeed(0.5);
  assert.deepEqual(a.step("THRUST_UP"), b.step("THRUST_UP"));
});

test("nextLevel advances the level", () => {
  const c = ctl(0, 42);
  const st = c.nextLevel();
  assert.equal(st.level, 1);
  assert.equal(st.status, "READY");
});

test("same (level, seed) + same actions -> identical state", () => {
  const run = () => {
    const c = ctl(1, 7);
    const out = [];
    for (let i = 0; i < 40; i++) {
      const act = i % 5 === 0 ? "THRUST_UP" : i % 7 === 0 ? "TILT_RIGHT" : "NONE";
      out.push(c.step(act));
    }
    return out;
  };
  assert.deepEqual(run(), run());
});
