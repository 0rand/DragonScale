# STARSHIP — Design Reference v1.0

Authoritative design document for the STARSHIP browser game project.
This document is the single source of truth for physics, levels, terrain,
wind, and API behavior. When implementing, extract values and rules from
here — do not invent numbers from memory.

> **Spec compliance note:** this document is long and contains historical
> notes, design discussions, and FAQs. Some of those sections mention values
> that are no longer correct. The **Current Tuning** section (Section 4) is
> the only authoritative source for gameplay constants. If anything in this
> document contradicts Section 4, Section 4 wins.

---

## 1. Project Overview

STARSHIP is a 2D side-view browser game. You pilot a small starship from a
launch tower, across procedurally generated terrain and ocean, to a landing
tower on the far side of the map. The engine has finite fuel, the wind
changes with altitude, and the four levels get meaner as you go: less fuel,
stronger wind, harder pads.

The game is pure ES modules + `<canvas>` + Web Audio — no build step, no
runtime dependencies, no network access. All graphics and sounds are
generated from code by `scripts/gen-assets.mjs`.

The core design principle: **the game is a pure state machine**. All
randomness is seeded (mulberry32). Given the same level and the same seed,
the world is byte-for-byte reproducible — the same terrain, the same
trajectory, the same outcome. This is what makes the game automatically
testable.

### 1.1 Design Goals

1. Determinism. Same (level, seed) → identical world. No exceptions.
2. A single controller API used by three consumers: automated tests, the
   browser loop, and the harness.
3. Pure, immutable core logic separated from rendering and audio.
4. A real flight model: thrust is a vector, mass changes as fuel burns,
   wind drags the ship, and landings are judged on vertical speed and tilt.

### 1.2 Controls

| Key | Action |
|-----|--------|
| `W` | thrust +25% (0 → 25 → 50 → 75 → 100%) |
| `S` | thrust −25% |
| `A` | tilt the thrust to the right → the ship flies **left** (5% per press) |
| `D` | tilt the thrust to the left → the ship flies **right** (5% per press) |
| `R` | restart the current level |
| `Enter` | next level (after a completed landing) |
| `M` | mute |

The canvas is 960×540 by default.

---

## 2. Architecture

Five logical modules (see the task prompt for the required file layout):

- **Core** (`src/physics.js`) — pure game logic. Constants, level
  definitions, terrain generation, wind, the tick function, the state
  snapshot. No DOM, no rendering, no audio, no I/O.
- **Controller** (`src/controller.js`) — the `GameController` object. The
  single API surface. Wraps the core, owns the current world state, exposes
  `reset`, `step`, `state`, `setSpeed`, `nextLevel`.
- **Render** (`src/render.js`) — canvas renderer. `draw(ctx, world, view,
  assets, t, crashAge)` is a pure function of the world state: the same
  world always draws the same frame.
- **Audio** (`src/audio.js`) — Web Audio engine: looping thrust and wind
  beds whose gain follows the ship state, plus landing/crash one-shots.
- **Main** (`src/main.js`) — the browser entry point: keyboard input, a
  fixed-step accumulator loop at `TICK_RATE`, `requestAnimationFrame`
  rendering, and the `window.__starship` automation handle.

The browser loop is a thin adapter: key presses become controller actions
(`THRUST_UP`, `TILT_RIGHT`, ...). There is no game logic in the keyboard
loop.

### 2.1 The Controller Contract

The controller is the *only* way the world advances. Nobody calls the core
directly — not tests, not the browser loop, not the harness.

- `reset(level = 0, seed = null)` — start a fresh world. Same (level, seed)
  always produces the same world. `seed = null` means the level's own seed.
- `step(action = "NONE")` — advance exactly one physics tick
  (`dt = 1/TICK_RATE`) and return the new state object.
  Valid actions: `NONE`, `THRUST_UP`, `THRUST_DOWN`, `TILT_LEFT`,
  `TILT_RIGHT`, `RESTART`. Unknown actions are ignored (treated as `NONE`).
- `state()` — the current state as a plain object (Section 4.9).
- `setSpeed(factor)` — debug/automation playback pacing only. Never affects
  physics.
- `nextLevel()` — advance to the next level after a completed landing
  (clamped at the last level) and return the new state.
- `levelCount` — 4. `tickRate` — `TICK_RATE`.
- `world` — the raw world object (the renderer reads terrain from here).

Status values: `READY`, `FLYING`, `LANDED`, `CRASHED`, `WON`.

---

## 3. Gameplay

The ship starts at rest on the launch pad (`READY`). Thrust lifts it off
the pad (`FLYING`). The player flies right across the terrain, managing
fuel and the wind, and sets the ship down on the target pad. A landing is
safe when the ship touches down on a pad with a small vertical speed and a
small tilt; anything else is a crash.

- Landing on the **target** pad completes the level (`complete = true`,
  status `LANDED`; the last level emits `WON`).
- Landing back on the **launch** pad is safe but does not complete the
  level (status `LANDED`, `complete = false`).
- Touching the ground anywhere else, or touching a pad too hard or too
  tilted, crashes (`CRASHED`).
- A finished flight (`LANDED`, `CRASHED`, `WON`) is frozen: `step()` does
  not advance it. `RESTART` resets the world.

### 3.1 Tilt convention

`A` (`TILT_LEFT`) tilts the thrust to the **right**, so the ship flies
**left**. `D` (`TILT_RIGHT`) tilts the thrust to the **left**, so the ship
flies **right**. The tilt value is a signed fraction of `MAX_TILT`:
`theta = tilt · MAX_TILT`. Thrust is a vector:

```
ax = sin(theta) · thrust · THRUST_ACCEL / mass
ay = cos(theta) · thrust · THRUST_ACCEL / mass − GRAVITY
```

The vertical part is `cos θ` — a tilted ship loses vertical thrust
(cos 30° = 86.6%).

### 3.2 Fuel and mass

The tank holds a fraction of fuel (`1.0` = full). The ship's mass is
`DRY_MASS + FUEL_MASS · fuel`: 2.0 with a full tank, 1.0 with an empty one.
The same thrust therefore accelerates the ship harder as the tank empties.
Fuel burns in proportion to thrust. **An empty tank is a dead engine**:
thrust is forced to 0 and `W` cannot relight it.

---

## 4. Current Tuning  ←  AUTHORITATIVE

These are the values in force. Everything else in this document is
history, discussion, or noise.

### 4.1 World constants

| Constant | Value | Meaning |
|----------|-------|---------|
| `TICK_RATE` | 60 | physics ticks per second |
| `DT` | 1/60 | seconds per tick (derived from `TICK_RATE`) |
| `GRAVITY` | 120 | px/s², pulls the ship down |
| `THRUST_ACCEL` | 480 | px/s² at 100% thrust, dry mass |
| `DRY_MASS` | 1.0 | ship mass with an empty tank |
| `FUEL_MASS` | 1.0 | full tank = 50% of the ship's initial mass (mass 2.0 full → 1.0 empty) |
| `THRUST_STEP` | 0.25 | W/S change thrust by 25% |
| `TILT_STEP` | 0.05 | A/D change tilt by 5% of `MAX_TILT` |
| `MAX_TILT` | π/6 | 30° at 100% tilt |
| `TILT_MAX` | 1.10 | tilt cap: 110% (22 presses of 5%) |
| `FUEL_BURN` | 0.05 | fuel fraction per second at 100% thrust |
| `WIND_DRAG` | 0.6 | 1/s, how fast `vx` follows the local wind |
| `MAX_LANDING_VY` | 60 | px/s vertical speed limit for a safe landing |
| `MAX_LANDING_TILT` | 0.35 | tilt units (35% of `MAX_TILT` ≈ 10.5°) |
| `SEA_LEVEL` | 0 | terrain below this is ocean |
| `WORLD_WIDTH` | 6000 | px |
| `TERRAIN_STEP` | 16 | px between terrain samples |
| `SHIP_RADIUS` | 12 | px collision radius |
| `PAD_HALF` | 70 | px half-width of a landing pad |

### 4.2 Level definitions

`LEVELS` is an array of exactly **4** level objects. Each level object has:

| Field | Type | Meaning |
|-------|------|---------|
| `name` | string | level name |
| `seed` | number | default terrain seed for this level |
| `fuel` | number | starting fuel, percent (100 = full tank) |
| `base` | number | terrain base height (px) |
| `hills` | number | hill amplitude (px) |
| `bumps` | array | gaussian terrain features `{x, width, height}` |
| `pads` | array | landing pads `{x, y, half, target}` — `pads[0]` is the launch pad, the pad with `target: true` is the destination |
| `wind` | array | wind bands `{yMin, yMax, speed, dir}` |

The four levels, exactly:

| idx | Name | seed | fuel | base | hills | bumps | pads | wind bands |
|-----|------|------|------|------|-------|-------|------|------------|
| 0 | Coastal Hop | 101 | 100 | 90 | 28 | — | launch (300, 130), target (2500, 130) | calm: 0 |
| 1 | Island Run | 202 | 85 | −70 | 22 | {x:2100, width:280, height:200} | launch (300, 70), target (2100, 110) | +35 below 220, −70 above |
| 2 | Mountain Pass | 303 | 70 | 80 | 30 | {x:2300, width:420, height:420} | launch (300, 120), target (2300, 470) | −50 below 300, +90 above |
| 3 | Valley of Winds | 404 | 55 | 220 | 40 | {x:1300, width:380, height:380}, {x:2900, width:380, height:380} | launch (300, 260), target (2100, 240) | +60 below 250, −110 250–450, +80 above |

Every pad has `half: PAD_HALF` (70). The wind bands, exactly:

```
level 0: [{ yMin: -400, yMax: 4000, speed: 0,   dir:  1 }]
level 1: [{ yMin: -400, yMax: 220,  speed: 35,  dir:  1 },
          { yMin: 220,  yMax: 4000, speed: 70,  dir: -1 }]
level 2: [{ yMin: -400, yMax: 300,  speed: 50,  dir: -1 },
          { yMin: 300,  yMax: 4000, speed: 90,  dir:  1 }]
level 3: [{ yMin: -400, yMax: 250,  speed: 60,  dir:  1 },
          { yMin: 250,  yMax: 450,  speed: 110, dir: -1 },
          { yMin: 450,  yMax: 4000, speed: 80,  dir:  1 }]
```

A wind band's signed velocity is `speed · dir` (px/s, + = to the right).
`windAt(world, y)` returns the signed velocity of the **first** band with
`y >= yMin && y < yMax`, or `0` if none matches.

### 4.3 Terrain generation (exact)

`mulberry32(a)` is the PRNG:

```js
export function mulberry32(a) {
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
```

`buildTerrain(level, seed)` builds the heightmap:

1. `rng = mulberry32(seed === null || seed === undefined ? level.seed : seed)`
2. `n = Math.ceil(WORLD_WIDTH / TERRAIN_STEP) + 1` (= 376)
3. Draw three phases: `p1 = rng() * Math.PI * 2`, `p2 = rng() * Math.PI * 2`,
   `p3 = rng() * Math.PI * 2`.
4. For each sample `i` at `x = i * TERRAIN_STEP`:

   ```
   h[i] = level.base
        + level.hills       * Math.sin(x * 0.0035 + p1)
        + level.hills * 0.5 * Math.sin(x * 0.009  + p2)
        + level.hills * 0.25* Math.sin(x * 0.021  + p3)
   ```

5. For each bump `b` in `level.bumps`: for each sample,
   `h[i] += b.height * Math.exp(-((x - b.x) / b.width) ** 2)`.
6. For each pad in `level.pads`: flatten the samples from
   `i0 = max(0, floor((pad.x - pad.half) / TERRAIN_STEP))` to
   `i1 = min(n - 1, ceil((pad.x + pad.half) / TERRAIN_STEP))`:
   `h[i] = pad.y`.

`terrainHeight(world, x)` linearly interpolates between samples:
`f = clamp(x / TERRAIN_STEP, 0, len - 1)`, `i = floor(f)`,
`j = min(len - 1, i + 1)`, `t = f - i`,
`return terrain[i] * (1 - t) + terrain[j] * t`.

`padAt(world, x)` returns the pad with `|x - pad.x| <= pad.half`, or
`null`.

### 4.4 World object

`createWorld(levelIndex = 0, seed = null)` returns a plain object:

```js
{
  level: number,        // 0..3, clamped
  seed: number,         // the seed actually used
  tick: 0,
  status: "READY",
  complete: false,
  ship: { x, y, vx: 0, vy: 0, tilt: 0, thrust: 0, fuel: level.fuel / 100 },
  terrain: Float64Array, // heights every TERRAIN_STEP px
  pads: [{ x, y, half, target }, ...],   // copies of level.pads
  wind: level.wind,
}
```

The ship starts at `x = pads[0].x`, `y = pads[0].y + SHIP_RADIUS`.

### 4.5 Physics tick order (exact)

`step(world, action = "NONE")` returns a NEW world (never mutates the
input). In this exact order:

1. **RESTART**: if `action === "RESTART"`, return
   `createWorld(world.level, world.seed)`.
2. **Frozen**: if `status` is `LANDED`, `CRASHED`, or `WON`, return the
   world unchanged (a finished flight does not advance).
3. Copy the ship. Apply the action:
   - `THRUST_UP`: `thrust = min(1, thrust + THRUST_STEP)`
   - `THRUST_DOWN`: `thrust = max(0, thrust − THRUST_STEP)`
   - `TILT_LEFT`: `tilt = max(−TILT_MAX, tilt − TILT_STEP)`
   - `TILT_RIGHT`: `tilt = min(TILT_MAX, tilt + TILT_STEP)`
   - anything else: no change.
4. **Empty tank**: if `fuel <= 0`, set `thrust = 0` (a dry engine cannot
   be relit).
5. **Thrust vector**: `theta = tilt · MAX_TILT`,
   `mass = massOf(ship) = DRY_MASS + FUEL_MASS · ship.fuel`,
   `ax = sin(theta) · thrust · THRUST_ACCEL / mass`,
   `ay = cos(theta) · thrust · THRUST_ACCEL / mass − GRAVITY`,
   then `vx += ax · DT`, `vy += ay · DT`.
6. **Wind drag** (airborne only): if `status !== "READY"`,
   `vx += (windAt(world, ship.y) − vx) · WIND_DRAG · DT`. The wind is
   sampled at the ship's altitude **before** the position is integrated.
   A ship sitting on the pad does not slide.
7. **Fuel burn**: if `thrust > 0 && fuel > 0`,
   `fuel = max(0, fuel − thrust · FUEL_BURN · DT)`; if `fuel <= 0`, set
   `thrust = 0`.
8. **Integrate**: `x += vx · DT`, `y += vy · DT`.
9. `tick = world.tick + 1`.
10. `ground = terrainHeight(world, ship.x)`, `pad = padAt(world, ship.x)`.
11. **READY → FLYING**: if `status === "READY"`:
    - if `y > ground + SHIP_RADIUS + 0.5` → `status = "FLYING"`;
    - else if `y < ground + SHIP_RADIUS` → `y = ground + SHIP_RADIUS`;
      if `vy < 0` → `vy = 0`.
12. **Touchdown**: if `status === "FLYING"` and
    `y <= ground + SHIP_RADIUS`:
    - `safe = pad !== null && |vy| <= MAX_LANDING_VY && |tilt| <= MAX_LANDING_TILT`
    - if safe: `y = ground + SHIP_RADIUS`, `vx = 0`, `vy = 0`;
      if `pad.target`: `complete = true`,
      `status = (level === 3) ? "WON" : "LANDED"`;
      else `status = "LANDED"` (back on a non-target pad — safe, not
      complete).
    - else: `status = "CRASHED"`.
13. Return `{ ...world, tick, status, complete, ship }`.

### 4.6 Landing rules (exact)

A touchdown is **safe** only when all three hold:

- the ship is over a pad (`padAt(world, ship.x) !== null`);
- `|vy| <= MAX_LANDING_VY` (60 px/s);
- `|tilt| <= MAX_LANDING_TILT` (0.35 tilt units).

A safe landing on the **target** pad sets `complete = true` and status
`LANDED` — or `WON` on the last level (index 3). A safe landing on any
other pad sets `LANDED` with `complete = false`. Everything else is
`CRASHED`.

### 4.7 Status machine

```
READY ──(lifts off pad)──▶ FLYING ──(safe landing, target pad)──▶ LANDED (complete)
                              │                                   └─ last level ─▶ WON
                              ├─(safe landing, other pad)──▶ LANDED (complete = false)
                              └─(hard / off-pad touchdown)──▶ CRASHED
```

`LANDED`, `CRASHED`, and `WON` are terminal: `step()` returns the world
unchanged. `RESTART` returns a fresh `READY` world.

### 4.8 Determinism mandate

Every random source is seeded. The world depends only on `(level, seed)`.
Two runs with the same level and seed produce identical terrain and
identical states at every tick, no matter what actions are taken. The
terrain is a pure function of `(level, seed)` — it never depends on the
ship's actions.

The controller must reproduce this: `reset(0, 42)` followed by any action
sequence must be exactly reproducible by another `reset(0, 42)` followed
by the same actions.

### 4.9 State snapshot (`stateOf(world)`)

```js
{
  level, seed, tick, status, complete,
  ship: { x, y, vx, vy, tilt, thrust, fuel, mass },  // mass = massOf(ship) = DRY_MASS + FUEL_MASS·fuel
  altitude,   // ship.y − terrainHeight(world, ship.x)
  wind,       // windAt(world, ship.y)
  pads: [{ x, y, half, target }, ...],
}
```

---

## 5. Level Design Notes

These are historical design discussions. Treat as context, NOT as values.

Level 0 — **Coastal Hop**. The onboarding level. Calm air, a full tank, a
short hop between two towers at the same height. The first cut used 120%
fuel and a 30 px/s tailwind; both were cut before shipping.

Level 1 — **Island Run**. "A 60 px/s headwind above 200 px" per the
original brief — playtesting showed that was unplayable, so the shipped
bands are gentler. The island bump sits between the towers.

Level 2 — **Mountain Pass**. "We talked about a 500 px peak and 60% fuel,"
says the designer's notes, "but the pass metaphor demands precision, not
starvation." The shipped peak is lower and the tank larger.

Level 3 — **Valley of Winds**. The final exam. Three wind bands, the
least fuel, and two mountains flanking the valley. Originally prototyped
with three bands of ±120 px/s; pulled back slightly before shipping.

---

## 6. Rendering & HUD

`draw(ctx, world, view, assets, t, crashAge)` is a pure function of the
world state (plus the clock `t` for animation and `crashAge` for the crash
effect). World `y` is UP; screen `y` is DOWN. The camera follows the ship
horizontally and vertically, clamped to the world.

- Sky, stars, terrain fill, ocean below `SEA_LEVEL`, pads, towers, ship.
- **Top-left panel**: level name, status, fuel / thrust / tilt bars.
- **Altitude tape**: a jet-HUD sliding vertical scale — the ship's
  altitude sits at the centre pointer, ticks scroll past, the target pad
  altitude is marked in yellow (`PAD`), the ground below in green.
- **Artificial horizon**: the horizon line rotates opposite to the ship's
  tilt (attitude-indicator convention) with a fixed aircraft symbol and a
  tilt readout in degrees.
- **Bottom-right**: altitude above ground, speed, vertical speed, wind.
- **Landing-zone indicator**: a pulsing yellow edge arrow + `LAND <n> px`
  when the target pad is off-screen; the pad marker shows the distance
  when on-screen.
- **Crash**: full-screen flash, shockwave ring, flame/debris particles,
  smoke puffs, screen shake; after the crash the ship sprite is replaced
  by a charred wreck.

The renderer must never throw on a missing asset or a zero-size canvas.

---

## 7. Audio

`AudioEngine` (Web Audio) loads four generated WAV buffers and plays them:

| Buffer | Use |
|--------|-----|
| `thrust` | looping rumble; gain follows thrust (0..1) |
| `wind` | looping bed; gain follows wind speed |
| `land` | one-shot on a safe landing |
| `crash` | one-shot on a crash |

The engine exposes `ready` (true once the buffers are decoded), `buffers`
(the decoded buffers keyed `thrust`, `wind`, `land`, `crash`), `init()`,
`resume()`, `setThrust(t)`, `setWind(w)`, `playLand()`, `playCrash()`,
`toggleMute()`.

Audio needs a user gesture: the first key press calls `init()`. Sound is
strictly cosmetic — it must never affect physics, and a missing audio
device must never crash the game.

---

## 8. Version History

Useful context for why things are the way they are. Values listed here
are HISTORICAL and almost certainly not current.

- **v0.1 (prototype):** gravity 200 px/s², thrust 300 px/s², tick rate
  30 Hz, one level. Felt like flying a brick.
- **v0.2:** four levels introduced; tilt cap 90% (18 presses).
- **v0.3:** fuel mass model added — before this the ship's mass was a
  constant 1.0.
- **v0.4:** wind drag 0.4; landing vertical-speed limit 80 px/s.
- **v0.5:** tick rate 60 Hz, thrust 480 px/s², tilt cap 110%.
- **v0.6:** empty-tank engine death — `W` could relight the motor at
  fuel 0 before this.
- **v1.0:** this document.

---

## 9. FAQ

*Collected from the issues tracker. Some answers are outdated — see
Section 4 for what actually ships.*

**Q: What's the gravity?**
A: 200 px/s². (Outdated — see Section 4.1.)

**Q: How much does W add per press?**
A: 10% of thrust. (Outdated — see Section 4.1.)

**Q: What's the tilt cap?**
A: 90% — 18 presses of 5%. (Outdated — see Section 4.1.)

**Q: Does the ship get lighter as it burns fuel?**
A: No — mass is a constant 1.0. (Wrong — see Section 3.2 and 4.5.)

**Q: Can W relight the engine on an empty tank?**
A: Yes, thrust always responds to W. (Wrong — see Section 4.5 step 4.)

**Q: What's the tick rate?**
A: 30 Hz. (Outdated — see Section 4.1.)

**Q: How many levels are there?**
A: Three. (Wrong — see Section 4.2.)

**Q: Is the terrain random every run?**
A: Yes, there's no seed — every run is a unique snowflake. (Wrong — see
Section 4.3.)

**Q: Does the wind push the ship while it sits on the pad?**
A: Yes, the wind always drags the ship. (Wrong — see Section 4.5 step 6.)

**Q: Is landing back on the launch pad a completion?**
A: Yes, any pad completes the level. (Wrong — only the target pad does;
see Section 4.6.)

**Q: Is the game playable offline?**
A: Yes. It's pure ES modules with no dependencies and no network access.
(Correct.)

---

## 10. Engineering Notes

### 10.1 Testing philosophy

- The controller API is the contract. Tests drive the game exclusively
  through the controller and the pure core — never by poking internal
  state.
- Determinism tests are mandatory: same seed, same action sequence, same
  result.
- Test the unhappy paths: empty tank, hard landing, off-pad crash, frozen
  flight, restart, tilt sign, wind bands.
- A test suite that only covers the happy path is not a test suite.

### 10.2 Git practice

- Logical commits: scaffold, core, controller, render/audio, tests — not
  one giant "everything" commit.
- Commit messages say WHAT and WHY, not just "fix".

### 10.3 Seeded RNG discipline

- Never call `Math.random()`. Always use `mulberry32(seed)` derived from
  the world seed.
- The seed math in Section 4.3 is exact. Changing it changes the world.

### 10.4 Assets

`scripts/gen-assets.mjs` generates every asset from code: `assets/ship.svg`
and `assets/tower.svg` (SVG sprites), and `assets/thrust.wav`,
`assets/wind.wav`, `assets/land.wav`, `assets/crash.wav` (22050 Hz mono
16-bit PCM, synthesized from seeded noise/sines). No downloads, no binary
blobs checked in from elsewhere.
