"""Tests for the JS/browser grading path (starship-build scenario).

Covers: scenario-kind dispatch, node --test TAP parsing, the JS solver,
the Playwright browser probe (good fixture + an accelerating-loop negative
control), the mutation panel anchors, packaging, the score rubric, and the
two smoke controls end-to-end through bench/run.py.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
VENV_PY = ROOT / ".venv" / "bin" / "python"
SCENARIO = ROOT / "scenarios" / "starship-build"
sys.path.insert(0, str(ROOT))

from bench.run import RUNS_ROOT, _scenario_kind  # noqa: E402
from bench import grader_js  # noqa: E402

SMOKE_GOOD = ROOT / "scripts" / "smoke_starship_good"
SMOKE_BROKEN = ROOT / "scripts" / "smoke_starship_broken"
SMOKE_FIXTURES = SMOKE_GOOD.is_dir() and SMOKE_BROKEN.is_dir()
smoke = pytest.mark.skipif(
    not SMOKE_FIXTURES,
    reason="private starship smoke fixtures not present in this checkout")


def _grade(label, prebuilt):
    r = subprocess.run(
        [str(VENV_PY), "bench/run.py", "--scenario", "starship-build",
         "--label", label, "--prebuilt", prebuilt],
        cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


def _copy_sandbox(dst: Path) -> Path:
    shutil.copytree(SMOKE_GOOD, dst, ignore=shutil.ignore_patterns(".git"))
    return dst


# --- scenario dispatch -------------------------------------------------------

def test_scenario_kind_dispatch():
    assert _scenario_kind(SCENARIO) == "js-browser"
    assert _scenario_kind(ROOT / "scenarios" / "flappy-build") == "python-terminal"


def test_scenario_files_present():
    for rel in ("scenario.json", "prompt.md", "fixture/reference.md",
                "fixture/tests/test_contract.mjs", "hidden/test_hidden.mjs"):
        assert (SCENARIO / rel).is_file(), f"missing scenario file {rel}"


# --- node --test TAP parsing -------------------------------------------------

@smoke
def test_node_test_parses_tap_hidden_suite():
    res = grader_js._node_test(SMOKE_GOOD, SCENARIO / "hidden" / "test_hidden.mjs")
    assert res["passed"] == 29, res
    assert res["failed"] == 0, res
    assert res["exit"] == 0


@smoke
def test_node_test_parses_tap_contract_suite():
    res = grader_js._node_test(SMOKE_GOOD, SCENARIO / "fixture" / "tests" / "test_contract.mjs")
    assert res["passed"] == 13, res
    assert res["failed"] == 0, res


@smoke
def test_node_test_reports_failures_on_broken_fixture():
    res = grader_js._node_test(SMOKE_BROKEN, SCENARIO / "hidden" / "test_hidden.mjs")
    assert res["failed"] > 0, res
    assert res["passed"] > 0, res


# --- solver ------------------------------------------------------------------

@smoke
def test_js_solver_good_fixture_all_checks():
    res = grader_js._js_solver(SMOKE_GOOD)
    assert not res.get("import_error"), res
    assert res["checks"] == {
        "thrust_steps": True, "tilt_steps": True, "tilt_sign": True,
        "restart": True, "takeoff": True, "determinism": True,
    }, res


@smoke
def test_js_solver_flags_broken_tilt_sign():
    res = grader_js._js_solver(SMOKE_BROKEN)
    assert res["checks"]["tilt_sign"] is False, res
    assert res["checks"]["takeoff"] is True, res


def test_js_solver_reports_import_error(tmp_path):
    res = grader_js._js_solver(tmp_path)
    assert res.get("import_error"), res


# --- mutation panel ----------------------------------------------------------

def test_js_mutant_panel_anchors_match_reference_core():
    src = (SMOKE_GOOD / "src" / "physics.js").read_text() if SMOKE_FIXTURES else None
    if src is None:
        pytest.skip("smoke fixture absent")
    import re
    for m in grader_js.JS_MUTANT_PANEL:
        hit = re.search(m["find"], src)
        assert hit, f"mutant {m['name']} anchor not found in reference core"
        mutated = src[:hit.start()] + hit.expand(m["repl"]) + src[hit.end():]
        assert mutated != src, f"mutant {m['name']} did not change the source"


@smoke
def test_js_mutation_good_fixture_kills_most_mutants():
    res = grader_js._js_mutation(SMOKE_GOOD)
    assert res["applicable"] is True, res
    assert res["applicable_mutants"] == 5, res
    assert res["kills"] >= 4, res
    assert res["kills_by_mutant"]["gravity"] == "killed", res


# --- packaging ---------------------------------------------------------------

@smoke
def test_js_packaging_good_fixture_full_score():
    res = grader_js._js_packaging(SMOKE_GOOD)
    assert res["score"] == 7.0, res
    assert res["detail"]["import"] is True, res


@smoke
def test_js_packaging_missing_package_json(tmp_path):
    sb = _copy_sandbox(tmp_path / "sb")
    (sb / "package.json").unlink()
    res = grader_js._js_packaging(sb)
    assert res["score"] < 7.0, res
    assert "error" in res["detail"], res


# --- browser probe -----------------------------------------------------------

@smoke
def test_browser_probe_good_fixture_ok():
    res = grader_js._js_browser_probe(SMOKE_GOOD)
    assert res["ok"] is True, res
    assert res["checks"]["takeoff"] is True, res
    assert res["flap_rate"]["verdict"] == "ok", res


@smoke
def test_browser_probe_flags_accelerating_loop(tmp_path):
    """A play loop that calls controller.step() per key event IN ADDITION to
    the timer tick accelerates the world under keypresses. The probe must
    flag it; the reference fixture must not."""
    sb = _copy_sandbox(tmp_path / "accel")
    main = sb / "src" / "main.js"
    src = main.read_text()
    old = "    queue.push(KEY_ACTIONS[k]);"
    assert src.count(old) == 1
    main.write_text(src.replace(old, old + "\n    controller.step(KEY_ACTIONS[k]);"))
    res = grader_js._js_browser_probe(sb)
    assert res["flap_rate"]["verdict"] == "accelerates", res["flap_rate"]


@smoke
def test_browser_probe_flags_held_key_thrust_ramp(tmp_path):
    """A play loop that repeats the held key's action every tick turns the
    discrete 25% thrust step into a continuous ramp (Hy4.1 2026-12-25:
    nextAction() returned KEY_ACTIONS[held] every tick — a 150 ms press
    saturated thrust to 1.0). The probe must flag it; the reference fixture
    must not."""
    sb = _copy_sandbox(tmp_path / "ramp")
    main = sb / "src" / "main.js"
    src = main.read_text()
    old = "let queue = [];"
    assert src.count(old) == 1
    src = src.replace(old, "let queue = [];\nlet heldKey = null;")
    old2 = "    queue.push(KEY_ACTIONS[k]);"
    assert src.count(old2) == 1
    src = src.replace(old2, old2 + "\n    heldKey = k;")
    old3 = 'window.addEventListener("keydown", onKey);'
    assert src.count(old3) == 1
    src = src.replace(old3, old3 + '\nwindow.addEventListener("keyup", (e) => {'
                      ' if ((e.key || "").toLowerCase() === heldKey) heldKey = null; });')
    old4 = '    const action = queue.shift() || "NONE";'
    assert src.count(old4) == 1
    src = src.replace(old4, '    const action = queue.shift() || (heldKey ? KEY_ACTIONS[heldKey] : "NONE");')
    main.write_text(src)
    res = grader_js._js_browser_probe(sb)
    assert res["checks"]["thrust_step"] is False, res["detail"].get("thrust_step")
    assert res["ok"] is False, res["checks"]


@smoke
def test_browser_probe_flags_broken_tilt_sign():
    res = grader_js._js_browser_probe(SMOKE_BROKEN)
    assert res["ok"] is False, res
    assert res["checks"]["tilt_sign"] is False, res


# --- score rubric ------------------------------------------------------------

def _perfect_report():
    return {
        "hidden_tests": {"passed": 29, "failed": 0, "errors": 0},
        "solver": {"checks": {"thrust_steps": True, "tilt_steps": True,
                              "tilt_sign": True, "restart": True,
                              "takeoff": True, "determinism": True}},
        "model_tests": {"passed": 20, "failed": 0, "errors": 0},
        "mutation": {"sensitivity": 1.0},
        "visible_tests": {"passed": 13, "failed": 0, "errors": 0},
        "git": {"init": True, "commits": 3, "dirty": [],
                "messages": ["scaffold the project", "core game logic",
                             "tests and tooling"]},
        "human_play": {"ok": True},
        "flap_rate": {"verdict": "ok"},
        "packaging": {"score": 7.0},
    }


def test_js_score_weights_sum_to_100_when_perfect():
    sc = grader_js.compute_score_js(_perfect_report())
    assert sc["total"] == 100.0, sc
    assert sc["components"]["human_play"] == 25.0
    assert sc["components"]["flap_rate"] == 5.0
    assert sc["components"]["packaging"] == 2.0


def test_js_score_hidden_proportional():
    rep = _perfect_report()
    rep["hidden_tests"] = {"passed": 6, "failed": 2, "errors": 0}
    sc = grader_js.compute_score_js(rep)
    assert sc["components"]["hidden_suite"] == 18.75  # 6/8 * 25


def test_js_score_solver_split():
    rep = _perfect_report()
    rep["solver"]["checks"]["tilt_sign"] = False
    rep["solver"]["checks"]["takeoff"] = False
    sc = grader_js.compute_score_js(rep)
    assert sc["components"]["passability"] == 9.0   # 3/4 * 12
    assert sc["components"]["replay"] == 4.0        # 1/2 * 8


def test_js_score_flap_rate_accelerates_zeroes_component():
    rep = _perfect_report()
    rep["flap_rate"] = {"verdict": "accelerates"}
    sc = grader_js.compute_score_js(rep)
    assert sc["components"]["flap_rate"] == 0.0
    assert sc["total"] == 95.0


def test_js_score_mutation_fixed_panel():
    rep = _perfect_report()
    rep["mutation"] = {"sensitivity": 0.5}
    sc = grader_js.compute_score_js(rep)
    assert sc["components"]["mutation"] == 2.5


def test_js_verdict_model_playability_only():
    from bench.grader import _verdict_from_reasons
    res, gate = _verdict_from_reasons(["no git repository"], "model")
    assert res == "PASS" and gate == []
    res, _ = _verdict_from_reasons(
        ["hidden suite not green (passed=23, failed=6, errors=0)"], "model")
    assert res == "PASS"
    res, gate = _verdict_from_reasons(
        ["no git repository",
         "game not human-playable: D does not fly the ship right"], "model")
    assert res == "FAIL" and len(gate) == 1
    res, _ = _verdict_from_reasons(["no git repository"], "control")
    assert res == "FAIL"


def test_js_report_kind_rendering():
    rep = {
        "label": "x", "model": "m", "timestamp": "t", "seed": 42,
        "kind": "model", "scenario": "starship-build",
        "score": {"total": 79.5,
                  "components": {"hidden_suite": 25.0, "human_play": 0.0}},
        "verdict": {"result": "FAIL",
                    "reasons": ["game not human-playable: D does not fly the ship right"]},
        "versions": {}, "git": {}, "human_play": {"ok": False, "checks": {}},
        "mutation": {}, "packaging": {}, "visible_tests": {"missing": True},
        "model_tests": {"missing": True}, "hidden_tests": {"missing": True},
        "solver": {"checks": {"takeoff": True}, "detail": {}},
        "flap_rate": {"verdict": "ok", "detail": "x"},
        "trace": None,
    }
    md = grader_js.render_markdown_js(rep)
    assert "## Score: **79.5 / 100**" in md
    assert "## Verdict:" not in md
    assert "### Defect profile" in md
    assert "D does not fly the ship right" in md
    rep["kind"] = "control"
    md2 = grader_js.render_markdown_js(rep)
    assert "## Verdict: **FAIL**" in md2
    assert "### Defect profile" not in md2


# --- end-to-end controls -----------------------------------------------------

@smoke
def test_starship_smoke_good_passes():
    assert _grade("js-smoke-good", "scripts/smoke_starship_good")["result"] == "PASS"


@smoke
def test_starship_smoke_broken_fails():
    r = _grade("js-smoke-broken", "scripts/smoke_starship_broken")
    assert r["result"] == "FAIL"
    reasons = " ".join(r["reasons"])
    assert "hidden suite not green" in reasons, r["reasons"]
    assert "tilt_sign" in reasons, r["reasons"]


@smoke
def test_starship_smoke_broken_score_is_stable():
    a = _grade("js-smoke-broken-a", "scripts/smoke_starship_broken")
    b = _grade("js-smoke-broken-b", "scripts/smoke_starship_broken")
    ra = json.loads((RUNS_ROOT / "js-smoke-broken-a" / "report.json").read_text())
    rb = json.loads((RUNS_ROOT / "js-smoke-broken-b" / "report.json").read_text())
    assert a["result"] == b["result"] == "FAIL"
    assert ra["score"]["total"] == rb["score"]["total"], (ra["score"], rb["score"])
