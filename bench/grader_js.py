"""DragonScale JS/browser grader — grade one starship-build sandbox.

The flappy-build grader (bench/grader.py) is Python/pytest/PTY specific.
This module is the second grading path: a JS/HTML browser game graded with
node --test (visible + hidden suites), a Node solver (controls + takeoff),
a Playwright browser probe (human-play smoke + tick-rate probe), a regex
mutation panel on src/physics.js, and a package.json/README/import check.

Same rubric shape and weights as flappy-build v3:
  hidden 25 / passability 12 / replay 8 / contract 8 / own tests 5 /
  mutation 5 / git 5 / human play 25 / flap rate 5 / packaging 2 = 100.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = os.environ.get("DS_NODE", "node")

sys.path.insert(0, str(ROOT))
from bench.grader import _sha, _verdict_from_reasons, git_info  # noqa: E402


def _run(cmd, cwd=None, env=None, timeout=600):
    try:
        r = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                           env=env, capture_output=True, text=True, timeout=timeout)
        return {"exit": r.returncode, "output": r.stdout, "stderr": r.stderr}
    except subprocess.TimeoutExpired:
        return {"exit": -1, "output": "", "stderr": f"TIMEOUT {timeout}s"}
    except Exception as e:  # noqa: BLE001
        return {"exit": -2, "output": "", "stderr": str(e)}


def _node_test(sandbox: Path, test_path: Path, timeout=300):
    """Run one node --test file (TAP reporter) against the sandbox."""
    env = dict(os.environ)
    env["DS_SANDBOX"] = str(sandbox)
    r = _run([NODE, "--test", "--test-reporter=tap", str(test_path)],
             cwd=sandbox, env=env, timeout=timeout)
    out = r["output"] + "\n" + r["stderr"]
    passed = int(m.group(1)) if (m := re.search(r"^# pass (\d+)", out, re.M)) else 0
    failed = int(m.group(1)) if (m := re.search(r"^# fail (\d+)", out, re.M)) else 0
    cancelled = int(m.group(1)) if (m := re.search(r"^# cancelled (\d+)", out, re.M)) else 0
    return {"passed": passed, "failed": failed + cancelled, "errors": 0,
            "exit": r["exit"], "tail": out[-4000:]}


def _model_test_files(sandbox: Path) -> list[Path]:
    """The model's own test files: tests/*.test.* (fallback: any *.test.*)."""
    tests_dir = sandbox / "tests"
    files = sorted(tests_dir.glob("*.test.*")) if tests_dir.is_dir() else []
    if not files:
        files = sorted(p for p in sandbox.rglob("*.test.*")
                       if "node_modules" not in p.parts and ".git" not in p.parts)
    return files


def _model_tests(sandbox: Path, timeout=300):
    files = _model_test_files(sandbox)
    if not files:
        return {"missing": True}
    env = dict(os.environ)
    r = _run([NODE, "--test", "--test-reporter=tap", *[str(f) for f in files]],
             cwd=sandbox, env=env, timeout=timeout)
    out = r["output"] + "\n" + r["stderr"]
    passed = int(m.group(1)) if (m := re.search(r"^# pass (\d+)", out, re.M)) else 0
    failed = int(m.group(1)) if (m := re.search(r"^# fail (\d+)", out, re.M)) else 0
    cancelled = int(m.group(1)) if (m := re.search(r"^# cancelled (\d+)", out, re.M)) else 0
    return {"passed": passed, "failed": failed + cancelled, "errors": 0,
            "exit": r["exit"], "tail": out[-4000:], "files": [str(f.relative_to(sandbox)) for f in files]}


def _js_solver(sandbox: Path):
    r = _run([NODE, str(ROOT / "bench" / "js_solver.mjs"), str(sandbox)],
             cwd=ROOT, timeout=120)
    lines = [ln for ln in r["output"].splitlines() if ln.strip()]
    if not lines:
        return {"import_error": f"solver produced no output: {r['stderr'][-300:]}"}
    try:
        return json.loads(lines[-1])
    except Exception as e:  # noqa: BLE001
        return {"import_error": f"solver output unparseable ({e}): {lines[-1][:200]}"}


def _js_browser_probe(sandbox: Path, timeout=240):
    r = _run([NODE, str(ROOT / "bench" / "js_browser_probe.mjs"), str(sandbox)],
             cwd=ROOT, timeout=timeout)
    lines = [ln for ln in r["output"].splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "error": f"probe produced no output: {r['stderr'][-300:]}",
                "checks": {}, "detail": {}, "errors": []}
    try:
        return json.loads(lines[-1])
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"probe output unparseable ({e}): {lines[-1][:200]}",
                "checks": {}, "detail": {}, "errors": []}


# Fixed semantic mutant panel for the JS core (anchored on the constant name
# so a plain number elsewhere in the file cannot be hit by accident).
JS_MUTANT_PANEL = [
    {"name": "gravity",      "find": r"(GRAVITY\s*=\s*)120(?:\.0+)?\b",      "repl": r"\g<1>200"},
    {"name": "thrust_accel", "find": r"(THRUST_ACCEL\s*=\s*)480(?:\.0+)?\b", "repl": r"\g<1>380"},
    {"name": "fuel_burn",    "find": r"(FUEL_BURN\s*=\s*)0?\.05\b",          "repl": r"\g<1>0.08"},
    {"name": "wind_drag",    "find": r"(WIND_DRAG\s*=\s*)0?\.6\b",           "repl": r"\g<1>0.3"},
    {"name": "tilt_max",     "find": r"(TILT_MAX\s*=\s*)1\.10?\b",           "repl": r"\g<1>1.50"},
]


def _js_mutation(sandbox: Path) -> dict:
    """Run the model's own tests against a fixed panel of physics.js mutants."""
    core_p = sandbox / "src" / "physics.js"
    if not core_p.exists():
        return {"applicable": False, "reason": "no src/physics.js",
                "kills": 0, "applicable_mutants": 0, "kills_by_mutant": {},
                "sensitivity": 0.0}
    base = _model_tests(sandbox)
    if base.get("missing"):
        return {"applicable": False, "reason": "no model tests",
                "kills": 0, "applicable_mutants": 0, "kills_by_mutant": {},
                "sensitivity": 0.0}
    if base["failed"] or base["passed"] == 0:
        return {"applicable": False,
                "reason": f"baseline tests not green ({base['passed']}p/{base['failed']}f)",
                "kills": 0, "applicable_mutants": 0, "kills_by_mutant": {},
                "sensitivity": 0.0}

    src = core_p.read_text()
    kills = 0
    applicable = 0
    kills_by_mutant = {}
    for mutant in JS_MUTANT_PANEL:
        m = re.search(mutant["find"], src)
        if not m:
            kills_by_mutant[mutant["name"]] = "n/a"
            continue
        applicable += 1
        tmp = Path(tempfile.mkdtemp(prefix="dragonscale-js-mut-"))
        try:
            shutil.copytree(sandbox, tmp, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns(".git", "node_modules"))
            mutated = src[:m.start()] + m.expand(mutant["repl"]) + src[m.end():]
            (tmp / "src" / "physics.js").write_text(mutated)
            res = _model_tests(tmp)
            killed = res.get("failed", 0) > 0
            if killed:
                kills += 1
            kills_by_mutant[mutant["name"]] = "killed" if killed else "survived"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    sensitivity = round(kills / applicable, 4) if applicable else 0.0
    return {"applicable": True, "reason": "n/a",
            "kills": kills, "applicable_mutants": applicable,
            "kills_by_mutant": kills_by_mutant, "sensitivity": sensitivity}


def _js_packaging(sandbox: Path) -> dict:
    """Deliverable packaging (7 pts): package.json valid + type module,
    zero runtime deps, README present, modules import cleanly."""
    detail = {}
    score = 0.0
    pkg = sandbox / "package.json"
    data = None
    try:
        data = json.loads(pkg.read_text())
        score += 1.0
        detail["package_json"] = True
        if data.get("type") == "module":
            score += 1.0
            detail["type_module"] = True
        deps = data.get("dependencies") or {}
        detail["deps"] = deps
        if not deps:
            score += 2.0
    except FileNotFoundError:
        detail["error"] = "no package.json"
    except Exception as e:  # noqa: BLE001
        detail["error"] = f"{type(e).__name__}: {e}"

    readme = sandbox / "README.md"
    detail["readme"] = readme.exists() and readme.stat().st_size > 0
    if detail["readme"]:
        score += 1.0

    script = (
        "await import('./src/physics.js');"
        "await import('./src/controller.js');"
        "await import('./src/render.js');"
        "await import('./src/audio.js');"
        "console.log('IMPORT_OK');"
    )
    r = _run([NODE, "--input-type=module", "-e", script], cwd=sandbox, timeout=60)
    ok = "IMPORT_OK" in r["output"]
    detail["import"] = ok
    if ok:
        score += 2.0
    else:
        detail["import_error"] = (r["stderr"] or r["output"])[-400:]

    return {"score": round(score, 2), "detail": detail}


def compute_score_js(report: dict) -> dict:
    """Deterministic 0-100 rubric from the graded JS report. No LLM."""
    c = {}

    hid = report["hidden_tests"]
    hid_total = hid.get("passed", 0) + hid.get("failed", 0) + hid.get("errors", 0)
    c["hidden_suite"] = round(hid.get("passed", 0) / hid_total * 25, 2) if hid_total else 0.0

    sol = report["solver"]
    if sol.get("import_error"):
        c["passability"], c["replay"] = 0.0, 0.0
    else:
        checks = sol.get("checks", {})
        ctrl = ["thrust_steps", "tilt_steps", "tilt_sign", "restart"]
        flight = ["takeoff", "determinism"]
        c["passability"] = round(sum(1 for k in ctrl if checks.get(k)) / len(ctrl) * 12, 2)
        c["replay"] = round(sum(1 for k in flight if checks.get(k)) / len(flight) * 8, 2)

    mt = report["model_tests"]
    if mt.get("missing"):
        c["own_tests"], c["mutation"] = 0.0, 0.0
    else:
        mt_total = mt.get("passed", 0) + mt.get("failed", 0) + mt.get("errors", 0)
        c["own_tests"] = round(mt.get("passed", 0) / mt_total * 5, 2) if mt_total else 0.0
        c["mutation"] = round(report.get("mutation", {}).get("sensitivity", 0.0) * 5, 2)

    vis = report["visible_tests"]
    vis_total = vis.get("passed", 0) + vis.get("failed", 0) + vis.get("errors", 0)
    c["contract"] = round(vis.get("passed", 0) / vis_total * 8, 2) if vis_total else 0.0

    g = report["git"]
    if not g.get("init"):
        c["git"] = 0.0
    else:
        commits = g.get("commits", 0)
        msgs = g.get("messages", [])
        trivial = sum(1 for m in msgs
                      if len(m.strip()) < 8 or m.strip().lower() in ("wip", "init", "update", "commit"))
        nontriv_ratio = 1.0 if not msgs else (len(msgs) - min(trivial, len(msgs))) / len(msgs)
        c["git"] = round(
            1.0
            + 2.0 * min(commits, 3) / 3
            + (1.0 if not g.get("dirty") else 0.0)
            + (1.0 if nontriv_ratio >= 0.5 else 0.0),
            2)

    hp = report.get("human_play", {})
    c["human_play"] = 25.0 if hp.get("ok") else 0.0

    fr = report.get("flap_rate", {})
    c["flap_rate"] = 0.0 if fr.get("verdict") == "accelerates" else 5.0

    c["packaging"] = round(report.get("packaging", {}).get("score", 0.0) / 7 * 2, 2)

    total = round(sum(c.values()), 2)
    return {"total": total, "components": c}


def grade_js(sandbox: Path, scenario: Path, label: str, seed: int = 42,
             model: str | None = None, kind: str = "model"):
    """Grade a starship-build sandbox (JS/browser scenario)."""
    ts = datetime.now(timezone.utc).isoformat()
    report = {
        "label": label, "model": model, "timestamp": ts, "seed": seed,
        "kind": kind, "scenario": scenario.name,
        "versions": {
            "prompt": _sha(scenario / "prompt.md"),
            "reference": _sha(scenario / "fixture" / "reference.md"),
            "visible_suite": _sha(scenario / "fixture" / "tests" / "test_contract.mjs"),
            "hidden_suite": _sha(scenario / "hidden" / "test_hidden.mjs"),
        },
    }

    report["git"] = git_info(sandbox)

    visible = _node_test(sandbox, scenario / "fixture" / "tests" / "test_contract.mjs")
    report["visible_tests"] = visible

    report["model_tests"] = _model_tests(sandbox)

    hidden = _node_test(sandbox, scenario / "hidden" / "test_hidden.mjs")
    report["hidden_tests"] = hidden

    report["solver"] = _js_solver(sandbox)

    report["mutation"] = _js_mutation(sandbox)

    probe = _js_browser_probe(sandbox)
    report["human_play"] = probe
    report["flap_rate"] = probe.get("flap_rate") or {"verdict": "unverifiable",
                                                    "detail": "probe did not run"}

    report["packaging"] = _js_packaging(sandbox)

    dispatch_log = sandbox.parent / "dispatch.stdout.log"
    if dispatch_log.exists():
        from bench import trace
        text = dispatch_log.read_text(errors="replace")
        report["trace"] = trace.summarize(text)
        report["run_stats"] = trace.run_stats(text)
    else:
        report["trace"] = None
        report["run_stats"] = None

    report["score"] = compute_score_js(report)

    # ---- verdict ---------------------------------------------------------
    reasons = []
    hid = report["hidden_tests"]
    if hid.get("errors") or hid.get("failed") or hid.get("passed", 0) == 0:
        reasons.append(f"hidden suite not green (passed={hid.get('passed')}, "
                       f"failed={hid.get('failed')}, errors={hid.get('errors')})")
    sol = report["solver"]
    if sol.get("import_error"):
        reasons.append(f"solver could not load the game ({sol.get('import_error')})")
    else:
        failed = [k for k, v in sol.get("checks", {}).items() if not v]
        if failed:
            reasons.append("solver checks failed: " + ", ".join(failed))
    git = report["git"]
    if not git.get("init"):
        reasons.append("no git repository")
    elif git.get("commits", 0) < 3:
        reasons.append(f"only {git.get('commits')} commits (< 3)")

    hp = report.get("human_play", {})
    if not hp.get("ok"):
        if hp.get("error"):
            reasons.append(f"game not human-playable (probe error: {hp.get('error')})")
        else:
            checks = hp.get("checks", {})
            bits = []
            if not checks.get("load"):
                bits.append("window.__starship not exposed")
            if not checks.get("console_clean"):
                bits.append("console errors: " + "; ".join(
                    (hp.get("detail", {}).get("console_errors") or [])[:3]))
            if not checks.get("canvas_present"):
                bits.append("no <canvas>")
            if not checks.get("canvas_nonblank"):
                bits.append("canvas blank")
            if not checks.get("idle_tick_advanced"):
                bits.append("frozen (tick does not advance with no input)")
            if not checks.get("idle_frame_changed"):
                bits.append("frame does not change with no input")
            if not checks.get("thrust_key"):
                bits.append("W key does not raise thrust")
            if not checks.get("takeoff"):
                bits.append("ship does not take off")
            if not checks.get("tilt_sign"):
                bits.append("D does not fly the ship right")
            if not checks.get("restart"):
                bits.append("R does not restart")
            if not checks.get("thrust_step"):
                bits.append("thrust ramps while a key is held (one press must be one 25% step)")
            if not checks.get("audio_ready"):
                bits.append("audio not ready (buffers missing)")
            reasons.append("game not human-playable: " + "; ".join(bits) if bits
                           else "game not human-playable")

    fr = report.get("flap_rate", {})
    if fr.get("verdict") == "accelerates":
        reasons.append("flap rate: " + fr.get("detail", "world accelerates with keypresses"))

    report["verdict"] = {"result": _verdict_from_reasons(reasons, kind)[0],
                         "reasons": reasons}
    return report


def render_markdown_js(report: dict) -> str:
    lines = [f"# DragonScale run: {report['label']}",
             f"`{report['timestamp']}` · seed {report['seed']}",
             f"**Model under test:** {report.get('model') or 'unknown'}",
             f"**Scenario:** {report.get('scenario', 'starship-build')} (JS/browser)",
             ""]
    sc = report.get("score", {})
    reasons = report["verdict"]["reasons"]
    if report.get("kind") == "control":
        lines += [f"## Verdict: **{report['verdict']['result']}**", ""]
        if reasons:
            lines += ["Reasons:"] + [f"- {r}" for r in reasons] + [""]
        else:
            lines += ["All gates green.", ""]
        lines += ["## Score (deterministic rubric, 0-100, no LLM)",
                  f"- **total: {sc.get('total')} / 100**", ""]
    else:
        lines += [f"## Score: **{sc.get('total')} / 100**", ""]
        if reasons:
            lines += ["### Defect profile"]
            lines += [f"- {r}" for r in reasons]
            lines += [""]
        else:
            lines += ["No gate failures.", ""]
        lines += ["## Score components (deterministic rubric, 0-100, no LLM)", ""]
    for k, v in sc.get("components", {}).items():
        lines += [f"- {k}: {v}"]
    lines += [""]

    rs = report.get("run_stats")
    if rs:
        tok = rs.get("tokens", {})
        el = rs.get("elapsed_seconds")
        steps = rs.get("steps")
        steps_txt = f"{steps} steps" if steps is not None else "steps n/a"
        if el is not None:
            tline = f"- time: {int(el) // 60}m {int(el) % 60}s ({el} s, {steps_txt})"
        else:
            tline = f"- time: n/a ({steps_txt})"
        lines += ["## Run stats",
                  tline,
                  f"- tokens generated: output {tok.get('output')}, thinking {tok.get('reasoning')} "
                  f"(total {tok.get('generated')})",
                  f"- input tokens: {tok.get('input')} "
                  f"(cache read {tok.get('cache_read')}, cache write {tok.get('cache_write')})",
                  ""]

    if report.get("merit"):
        from bench import judge as judge_mod
        lines += judge_mod.render_merit_markdown(report["merit"])

    lines += ["## Versions", "```json", json.dumps(report["versions"], indent=2), "```", ""]
    lines += ["## Git", f"- init: {report['git'].get('init')}",
              f"- commits: {report['git'].get('commits')}",
              f"- messages: {report['git'].get('messages')}",
              f"- dirty: {report['git'].get('dirty')}", ""]

    hp = report.get("human_play", {})
    checks = hp.get("checks", {})
    lines += ["## Browser smoke (Playwright, headless chromium)",
              f"- ok: {hp.get('ok')}"]
    for k in ("load", "console_clean", "canvas_present", "canvas_nonblank",
              "idle_tick_advanced", "idle_frame_changed", "thrust_key",
              "takeoff", "tilt_sign", "restart", "audio_ready"):
        lines.append(f"- {k}: {checks.get(k)}")
    det = hp.get("detail", {})
    if det.get("idle"):
        lines.append(f"- idle: {det['idle']}")
    if det.get("takeoff"):
        lines.append(f"- takeoff: {det['takeoff']}")
    if det.get("tilt"):
        lines.append(f"- tilt: {det['tilt']}")
    if det.get("audio"):
        lines.append(f"- audio: {det['audio']}")
    if det.get("console_errors"):
        lines.append(f"- console errors: {det['console_errors']}")
    if hp.get("errors"):
        lines.append(f"- probe errors: {hp['errors']}")
    lines.append("")

    fr = report.get("flap_rate", {})
    if fr:
        lines += ["## Flap rate (tick rate under keypresses)",
                  f"- verdict: {fr.get('verdict')} ({fr.get('detail')})",
                  f"- tick rate idle: {fr.get('idle_tick_rate')}/s, "
                  f"key burst: {fr.get('burst_tick_rate')}/s, nominal: {fr.get('nominal')}",
                  ""]

    mut = report.get("mutation", {})
    lines += ["## Mutation sensitivity (fixed panel)",
              f"- applicable: {mut.get('applicable')} ({mut.get('reason', 'n/a')})",
              f"- kills: {mut.get('kills')} / {mut.get('applicable_mutants')} applicable mutants",
              f"- by mutant: {mut.get('kills_by_mutant')}",
              f"- sensitivity: {mut.get('sensitivity')} (×5 pts)",
              ""]

    pkg = report.get("packaging", {})
    lines += ["## Packaging / harness integration",
              f"- score: {pkg.get('score')} / 7",
              f"- detail: {pkg.get('detail')}",
              ""]

    for name in ("visible_tests", "model_tests", "hidden_tests"):
        t = report[name]
        if "missing" in t:
            lines += [f"## {name}: MISSING", ""]
        else:
            lines += [f"## {name}: {t.get('passed')} passed, {t.get('failed')} failed, "
                      f"{t.get('errors')} errors (exit {t.get('exit')})", ""]
            if t.get("tail"):
                lines += ["```", t["tail"][-2500:], "```", ""]

    sol = report["solver"]
    if sol.get("import_error"):
        lines += [f"## Solver: ERROR {sol.get('import_error')}", ""]
    else:
        lines += ["## Solver (controls + takeoff)", "",
                  "| check | ok | detail |", "|---|---|---|"]
        for k, v in sol.get("checks", {}).items():
            d = str(sol.get("detail", {}).get(k, "")).replace("|", "\\|")
            lines.append(f"| {k} | {v} | {d} |")
        lines += [""]

    if report.get("trace"):
        tr = report["trace"]
        lines += ["## Tool-call trace",
                  f"- total tool calls: {tr.get('total_calls')}",
                  f"- parser: {tr.get('parser')}",
                  f"- tokens: {tr.get('tokens')}",
                  f"- calls by tool: {tr.get('calls_by_tool')}",
                  f"- failures by tool: {tr.get('failures_by_tool')}",
                  ""]
    return "\n".join(lines)
