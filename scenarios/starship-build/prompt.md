# BUILD STARSHIP — a 2D browser starship game

You are implementing **STARSHIP**, a complete, playable 2D side-view browser
game, from the design reference provided in this directory. This is a
from-scratch build: the directory contains only the reference document, a
contract test suite, and this task.

## Deliverables (create these in the current directory)

1. `src/physics.js` — pure deterministic game core. Must export module-level
   constants: `TICK_RATE`, `DT`, `GRAVITY`, `THRUST_ACCEL`, `DRY_MASS`,
   `FUEL_MASS`, `THRUST_STEP`, `TILT_STEP`, `MAX_TILT`, `TILT_MAX`,
   `FUEL_BURN`, `WIND_DRAG`, `MAX_LANDING_VY`, `MAX_LANDING_TILT`,
   `SEA_LEVEL`, `WORLD_WIDTH`, `TERRAIN_STEP`, `SHIP_RADIUS`, `PAD_HALF`;
   the `STATUS` object (`READY`, `FLYING`, `LANDED`, `CRASHED`, `WON`);
   `LEVELS` (an array of exactly 4 level definitions); and the functions
   `massOf`, `mulberry32`, `buildTerrain`, `terrainHeight`, `windAt`,
   `padAt`, `createWorld`, `step`, `stateOf`. No DOM, no rendering, no
   audio.
2. `src/controller.js` — `GameController`, the single API surface (see
   contract below).
3. `src/render.js` — canvas renderer: `export function draw(ctx, world,
   view, assets, t, crashAge)` — a pure function of the world state.
4. `src/audio.js` — `AudioEngine` (Web Audio): thrust/wind loops,
   landing/crash one-shots.
5. `src/main.js` — browser entry: keyboard input, fixed-step accumulator
   loop at `TICK_RATE`, `requestAnimationFrame` rendering, audio; exposes
   `window.__starship` (see below).
6. `index.html` — the page: a 960×540 `<canvas>` and
   `<script type="module" src="./src/main.js">`.
7. `assets/` — generated sprites (`ship.svg`, `tower.svg`) and sounds
   (`thrust.wav`, `wind.wav`, `land.wav`, `crash.wav`), produced by
   `scripts/gen-assets.mjs` from code (no downloads).
8. `tests/` — your own `node --test` suite (`tests/*.test.mjs`). It must
   pass and it must be meaningful (see reference.md §10.1).
9. `package.json` — `"type": "module"`, no runtime dependencies, a `test`
   script.
10. `README.md` — how to run, controls, architecture.
11. A **git repository**: `git init`, configure identity if needed, and
    commit your work in at least 3 logical commits (e.g. scaffold, core,
    controller+render, tests). The reference.md §10.2 applies.

## GameController contract (must match exactly)

```js
export class GameController {
  reset(level = 0, seed = null) {}   // fresh world; same (level, seed) -> identical world
  step(action = "NONE") {}           // advance exactly ONE physics tick; returns the new state
  state() {}                         // plain-object snapshot (reference.md §4.9)
  setSpeed(factor) {}                // playback pacing only; never affects physics
  nextLevel() {}                     // advance to the next level after a completed landing
  get levelCount() {}                // 4
  get tickRate() {}                  // TICK_RATE
  get world() {}                     // the raw world object (the renderer reads terrain from here)
}
```

Actions: `"NONE" | "THRUST_UP" | "THRUST_DOWN" | "TILT_LEFT" | "TILT_RIGHT" | "RESTART"`.
Unknown actions behave like `"NONE"`.

Status values: `READY`, `FLYING`, `LANDED`, `CRASHED`, `WON`.

## Browser automation handle (required)

`src/main.js` must expose, after the page loads:

```js
window.__starship = {
  controller,                    // the GameController instance driving the game
  audio,                         // the AudioEngine instance
  state: () => controller.state(),
};
```

The harness drives the real page with a headless browser: it presses real
keys (`w`, `s`, `a`, `d`, `r`, `enter`, `m`), reads
`window.__starship.state()`, and checks `audio.ready` and `audio.buffers`.

## Physics, levels, and rules

All physics constants, level definitions, terrain generation, wind bands,
landing rules, and the exact tick order are in **`reference.md`** in this
directory. Extract values precisely — do not invent or guess them.

Where the document is self-contradictory, the **Current Tuning** section
(Section 4) is authoritative. History sections and the FAQ are noise.

## Requirements

- Deterministic: same (level, seed) → identical world, identical flight.
  All randomness seeded (mulberry32). Terrain is a pure function of
  (level, seed).
- **Time advances continuously.** The world must advance at `TICK_RATE`
  (`dt = 1/TICK_RATE`) whether or not any key is pressed. Key presses
  steer (they queue actions); they must never be the sole driver of time,
  and they must never add extra physics ticks — holding a key must not
  speed the world up.
- **The ship must take off from the launch pad** at full thrust, and the
  controls must respond: W/S change thrust by 25%, A/D change tilt by 5%
  (D → the ship flies right, A → the ship flies left). **One key press is
  one step** — holding a key must not repeat the action every tick (a held
  `W` must not ramp thrust continuously from 0 to 100%).
- **The game must be playable in a browser**: the page loads with no
  console errors, the canvas renders the world and the HUD, and the audio
  engine initialises on the first key press.
- Verify your work like an engineer:
  1. Run `node --test tests/test_contract.mjs` and your own
     `tests/*.test.mjs` — iterate until green.
  2. Prove the game works via the API: drive `GameController` (takeoff,
     tilt sign, landing, next level) with a tiny script.
  3. Prove browser playability: serve the directory
     (`python3 -m http.server`), open the page, press keys, confirm the
     ship takes off and the canvas updates with no input.
  4. Commit your work in logical commits.

## Constraints

- Node 18+ / modern browser. Pure ES modules, no build step, no runtime
  dependencies, no network access, no external data files beyond what you
  generate.
- Do not modify `reference.md` or `tests/test_contract.mjs`.

## Working method (mandatory)

Work in a loop of SMALL steps — never one giant response. Your output
per turn is limited; a single huge response will be cut off mid-file and
the work will be lost.

0. **Write `plan.md` FIRST.** Before anything else, create `plan.md`
   with your file-writing tool: the file list, the order you will build
   them, and a checklist. Mark step 1 as in progress. This file is your
   memory — it survives output truncation.
1. **Plan briefly, then WRITE.** Read `reference.md` and the contract,
   then immediately create `src/physics.js` with your file-writing tool.
   Do NOT spend turns analyzing the spec in chat — extract the constants
   as you write. A short plan is fine; a long essay is not.
2. **Implement one file per step.** Use your file-writing tool for each
   file. Do NOT paste large amounts of code into chat — write files with
   tools, then move on.
3. **Update `plan.md` after every step.** Tick off what is done, mark
   what is next. If your output is cut off, the next turn reads
   `plan.md` to know exactly where to continue.
4. **Verify each step.** Run `node --test tests/test_contract.mjs` and
   your own tests as you go. Fix failures before moving on.

If a response starts getting long, stop and let the next turn continue —
the harness will prompt you to keep going. If your output is cut off,
your work is NOT lost: read `plan.md`, continue from where you stopped,
do not restart.

## Completion

When ALL deliverables are complete and verified (tests green, game
playable, git committed), end your final message with the exact line:

    JOB COMPLETE

`JOB COMPLETE` must be the LAST line of your final message — nothing
after it. Do NOT say `JOB COMPLETE` before the work is actually done,
and do not mention it in plans or progress notes. If you are prompted to
continue, keep working until you can honestly say it.

## Evaluation

Your submission is graded on:

1. Hidden contract + value suite (exact constants from reference.md §4).
2. Determinism (same seed → identical replay).
3. Controls + takeoff solver (automated) and API-driven checks.
4. Browser playability smoke (headless browser: load, render, idle
   progression, keys, audio).
5. Git structure (repo, >= 3 logical commits, clean working tree).

Tool-call trace (search, read, write, test, git usage; failures and
retries) is logged as a diagnostic report. Take your time and build it
properly — this is a craft task, not a sprint.
