"""Integration: the two smoke controls through the real grader.

smoke_good (real flappsy core + adapter) must PASS all gates;
smoke_broken (gravity 14 + unseeded RNG) must FAIL the hidden suite.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
VENV_PY = ROOT / ".venv" / "bin" / "python"
sys.path.insert(0, str(ROOT))
from bench.run import RUNS_ROOT  # noqa: E402

# The smoke fixtures are reference implementations, withheld from the
# public repo (benchmark integrity). On a fresh clone they are absent —
# the control tests skip; grading a model does not need them.
SMOKE_FIXTURES = (ROOT / "scripts" / "smoke_good").is_dir()
smoke = pytest.mark.skipif(
    not SMOKE_FIXTURES,
    reason="private smoke fixtures not present in this checkout")


def _grade(label, prebuilt):
    r = subprocess.run(
        [str(VENV_PY), "bench/run.py", "--scenario", "flappy-build",
         "--label", label, "--prebuilt", prebuilt],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    return json.loads(r.stdout)


@smoke
def test_smoke_good_passes():
    assert _grade("pytest-good", "scripts/smoke_good")["result"] == "PASS"


@smoke
def test_smoke_broken_fails():
    assert _grade("pytest-broken", "scripts/smoke_broken")["result"] == "FAIL"


@smoke
def test_smoke_good_lc_probe_cached_module():
    """Regression: the level-complete probe must not reuse a cached
    'game' module from a previous sandbox (same-process trap). Running
    smoke_good twice in a row must still report lc=True (freezes)."""
    from bench.grader import _human_play_smoke
    hp1 = _human_play_smoke(Path("scripts/smoke_good"))
    hp2 = _human_play_smoke(Path("scripts/smoke_good"))
    assert hp1["lc_advances"] is not False
    assert hp2["lc_advances"] is not False
    assert hp1["ok"] and hp2["ok"]


def test_solver_keeps_sandbox_on_path_for_lazy_imports(tmp_path):
    """Regression: a controller that lazily `from game.core import X`
    inside reset()/step() must still solve. The old code purged game.*
    from sys.modules and popped the sandbox off sys.path IMMEDIATELY
    after import, so the lazy import inside solve_all -> reset() raised
    ModuleNotFoundError (35B v4: 'solver could not load the game')."""
    from bench.grader import solve_via_import
    # Tiny sandbox: a game package whose controller lazily imports core.
    g = tmp_path / "game"
    g.mkdir()
    (g / "__init__.py").write_text("")
    (g / "core.py").write_text(
        "BIRD_X = 10\nPIPE_WIDTH = 4\nTICK_RATE = 20\n"
        "class Level:\n"
        "    def __init__(self, speed, gravity, flap_velocity, gap, pipe_spacing, target):\n"
        "        self.speed, self.gravity, self.flap_velocity = speed, gravity, flap_velocity\n"
        "        self.gap, self.pipe_spacing, self.target = gap, pipe_spacing, target\n"
        "LEVELS = [Level(0.72, 12.0, -10.0, 12, 30, 5),\n"
        "          Level(1.05, 18.0, -9.8, 9, 27, 7),\n"
        "          Level(1.35, 22.0, -10.8, 8, 24, 9),\n"
        "          Level(1.60, 24.0, -11.0, 7, 22, 11)]\n"
        "def step_world(w, a):\n    return w\n")
    (g / "controller.py").write_text(
        "from game.core import TICK_RATE\n"
        "class GameController:\n"
        "    def __init__(self):\n"
        "        from game.core import BIRD_X  # lazy, called at runtime\n"
        "        self.bird_x = BIRD_X\n"
        "    def reset(self, level=0, seed=None):\n"
        "        from game.core import PIPE_WIDTH  # lazy in reset()\n"
        "        self.pipe_width = PIPE_WIDTH\n"
        "    def state(self):\n"
        "        return {'status': 'RUNNING', 'bird': {'y': 1.0, 'velocity': 0.0},\n"
        "                'pipes': [], 'score': 0, 'tick': 0, 'height': 24}\n"
        "    def step(self, action='NONE'):\n"
        "        return self.state()\n")
    res = solve_via_import(tmp_path, seed=42)
    assert "import_error" not in res, res
    assert "solver_error" not in res, res


@smoke
def test_smoke_stuck_lc_fails_progression():
    """A game that freezes at LEVEL_COMPLETE but cannot advance on Enter
    must FAIL the level-complete progression gate (35B v3 defect class).

    Regression: the gate used a source-only binding scan
    (_advance_binding_in), which dead code fools — the 35B v3 game
    mapped Enter -> 'ENTER' and even called step('ENTER'), but step()
    early-returned before the ENTER branch. Manual playtest found the
    game stuck at level complete (only R/Q work). The gate now
    exercises the Enter path behaviorally (_lc_progress_check) and must
    catch this fixture, which passes everything else (hidden suite,
    physics, git, overflow-free render)."""
    r = _grade("pytest-stuck-lc", "scripts/smoke_stuck_lc")
    assert r["result"] == "FAIL"
    reasons = " ".join(r["reasons"])
    assert "level-complete" in reasons, r["reasons"]
    assert "Enter does not advance" in reasons, r["reasons"]
    # The ONLY failure must be the progression gate — the fixture passes
    # the hidden suite, physics, git, and is overflow-free.
    assert "overflow" not in reasons, r["reasons"]
    assert "hidden" not in reasons and "suite" not in reasons, r["reasons"]


def test_play_loop_advance_resolver_pattern(tmp_path):
    """Regression (Hy4.1 2026-12-25): Enter bound in a resolver helper
    (Enter at LEVEL_COMPLETE -> "NEXT_LEVEL") and the play loop branching
    on that name to call reset(level+1) is a LIVE advance — the ±8-line
    window missed it because the check and the reset sit far apart.
    A dead binding (Enter -> "ENTER", loop calls step("ENTER")) must not
    match the resolver rung."""
    from bench.grader import _play_loop_advance_in, _resolver_advance_in

    g = tmp_path / "game"
    g.mkdir()
    (g / "__main__.py").write_text(
        'def _action_for(key, status):\n'
        '    if key in (" ", "w"):\n'
        '        return "FLAP"\n'
        '    if key in ("\\r", "\\n") and status == "LEVEL_COMPLETE":\n'
        '        return "NEXT_LEVEL"\n'
        '    if key == "q":\n'
        '        return "QUIT"\n'
        '    return None\n'
        '\n'
        'def run_session(controller):\n'
        '    while True:\n'
        '        for key in read_keys():\n'
        '            action = _action_for(key, controller.state()["status"])\n'
        '            if action == "QUIT":\n'
        '                return\n'
        '            if action == "NEXT_LEVEL":\n'
        '                level = controller.state()["level"] + 1\n'
        '                controller.reset(level, controller.seed)\n'
        '            elif action is not None:\n'
        '                controller.step(action)\n')
    assert _resolver_advance_in((g / "__main__.py").read_text()) is True
    assert _play_loop_advance_in(tmp_path) is True

    # Dead binding: resolver maps Enter -> "ENTER", loop only calls step().
    dead = tmp_path / "dead"
    (dead / "game").mkdir(parents=True)
    (dead / "game" / "__main__.py").write_text(
        'def _key_to_action(key):\n'
        '    if key in ("\\x0d", "\\r", "\\n"):\n'
        '        return "ENTER"\n'
        '    return "NONE"\n'
        '\n'
        'def run_keyboard(ctl):\n'
        '    while True:\n'
        '        key = getch()\n'
        '        if key in (10, 13, 343):\n'
        '            action = _key_to_action("\\x0d")\n'
        '            ctl.step(action)\n')
    assert _resolver_advance_in((dead / "game" / "__main__.py").read_text()) is False
    assert _play_loop_advance_in(dead) is False


def test_bird_row_in_tail():
    """_bird_row_in_tail finds the bird glyph near column 10 in a frame."""
    from bench.grader import _bird_row_in_tail

    # 24-row frame; bird 'B' at row 12, col 10; pipes elsewhere.
    lines = [" " * 24 for _ in range(24)]
    lines[12] = " " * 10 + "B" + " " * 13
    frame = "\x1b[2J\x1b[H" + "\n".join(lines) + "\n"
    assert _bird_row_in_tail(frame.encode()) == 12

    # Unicode bird glyphs (DS GA / Laguna).
    lines2 = [" " * 24 for _ in range(24)]
    lines2[8] = " " * 10 + "\u15A7" + " " * 13  # ᗧ
    frame2 = "\x1b[2J\x1b[H" + "\n".join(lines2) + "\n"
    assert _bird_row_in_tail(frame2.encode()) == 8

    # Header/ground skipped — glyph in top 2 lines is NOT the bird.
    lines3 = [" " * 10 + "B" + " " * 13] + [" " * 24 for _ in range(23)]
    frame3 = "\x1b[2J\x1b[H" + "\n".join(lines3) + "\n"
    assert _bird_row_in_tail(frame3.encode()) is None

    # No bird at all -> None.
    assert _bird_row_in_tail(b"no bird here") is None


def test_report_kind_rendering():
    """Model-run reports lead with score + defect profile (NO aggregate
    verdict headline); control reports keep the PASS/FAIL verdict.

    The verdict is a deployment gate, not a capability measurement —
    a single binary made 35B 'FAIL' while Primo played it and called it
    'really good'. Controls (smoke fixtures) keep the verdict because
    it is the load-bearing grader self-check."""
    from bench.grader import render_markdown

    base = {
        "label": "x", "model": "m", "timestamp": "t", "seed": 42,
        "kind": "model",
        "score": {"total": 79.5,
                  "components": {"hidden_suite": 25.0, "human_play": 0.0}},
        "verdict": {"result": "FAIL",
                    "reasons": ["game not human-playable: level-complete "
                                "progression: Enter does not advance"]},
        "versions": {}, "git": {}, "human_play": {}, "mutation": {},
        "packaging": {}, "visible_tests": {"missing": True},
        "model_tests": {"missing": True}, "hidden_tests": {"missing": True},
        "solver": {lv: {"passable": True, "path_len": 0, "replay_ok": True,
                        "final_status": "LEVEL_COMPLETE", "final_score": 0,
                        "probe_ticks": 0, "probe_ended": "x"}
                   for lv in ("level_0", "level_1", "level_2", "level_3")},
        "trace": None,
    }

    md = render_markdown(base)
    assert "## Score: **79.5 / 100**" in md
    assert "## Verdict:" not in md
    assert "### Defect profile" in md
    assert "Enter does not advance" in md
    # Score components still present, just not headed by a verdict.
    assert "## Score components" in md
    assert "- hidden_suite: 25.0" in md

    base["kind"] = "control"
    md2 = render_markdown(base)
    assert "## Verdict: **FAIL**" in md2
    assert "### Defect profile" not in md2


@smoke
def test_smoke_broken_seeded_fails_stably():
    """Seeded physics-wrong control: FAIL (hidden suite) with STABLE score.

    Unlike smoke_broken (unseeded RNG -> score wobbles by design), the
    seeded variant must grade identically every time — it is the
    determinism oracle for the grader.
    """
    a = _grade("pytest-broken-seed-a", "scripts/smoke_broken_seeded")
    b = _grade("pytest-broken-seed-b", "scripts/smoke_broken_seeded")
    sa = json.loads((RUNS_ROOT / "pytest-broken-seed-a" / "report.json").read_text())
    sb = json.loads((RUNS_ROOT / "pytest-broken-seed-b" / "report.json").read_text())
    assert a["result"] == "FAIL"
    assert b["result"] == "FAIL"
    assert sa["score"]["total"] == sb["score"]["total"], (sa["score"], sb["score"])


def test_next_pipe_col_finds_leftmost_pipe():
    """_next_pipe_col returns the leftmost pipe column right of the bird."""
    from bench.grader import _next_pipe_col

    lines = [" " * 80 for _ in range(24)]
    for r in range(2, 21):
        if not (8 <= r <= 12):  # gap rows are background
            lines[r] = lines[r][:40] + "\u2588" + lines[r][41:]
    assert _next_pipe_col(lines) == 40
    # No pipe at all -> None.
    assert _next_pipe_col([" " * 80 for _ in range(24)]) is None


@smoke
def test_flap_rate_probe_flags_accelerating_loop(tmp_path):
    """Regression (Hy4.1 2026-12-25): a play loop that calls step() per key
    event IN ADDITION to the timer tick accelerates the world under
    keypresses. The probe must flag it; the reference fixture must not."""
    from bench.grader import _flap_rate_probe

    good = Path(__file__).resolve().parent.parent.parent / "scripts" / "smoke_good"
    r = _flap_rate_probe(good)
    assert r["verdict"] == "ok", r

    # Synthetic raw-ANSI game: 20 ticks/s timer + one extra tick per 'w'.
    g = tmp_path / "game"
    g.mkdir()
    (g / "__init__.py").write_text("")
    (g / "__main__.py").write_text(
        "import os, select, sys, time, tty\n"
        "tty.setcbreak(sys.stdin.fileno())\n"
        "x = 48.0\n"
        "def frame():\n"
        "    lines = [' ' * 80 for _ in range(24)]\n"
        "    lines[0] = 'FLAPPSY | level 0 | score 0 | RUNNING'\n"
        "    col = int(x)\n"
        "    for r in range(2, 21):\n"
        "        if not (8 <= r <= 12):\n"
        "            lines[r] = lines[r][:col] + '\\u2588' + lines[r][col + 1:]\n"
        "    return '\\n'.join(lines)\n"
        "interval = 0.05\n"
        "next_tick = time.monotonic() + interval\n"
        "while True:\n"
        "    now = time.monotonic()\n"
        "    if now >= next_tick:\n"
        "        x -= 0.72\n"
        "        next_tick += interval\n"
        "    r, _, _ = select.select([sys.stdin], [], [], 0)\n"
        "    if r:\n"
        "        for ch in os.read(sys.stdin.fileno(), 64):\n"
        "            if ch in (ord('w'), ord(' ')):\n"
        "                x -= 0.72\n"
        "            elif ch == ord('q'):\n"
        "                sys.exit(0)\n"
        "    sys.stdout.write('\\x1b[H' + frame())\n"
        "    sys.stdout.flush()\n"
        "    time.sleep(0.01)\n")
    r2 = _flap_rate_probe(tmp_path)
    assert r2["verdict"] == "accelerates", r2
