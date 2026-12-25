/**
 * Hidden evaluation suite — exact values from reference.md §4.
 *
 * Harness-owned. NOT shipped to the model's sandbox. The harness runs it
 * with DS_SANDBOX pointing at the model's build directory:
 *
 *   DS_SANDBOX=<sandbox> node --test hidden/test_hidden.mjs
 *
 * Checks:
 * - exact world constants and level definitions (reference.md §4.1-4.2)
 * - terrain generator formula (reference.md §4.3)
 * - determinism: same (level, seed) -> identical world and replay (§4.8)
 * - seed sensitivity: different seeds -> different terrain
 * - thrust / tilt steps, tilt sign, takeoff, fuel burn, empty-tank death
 * - fuel mass model, tilted-thrust cos/sin, wind bands and wind drag
 * - landing / crash / WON semantics, frozen flight, RESTART (§4.6-4.7)
 * - state snapshot fields (§4.9)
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

const {
  TICK_RATE, DT, GRAVITY, THRUST_ACCEL, DRY_MASS, FUEL_MASS, THRUST_STEP,
  TILT_STEP, MAX_TILT, TILT_MAX, FUEL_BURN, WIND_DRAG, MAX_LANDING_VY,
  MAX_LANDING_TILT, SEA_LEVEL, WORLD_WIDTH, TERRAIN_STEP, SHIP_RADIUS,
  PAD_HALF, LEVELS, STATUS, createWorld, step, stateOf, terrainHeight,
  windAt, padAt, buildTerrain, massOf,
} = P;

const near = (a, b, eps = 1e-9) => Math.abs(a - b) <= eps;

// --- exact constants from reference.md §4.1 ---------------------------------

test("world constants are exact", () => {
  assert.equal(TICK_RATE, 60);
  assert.equal(DT, 1 / 60);
  assert.equal(GRAVITY, 120);
  assert.equal(THRUST_ACCEL, 480);
  assert.equal(DRY_MASS, 1.0);
  assert.equal(FUEL_MASS, 1.0);
  assert.equal(THRUST_STEP, 0.25);
  assert.equal(TILT_STEP, 0.05);
  assert.equal(MAX_TILT, Math.PI / 6);
  assert.equal(TILT_MAX, 1.10);
  assert.equal(FUEL_BURN, 0.05);
  assert.equal(WIND_DRAG, 0.6);
  assert.equal(MAX_LANDING_VY, 60);
  assert.equal(MAX_LANDING_TILT, 0.35);
  assert.equal(SEA_LEVEL, 0);
  assert.equal(WORLD_WIDTH, 6000);
  assert.equal(TERRAIN_STEP, 16);
  assert.equal(SHIP_RADIUS, 12);
  assert.equal(PAD_HALF, 70);
});

// --- exact level definitions from reference.md §4.2 -------------------------

const LEVEL_EXPECT = [
  {
    name: "Coastal Hop", seed: 101, fuel: 100, base: 90, hills: 28,
    bumps: [],
    pads: [{ x: 300, y: 130, half: 70, target: false },
           { x: 2500, y: 130, half: 70, target: true }],
    wind: [{ yMin: -400, yMax: 4000, speed: 0, dir: 1 }],
  },
  {
    name: "Island Run", seed: 202, fuel: 85, base: -70, hills: 22,
    bumps: [{ x: 2100, width: 280, height: 200 }],
    pads: [{ x: 300, y: 70, half: 70, target: false },
           { x: 2100, y: 110, half: 70, target: true }],
    wind: [{ yMin: -400, yMax: 220, speed: 35, dir: 1 },
           { yMin: 220, yMax: 4000, speed: 70, dir: -1 }],
  },
  {
    name: "Mountain Pass", seed: 303, fuel: 70, base: 80, hills: 30,
    bumps: [{ x: 2300, width: 420, height: 420 }],
    pads: [{ x: 300, y: 120, half: 70, target: false },
           { x: 2300, y: 470, half: 70, target: true }],
    wind: [{ yMin: -400, yMax: 300, speed: 50, dir: -1 },
           { yMin: 300, yMax: 4000, speed: 90, dir: 1 }],
  },
  {
    name: "Valley of Winds", seed: 404, fuel: 55, base: 220, hills: 40,
    bumps: [{ x: 1300, width: 380, height: 380 },
            { x: 2900, width: 380, height: 380 }],
    pads: [{ x: 300, y: 260, half: 70, target: false },
           { x: 2100, y: 240, half: 70, target: true }],
    wind: [{ yMin: -400, yMax: 250, speed: 60, dir: 1 },
           { yMin: 250, yMax: 450, speed: 110, dir: -1 },
           { yMin: 450, yMax: 4000, speed: 80, dir: 1 }],
  },
];

test("level count and names", () => {
  assert.equal(LEVELS.length, 4);
  assert.deepEqual(LEVELS.map((l) => l.name), LEVEL_EXPECT.map((l) => l.name));
});

test("level definitions are exact", () => {
  for (let i = 0; i < LEVEL_EXPECT.length; i++) {
    const L = LEVELS[i];
    const E = LEVEL_EXPECT[i];
    assert.equal(L.name, E.name, `level ${i} name`);
    assert.equal(L.seed, E.seed, `level ${i} seed`);
    assert.equal(L.fuel, E.fuel, `level ${i} fuel`);
    assert.equal(L.base, E.base, `level ${i} base`);
    assert.equal(L.hills, E.hills, `level ${i} hills`);
    assert.deepEqual(L.bumps, E.bumps, `level ${i} bumps`);
    assert.deepEqual(L.pads, E.pads, `level ${i} pads`);
    assert.deepEqual(L.wind, E.wind, `level ${i} wind`);
  }
});

// --- terrain generator (reference.md §4.3) ----------------------------------

function refMulberry32(a) {
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function refTerrain(level, seed) {
  const rng = refMulberry32(seed === null || seed === undefined ? level.seed : seed);
  const n = Math.ceil(WORLD_WIDTH / TERRAIN_STEP) + 1;
  const h = new Float64Array(n);
  const p1 = rng() * Math.PI * 2;
  const p2 = rng() * Math.PI * 2;
  const p3 = rng() * Math.PI * 2;
  for (let i = 0; i < n; i++) {
    const x = i * TERRAIN_STEP;
    h[i] = level.base
      + level.hills * Math.sin(x * 0.0035 + p1)
      + level.hills * 0.5 * Math.sin(x * 0.009 + p2)
      + level.hills * 0.25 * Math.sin(x * 0.021 + p3);
  }
  for (const b of level.bumps || []) {
    for (let i = 0; i < n; i++) {
      const x = i * TERRAIN_STEP;
      const d = (x - b.x) / b.width;
      h[i] += b.height * Math.exp(-d * d);
    }
  }
  for (const pad of level.pads) {
    const i0 = Math.max(0, Math.floor((pad.x - pad.half) / TERRAIN_STEP));
    const i1 = Math.min(n - 1, Math.ceil((pad.x + pad.half) / TERRAIN_STEP));
    for (let i = i0; i <= i1; i++) h[i] = pad.y;
  }
  return h;
}

test("buildTerrain matches the documented formula", () => {
  for (let li = 0; li < 4; li++) {
    for (const seed of [null, 42]) {
      const got = buildTerrain(LEVELS[li], seed);
      const want = refTerrain(LEVELS[li], seed);
      assert.equal(got.length, want.length, `level ${li} seed ${seed} length`);
      for (let i = 0; i < want.length; i++) {
        assert.ok(near(got[i], want[i], 1e-9),
          `level ${li} seed ${seed} terrain[${i}]: ${got[i]} != ${want[i]}`);
      }
    }
  }
});

test("same (level, seed) gives the same world; a different seed changes terrain", () => {
  const a = createWorld(1, 42);
  const b = createWorld(1, 42);
  assert.deepEqual(Array.from(a.terrain), Array.from(b.terrain));
  assert.deepEqual(a.ship, b.ship);
  const c = createWorld(1, 43);
  assert.notDeepEqual(Array.from(a.terrain), Array.from(c.terrain));
});

test("terrain is deterministic and pads are flat", () => {
  const w = createWorld(0, null);
  for (const pad of w.pads) {
    assert.equal(terrainHeight(w, pad.x), pad.y);
    assert.equal(terrainHeight(w, pad.x + pad.half - 1), pad.y);
  }
  assert.equal(padAt(w, w.pads[0].x).target, false);
  assert.equal(padAt(w, w.pads[1].x).target, true);
  assert.equal(padAt(w, 10), null);
});

test("terrainHeight interpolates linearly between samples", () => {
  const w = createWorld(0, null);
  const i = 40;
  const a = w.terrain[i];
  const b = w.terrain[i + 1];
  const mid = terrainHeight(w, (i + 0.5) * TERRAIN_STEP);
  assert.ok(near(mid, (a + b) / 2, 1e-9), `midpoint ${mid} != ${(a + b) / 2}`);
});

// --- physics semantics (reference.md §4.5) ----------------------------------

test("thrust steps in 25% increments and caps at 0..1", () => {
  let w = createWorld(0, null);
  w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 0.25);
  w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 0.5);
  w = step(w, "THRUST_UP");
  w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 1);
  w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 1);
  for (let i = 0; i < 6; i++) w = step(w, "THRUST_DOWN");
  assert.equal(w.ship.thrust, 0);
});

test("tilt steps 5% per press, capped at +-TILT_MAX (110%)", () => {
  let w = createWorld(0, null);
  w = step(w, "TILT_RIGHT");
  assert.ok(near(w.ship.tilt, 0.05, 1e-12));
  w = step(w, "TILT_LEFT");
  w = step(w, "TILT_LEFT");
  assert.ok(near(w.ship.tilt, -0.05, 1e-12));
  for (let i = 0; i < 40; i++) w = step(w, "TILT_LEFT");
  assert.equal(w.ship.tilt, -TILT_MAX);
  for (let i = 0; i < 60; i++) w = step(w, "TILT_RIGHT");
  assert.equal(w.ship.tilt, TILT_MAX);
  // 22 presses of 5% reach the cap
  let w2 = createWorld(0, null);
  for (let i = 0; i < 22; i++) w2 = step(w2, "TILT_RIGHT");
  assert.equal(w2.ship.tilt, TILT_MAX);
});

test("D tilts the thrust left so the ship flies right; A flies left", () => {
  let w = createWorld(0, null);
  for (let i = 0; i < 4; i++) w = step(w, "THRUST_UP");
  for (let i = 0; i < 6; i++) w = step(w, "TILT_RIGHT");
  for (let i = 0; i < 60; i++) w = step(w, "NONE");
  assert.ok(w.ship.vx > 0, `D should fly right (vx=${w.ship.vx})`);

  let w2 = createWorld(0, null);
  for (let i = 0; i < 4; i++) w2 = step(w2, "THRUST_UP");
  for (let i = 0; i < 6; i++) w2 = step(w2, "TILT_LEFT");
  for (let i = 0; i < 60; i++) w2 = step(w2, "NONE");
  assert.ok(w2.ship.vx < 0, `A should fly left (vx=${w2.ship.vx})`);
});

test("ship takes off from the pad at full thrust", () => {
  let w = createWorld(0, null);
  assert.equal(w.status, STATUS.READY);
  const y0 = w.ship.y;
  for (let i = 0; i < 4; i++) w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 1);
  for (let i = 0; i < 30; i++) w = step(w, "NONE");
  assert.equal(w.status, STATUS.FLYING);
  assert.ok(w.ship.y > y0 + 1, `ship should climb (y ${w.ship.y} vs ${y0})`);
});

test("25% thrust cannot lift off (below gravity)", () => {
  let w = createWorld(0, null);
  w = step(w, "THRUST_UP");
  for (let i = 0; i < 60; i++) w = step(w, "NONE");
  assert.equal(w.status, STATUS.READY);
  assert.ok(near(w.ship.y, w.pads[0].y + SHIP_RADIUS, 1e-9));
});

test("fuel burns with thrust and never goes negative", () => {
  let w = createWorld(0, null);
  const f0 = w.ship.fuel;
  for (let i = 0; i < 4; i++) w = step(w, "THRUST_UP");
  for (let i = 0; i < 60; i++) w = step(w, "NONE");
  assert.ok(w.ship.fuel < f0, "fuel should burn at full thrust");
  assert.ok(Math.abs((f0 - w.ship.fuel) - FUEL_BURN) < 0.01,
    "1s at 100% burns FUEL_BURN");
  // no burn at zero thrust
  let w2 = createWorld(0, null);
  const g0 = w2.ship.fuel;
  for (let i = 0; i < 60; i++) w2 = step(w2, "NONE");
  assert.equal(w2.ship.fuel, g0);
});

test("empty tank: the engine is dead — W cannot relight it", () => {
  const w = createWorld(0, null);
  const empty = { ...w, status: STATUS.FLYING,
    ship: { ...w.ship, y: 400, vy: 0, vx: 0, tilt: 0, thrust: 0, fuel: 0 } };
  let s = empty;
  for (let i = 0; i < 4; i++) s = step(s, "THRUST_UP");
  assert.equal(s.ship.thrust, 0, "thrust must stay 0 with an empty tank");
  const before = s.ship.vy;
  s = step(s, "NONE");
  assert.ok(near((s.ship.vy - before) + GRAVITY * DT, 0, 1e-9),
    "only gravity acts on an empty tank");
});

test("burning the tank dry kills thrust", () => {
  let w = createWorld(0, null);
  for (let i = 0; i < 4; i++) w = step(w, "THRUST_UP");
  let guard = 0;
  while (w.ship.fuel > 0 && guard++ < 60 * 60) w = step(w, "NONE");
  assert.equal(w.ship.fuel, 0);
  assert.equal(w.ship.thrust, 0);
  w = step(w, "THRUST_UP");
  assert.equal(w.ship.thrust, 0, "W must not relight a dry engine");
});

test("wind bands are altitude dependent", () => {
  const w = createWorld(1, null);
  assert.equal(windAt(w, 100), 35);
  assert.equal(windAt(w, 500), -70);
  const w3 = createWorld(3, null);
  assert.equal(windAt(w3, 100), 60);
  assert.equal(windAt(w3, 300), -110);
  assert.equal(windAt(w3, 600), 80);
});

test("wind pushes the ship horizontally", () => {
  let w = createWorld(1, null);
  // 75% thrust lifts off (50% is hover at full fuel), then settle to 50%
  for (let i = 0; i < 3; i++) w = step(w, "THRUST_UP");
  for (let i = 0; i < 30; i++) w = step(w, "NONE");
  w = step(w, "THRUST_DOWN");
  for (let i = 0; i < 120; i++) w = step(w, "NONE");
  assert.ok(w.ship.y < 220, `should stay in the low wind band (y=${w.ship.y})`);
  assert.ok(w.ship.vx > 5, `wind should push vx right (vx=${w.ship.vx})`);
});

test("wind does not push a ship sitting on the pad", () => {
  let w = createWorld(1, null);
  for (let i = 0; i < 60; i++) w = step(w, "NONE");
  assert.equal(w.ship.vx, 0, "a READY ship must not slide");
});

test("fuel mass: full tank is 50% of the ship, acceleration doubles when empty", () => {
  const w = createWorld(0, null);
  // massOf(ship) is the documented form (reference §4.5); a fuel-number
  // signature is accepted too — the reference documents the formula, not
  // the argument shape.
  const massAt = (f) => {
    const a = massOf({ fuel: f });
    return Number.isFinite(a) ? a : massOf(f);
  };
  assert.equal(massAt(1), 2.0);
  assert.equal(massAt(0), 1.0);
  assert.equal(massAt(0.5), 1.5);

  const heavy = { ...w, status: STATUS.FLYING,
    ship: { ...w.ship, y: 400, vy: 0, vx: 0, tilt: 0, thrust: 1, fuel: 1 } };
  const light = { ...w, status: STATUS.FLYING,
    ship: { ...w.ship, y: 400, vy: 0, vx: 0, tilt: 0, thrust: 1, fuel: 0.0001 } };
  const a = step(heavy, "NONE");
  const b = step(light, "NONE");
  const tA = (a.ship.vy - heavy.ship.vy) + GRAVITY * DT;
  const tB = (b.ship.vy - light.ship.vy) + GRAVITY * DT;
  assert.ok(Math.abs(tB / tA - 2) < 0.01, `empty tank should accelerate 2x (${tB} vs ${tA})`);
});

test("tilted thrust loses vertical component (cos) and gains horizontal (sin)", () => {
  const w = createWorld(0, null);
  const mk = (tilt) => ({ ...w, status: STATUS.FLYING,
    ship: { ...w.ship, y: 400, vy: 0, vx: 0, tilt, thrust: 1, fuel: 1 } });
  const straight = mk(0), tilted = mk(0.5); // 0.5 * 30 deg = 15 deg
  const a = step(straight, "NONE");
  const b = step(tilted, "NONE");
  assert.ok(b.ship.vy < a.ship.vy, "tilted ship must gain less vertical speed");
  assert.ok(b.ship.vx > 0, "tilted ship must gain horizontal speed");
  const tS = (a.ship.vy - straight.ship.vy) + GRAVITY * DT;
  const tT = (b.ship.vy - tilted.ship.vy) + GRAVITY * DT;
  assert.ok(Math.abs(tT / tS - Math.cos(0.5 * MAX_TILT)) < 0.01, `cos loss (${tT / tS})`);
  const hT = b.ship.vx - tilted.ship.vx;
  assert.ok(Math.abs(hT / tT - Math.tan(0.5 * MAX_TILT)) < 0.01, `sin/cos (${hT / tT})`);
});

// --- landing / crash / status semantics (reference.md §4.6-4.7) -------------

test("safe landing on the target pad completes the level", () => {
  const w = createWorld(0, null);
  const pad = w.pads.find((p) => p.target);
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -10,
            tilt: 0, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.LANDED);
  assert.equal(s.complete, true);
});

test("hard landing crashes", () => {
  const w = createWorld(0, null);
  const pad = w.pads.find((p) => p.target);
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -400,
            tilt: 0, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.CRASHED);
  assert.equal(s.complete, false);
});

test("a tilted landing crashes even when slow", () => {
  const w = createWorld(0, null);
  const pad = w.pads.find((p) => p.target);
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -10,
            tilt: 0.5, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.CRASHED);
});

test("landing back on the launch pad is safe but does not complete", () => {
  const w = createWorld(0, null);
  const pad = w.pads[0];
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -10,
            tilt: 0, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.LANDED);
  assert.equal(s.complete, false);
});

test("a finished flight is frozen; RESTART resets it", () => {
  const w = createWorld(0, null);
  const pad = w.pads.find((p) => p.target);
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -10,
            tilt: 0, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.LANDED);
  const frozen = step(s, "THRUST_UP");
  assert.equal(frozen.tick, s.tick);
  assert.equal(frozen.status, STATUS.LANDED);
  const fresh = step(s, "RESTART");
  assert.equal(fresh.status, STATUS.READY);
  assert.equal(fresh.tick, 0);
});

test("last level landing is WON", () => {
  const w = createWorld(LEVELS.length - 1, null);
  const pad = w.pads.find((p) => p.target);
  let s = {
    ...w,
    status: STATUS.FLYING,
    ship: { ...w.ship, x: pad.x, y: pad.y + SHIP_RADIUS + 2, vx: 0, vy: -10,
            tilt: 0, thrust: 0, fuel: 1 },
  };
  for (let i = 0; i < 60 && s.status === STATUS.FLYING; i++) s = step(s, "NONE");
  assert.equal(s.status, STATUS.WON);
  assert.equal(s.complete, true);
});

test("stateOf exposes the HUD fields", () => {
  const w = createWorld(0, null);
  const st = stateOf(w);
  assert.equal(st.level, 0);
  assert.equal(st.status, STATUS.READY);
  assert.equal(typeof st.altitude, "number");
  assert.equal(st.wind, 0);
  assert.equal(st.pads.length, 2);
  assert.equal(st.ship.mass, DRY_MASS + FUEL_MASS * w.ship.fuel);
});

// --- controller determinism (reference.md §4.8) -----------------------------

test("controller: same (level, seed) + same actions -> identical trace", () => {
  const trace = () => {
    const c = new GameController();
    c.reset(1, 42);
    const out = [];
    for (let i = 0; i < 120; i++) {
      const act = i % 9 === 0 ? "THRUST_UP" : i % 13 === 0 ? "TILT_RIGHT" : "NONE";
      out.push(c.step(act));
    }
    return out;
  };
  assert.deepEqual(trace(), trace());
});

test("controller: nextLevel advances the level and clamps at the last", () => {
  const c = new GameController();
  c.reset(0, null);
  assert.equal(c.nextLevel().level, 1);
  c.reset(3, null);
  assert.equal(c.nextLevel().level, 3);
});
