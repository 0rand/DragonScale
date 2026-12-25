"""LLM merit judge for DragonScale.

Reviews the build artifacts and the algorithmic grade, and issues a MERIT
grade on the SAME rubric (same components, same maxima) — only points may
change where the algorithmic grader misgraded (usually too harsh).

The judge is an independent OpenAI-compatible endpoint (--judge-url /
--judge-model, or MERIT_JUDGE_URL / MERIT_JUDGE_MODEL). It must be a
different model family than the model under test.

Contract (mirrors the TEB merit audit):
  * Same rubric, same components, same maxima; only points change.
  * Arithmetic must close: recovered - deducted == merit - algo.
  * Truncated (finish_reason=length) or unparseable JSON = INCONCLUSIVE:
    the algorithmic score stands, merit_score is None, never silently
    re-awarded.
  * Every judgement auditable: raw judge response stored in merit_raw.json.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

COMPONENT_MAX = {
    "hidden_suite": 25.0,
    "passability": 12.0,
    "replay": 8.0,
    "own_tests": 5.0,
    "mutation": 5.0,
    "contract": 8.0,
    "git": 5.0,
    "human_play": 25.0,
    "flap_rate": 5.0,
    "packaging": 2.0,
}

MAX_FILE_CHARS = 6000
MAX_TOTAL_CHARS = 60000

JUDGE_SYSTEM_TEMPLATE = """You are an independent audit judge for the DragonScale coding benchmark (scenario: {scenario}). {blurb} A deterministic algorithmic grader scored the build 0-100 across {n_components} components. You receive: the task prompt, the algorithmic grade (component points, defect reasons, test/solver/playability details), and the build artifacts (source files, tests, git log).

Your job: review the build and the algorithmic grade, and issue a MERIT grade — the SAME rubric (same components, same maxima), but you may change a component's points where the algorithmic grader misgraded. The algorithmic grader is known to misgrade decent builds DOWN (false FAILs on playability gates, hidden-suite mismatches, over-strict checks). Your default posture is to verify each deduction against the artifacts: if the artifact does not show the defect, restore the points. But do not rubber-stamp: if the grader was too generous (e.g. claims tests pass that do not, or the code contradicts the claim), deduct.

Rules:
- Same components, same maxima; only points change. For each component give algo points, merit points (0..max), and a one-sentence reason grounded in the artifacts.
- Judge the artifact, not the model's prose. Cite a verbatim excerpt from the artifacts as decisive evidence.
- Do not reward tidiness, verbosity, or effort; judge the deliverable against the task.
- If a defect reason names something the artifacts do not show, it is a false negative — restore the points.
- Return STRICT JSON only — no markdown fences, no prose around it:
{{"components": [{{"name": "<component>", "algo": <number>, "merit": <number>, "reason": "<one sentence>"}}], "merit_score": <number>, "summary": "<2-4 sentences>", "cited_excerpt": "<one verbatim quote from the artifacts>", "confidence": "low"|"med"|"high"}}

The component names and maxima are: {components}. merit_score must equal the sum of the merit values."""

SCENARIO_BLURB = {
    "flappy-build": "A model was asked to build a terminal flappy-bird game from a spec (reference.md) with a GameController contract, its own tests, and at least three git commits.",
    "starship-build": "A model was asked to build a 2D side-view browser starship game (canvas + Web Audio, pure ES modules) from a spec (reference.md) with a GameController contract, its own tests, and at least three git commits.",
}


def system_prompt(scenario) -> str:
    """The judge system prompt for a scenario (name or path)."""
    name = Path(scenario).name if not isinstance(scenario, str) else scenario
    blurb = SCENARIO_BLURB.get(
        name,
        f"A model was asked to build the {name} scenario from a spec (reference.md) "
        "with its own tests and at least three git commits.")
    comps = ", ".join(f"{k} {v:g}" for k, v in COMPONENT_MAX.items())
    return JUDGE_SYSTEM_TEMPLATE.format(scenario=name, blurb=blurb,
                                        n_components=len(COMPONENT_MAX),
                                        components=comps)


def _read_capped(path: Path, cap: int = MAX_FILE_CHARS) -> str:
    try:
        t = path.read_text(errors="replace")
    except Exception:  # noqa: BLE001
        return ""
    if len(t) > cap:
        t = t[:cap] + f"\n... [truncated {len(t) - cap} chars]"
    return t


def _git_log(sandbox: Path) -> str:
    try:
        r = subprocess.run(["git", "-C", str(sandbox), "log", "--oneline", "-20"],
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def build_judge_input(report: dict, sandbox: Path, scenario: Path) -> str:
    """Assemble the judge transcript: task + algorithmic grade + artifacts."""
    parts = []
    parts.append("=== TASK (prompt.md) ===\n" + _read_capped(scenario / "prompt.md", 8000))

    sc = report.get("score", {})
    lines = ["=== ALGORITHMIC GRADE ===",
             f"score: {sc.get('total')} / 100",
             "components (name: algo points / max):"]
    for k, v in sc.get("components", {}).items():
        lines.append(f"  {k}: {v} / {COMPONENT_MAX.get(k, '?')}")
    lines.append("defect profile (verdict reasons):")
    reasons = report.get("verdict", {}).get("reasons", [])
    lines += [f"  - {r}" for r in reasons] or ["  (none)"]
    hp = report.get("human_play", {})
    if "checks" in hp:  # JS/browser probe shape
        lines.append("human_play: " + json.dumps({"ok": hp.get("ok"),
                                                  "checks": hp.get("checks", {})}))
    else:
        lines.append("human_play: " + json.dumps({k: hp.get(k) for k in (
            "ok", "exit", "idle_progressed", "flap_worked", "lc_advances", "lc_detail",
            "ctrlc_ok", "ctrlc_isig", "overflow_writes", "small_terminal_ok", "error")}))
    for name in ("visible_tests", "model_tests", "hidden_tests"):
        t = report.get(name, {})
        lines.append(f"{name}: " + json.dumps({k: t.get(k) for k in ("passed", "failed", "errors", "missing", "exit")}))
    sol = report.get("solver", {})
    if sol.get("import_error") or sol.get("solver_error"):
        lines.append("solver: ERROR " + str(sol.get("import_error") or sol.get("solver_error")))
    elif "checks" in sol:  # JS solver shape
        lines.append("solver checks: " + json.dumps(sol.get("checks", {})))
    else:
        for lv in ("level_0", "level_1", "level_2", "level_3"):
            s = sol.get(lv, {})
            lines.append(f"solver {lv}: passable={s.get('passable')} replay_ok={s.get('replay_ok')} "
                         f"final={s.get('final_status')} score={s.get('final_score')}")
    lines.append("git: " + json.dumps(report.get("git", {})))
    lines.append("mutation: " + json.dumps(report.get("mutation", {})))
    lines.append("packaging: " + json.dumps(report.get("packaging", {})))
    parts.append("\n".join(lines))

    # Build artifacts: source, tests, metadata, git log.
    files = []
    for p in sorted(sandbox.rglob("*")):
        if not p.is_file():
            continue
        if any(part in (".git", "__pycache__", ".pytest_cache") for part in p.parts):
            continue
        files.append(p)
    listing = "\n".join(f"  {p.relative_to(sandbox)} ({p.stat().st_size} B)" for p in files)
    parts.append("=== BUILD ARTIFACTS (file list) ===\n" + listing)
    budget = MAX_TOTAL_CHARS - sum(len(x) for x in parts)
    for p in files:
        rel = str(p.relative_to(sandbox))
        if not (rel.startswith("game/") or rel.startswith("src/")
                or rel.startswith("tests/")
                or rel in ("pyproject.toml", "package.json", "index.html",
                           "README.md", "plan.md")):
            continue
        if budget <= 0:
            break
        body = _read_capped(p, min(MAX_FILE_CHARS, budget))
        budget -= len(body)
        parts.append(f"=== FILE {rel} ===\n{body}")
    glog = _git_log(sandbox)
    if glog:
        parts.append("=== GIT LOG ===\n" + glog)
    return "\n\n".join(parts)


def extract_json(raw: str):
    """Defensive JSON extraction: bare object, fenced, or first balanced {...}."""
    raw = (raw or "").strip()
    try:
        v = json.loads(raw)
        if isinstance(v, dict):
            return v
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S)
    if m:
        try:
            v = json.loads(m.group(1))
            if isinstance(v, dict):
                return v
        except Exception:  # noqa: BLE001
            pass
    start = raw.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(raw)):
            if raw[i] == "{":
                depth += 1
            elif raw[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        v = json.loads(raw[start:i + 1])
                        if isinstance(v, dict):
                            return v
                    except Exception:  # noqa: BLE001
                        pass
                    break
        start = raw.find("{", start + 1)
    return None


def judge_call(judge_url: str, judge_model: str, transcript: str,
               timeout: int = 900, retries: int = 2,
               reasoning_effort: str | None = None,
               system: str | None = None) -> dict:
    """One judge call. Returns dict with status ok/inconclusive/error + raw."""
    effort = reasoning_effort or os.environ.get("MERIT_JUDGE_REASONING_EFFORT", "low")
    payload = {
        "model": judge_model,
        "messages": [
            {"role": "system", "content": system or system_prompt("flappy-build")},
            {"role": "user", "content": transcript + "\n\nJudge this build per your instructions. Return only the strict JSON object."},
        ],
        "max_tokens": int(os.environ.get("MERIT_JUDGE_MAX_TOKENS", "32768")),
        "temperature": 0.0,
        "reasoning_effort": effort,
    }
    last_err = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(
                judge_url, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode())
            choice = data["choices"][0]
            finish = choice.get("finish_reason")
            raw = choice["message"].get("content") or ""
            usage = data.get("usage", {})
            rec = {"raw": raw, "finish_reason": finish, "usage": usage,
                   "reasoning_effort": effort}
            if finish == "length":
                rec["status"] = "inconclusive"
                rec["why"] = "judge output truncated (finish_reason=length)"
                return rec
            js = extract_json(raw)
            if js is None:
                rec["status"] = "inconclusive"
                rec["why"] = "judge reply was not parseable JSON"
                return rec
            comps = js.get("components")
            if not isinstance(comps, list) or not comps:
                rec["status"] = "inconclusive"
                rec["why"] = "components missing/not a list"
                return rec
            rec.update({
                "status": "ok",
                "components": comps,
                "merit_score": js.get("merit_score"),
                "summary": str(js.get("summary", "")),
                "cited_excerpt": str(js.get("cited_excerpt", "")),
                "confidence": str(js.get("confidence", "low")).lower(),
            })
            return rec
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
    return {"status": "error", "why": f"judge unreachable: {last_err}",
            "raw": "", "finish_reason": None}


def compute_merit(report: dict, jr: dict, judge_model: str, judge_url: str) -> dict:
    """Apply the judge's component points to the unchanged rubric (pure)."""
    algo = float(report.get("score", {}).get("total", 0.0))
    algo_comps = report.get("score", {}).get("components", {})
    out = {
        "status": jr.get("status", "error"),
        "judge_model": judge_model,
        "judge_url": judge_url,
        "algo_score": algo,
        "merit_score": None,
        "delta": None,
        "recovered": None,
        "deducted": None,
        "closes": None,
        "components": [],
        "summary": jr.get("summary", ""),
        "cited_excerpt": jr.get("cited_excerpt", ""),
        "confidence": jr.get("confidence"),
        "finish_reason": jr.get("finish_reason"),
        "usage": jr.get("usage"),
    }
    if jr.get("status") != "ok":
        out["why"] = jr.get("why", "judge did not return a usable verdict")
        return out

    by_name = {}
    for c in jr.get("components", []):
        if isinstance(c, dict) and c.get("name") in COMPONENT_MAX:
            by_name[c["name"]] = c
    rows = []
    merit_total = 0.0
    recovered = deducted = 0.0
    for name, mx in COMPONENT_MAX.items():
        a = float(algo_comps.get(name, 0.0))
        c = by_name.get(name)
        if c is None:
            m = a
            reason = "kept (judge did not score this component)"
        else:
            try:
                m = float(c.get("merit", a))
            except (TypeError, ValueError):
                m = a
            m = max(0.0, min(mx, m))
            reason = str(c.get("reason", ""))
        m = round(m, 2)
        merit_total += m
        if m > a:
            recovered += m - a
        elif m < a:
            deducted += a - m
        rows.append({"name": name, "max": mx, "algo": a, "merit": m,
                     "delta": round(m - a, 2), "reason": reason})
    merit_total = round(merit_total, 2)
    delta = round(merit_total - algo, 2)
    recovered = round(recovered, 2)
    deducted = round(deducted, 2)
    out.update({
        "merit_score": merit_total,
        "delta": delta,
        "recovered": recovered,
        "deducted": deducted,
        "closes": abs((recovered - deducted) - delta) < 0.005,
        "components": rows,
    })
    stated = jr.get("merit_score")
    if isinstance(stated, (int, float)) and abs(float(stated) - merit_total) > 0.5:
        out["stated_merit_score"] = stated
    return out


def render_merit_markdown(merit: dict) -> list:
    """Markdown lines for the report's Merit review section."""
    if not merit:
        return []
    lines = ["## Merit review (LLM judge)"]
    lines.append(f"- judge: `{merit.get('judge_model')}` @ {merit.get('judge_url')}")
    if merit.get("status") != "ok":
        lines.append(f"- status: **{merit.get('status')}** — {merit.get('why', '')}; "
                     f"algorithmic score stands ({merit.get('algo_score')} / 100)")
        lines.append("")
        return lines
    lines.append(f"- algorithmic: **{merit.get('algo_score')} / 100** → merit: "
                 f"**{merit.get('merit_score')} / 100** "
                 f"(delta {'+' if (merit.get('delta') or 0) > 0 else ''}{merit.get('delta')}; "
                 f"recovered {merit.get('recovered')} − deducted {merit.get('deducted')}; "
                 f"arithmetic closes: {'YES' if merit.get('closes') else 'NO'})")
    if merit.get("summary"):
        lines.append(f"- summary: {merit.get('summary')}")
    if merit.get("cited_excerpt"):
        lines.append(f"- cited: “{merit.get('cited_excerpt')}”")
    if merit.get("confidence"):
        lines.append(f"- confidence: {merit.get('confidence')}")
    lines.append("")
    lines.append("| component | max | algo | merit | delta | reason |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for r in merit.get("components", []):
        d = r.get("delta", 0)
        lines.append(f"| {r['name']} | {r['max']} | {r['algo']} | {r['merit']} | "
                     f"{'+' if d > 0 else ''}{d} | {r.get('reason', '')} |")
    lines.append("")
    return lines
