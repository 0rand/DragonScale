"""DragonScale runner — dispatch (optional) + grade one sandbox.

Usage:
  # grade an existing directory (no dispatch — smoke tests, manual runs)
  python3 bench/run.py --scenario flappy-build --label smoke-good \
      --prebuilt scripts/smoke_good

  # full run: dispatch opencode -> model, then grade
  python3 bench/run.py --scenario flappy-build --label run-oc-001 \
      --runner opencode --provider MYPROVIDER --model my-model --timeout 3600

  # opencode model as one string (Provider/Model), custom workdir
  python3 bench/run.py --scenario flappy-build --label run-ds-001 \
      --runner opencode --model MYPROVIDER/my-model --workdir /tmp/ds-sandbox --timeout 3600

  # jcode fallback
  python3 bench/run.py --scenario flappy-build --label run-jc-001 \
      --runner jcode --provider my-provider --timeout 3600
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Runs live OUTSIDE the project tree (default ~/DragoScaleRuns) so a
# model's git commands inside a sandbox can never walk up and commit
# into this repo (luna v4: no nested .git -> its commits landed in
# dragonscale main). Override with $DRAGONSCALE_RUNS.
RUNS_ROOT = Path(
    os.environ.get("DRAGONSCALE_RUNS", str(Path.home() / "DragoScaleRuns"))
).expanduser().resolve()


def _scenario_kind(scenario: Path) -> str:
    """Scenario kind from scenario.json ('js-browser' | 'python-terminal')."""
    sj = scenario / "scenario.json"
    if sj.exists():
        try:
            return json.loads(sj.read_text()).get("kind", "python-terminal")
        except Exception:  # noqa: BLE001
            pass
    return "python-terminal"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--prebuilt", help="grade an existing directory instead of dispatching")
    ap.add_argument("--runner", choices=["jcode", "opencode"], default="opencode")
    ap.add_argument("--provider", default=None,
                    help="jcode provider profile, or opencode provider name "
                         "(combined with --model into Provider/Model)")
    ap.add_argument("--model", help="opencode model name (with --provider, "
                                    "or full 'Provider/Model' string)")
    ap.add_argument("--workdir", help="directory to create for the sandbox "
                                      "(default: runs/<label>/sandbox)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--max-nudges", type=int, default=5,
                    help="opencode: re-open the session with a continuation "
                         "prompt until the model says JOB COMPLETE "
                         "(0 = one-shot, no nudging)")
    ap.add_argument("--judge-url", default=os.environ.get(
                        "MERIT_JUDGE_URL", "http://localhost:8000/v1/chat/completions"),
                    help="LLM merit judge endpoint (OpenAI-compatible /v1/chat/completions)")
    ap.add_argument("--judge-model", default=os.environ.get("MERIT_JUDGE_MODEL", ""),
                    help="LLM merit judge model name (different family than the model under test)")
    ap.add_argument("--judge-timeout", type=int, default=900)
    ap.add_argument("--judge-effort", default=os.environ.get("MERIT_JUDGE_REASONING_EFFORT", "low"),
                    help="reasoning_effort for the judge (default low)")
    ap.add_argument("--judge-only", action="store_true",
                    help="re-run only the LLM merit judge on an existing run's report.json")
    args = ap.parse_args()

    scenario = ROOT / "scenarios" / args.scenario
    if not scenario.is_dir():
        sys.exit(f"scenario not found: {scenario}")

    # Scenario-kind dispatch: flappy-build is the Python/pytest/PTY grader,
    # starship-build is the JS/browser grader (node --test + Playwright).
    if _scenario_kind(scenario) == "js-browser":
        from bench.grader_js import grade_js as grade_fn, render_markdown_js as render_md
    else:
        from bench.grader import grade as grade_fn, render_markdown as render_md

    runs = RUNS_ROOT / args.label
    runs.mkdir(parents=True, exist_ok=True)
    sandbox = Path(args.workdir).expanduser().resolve() if args.workdir \
        else runs / "sandbox"

    if args.judge_only:
        rj = runs / "report.json"
        if not rj.exists():
            sys.exit(f"no report.json in {runs}")
        if not args.judge_model:
            sys.exit("--judge-only needs --judge-model (or MERIT_JUDGE_MODEL)")
        from bench import judge
        report = json.loads(rj.read_text())
        if not report.get("run_stats"):
            from bench import trace as trace_mod
            db = os.environ.get("OPENCODE_DB",
                                str(Path.home() / ".local/share/opencode/opencode.db"))
            rs = trace_mod.run_stats_from_session(db, str(sandbox))
            if rs:
                report["run_stats"] = rs
        jr = judge.judge_call(args.judge_url, args.judge_model,
                              judge.build_judge_input(report, sandbox, scenario),
                              timeout=args.judge_timeout,
                              reasoning_effort=args.judge_effort or None,
                              system=judge.system_prompt(scenario))
        report["merit"] = judge.compute_merit(report, jr, args.judge_model, args.judge_url)
        (runs / "merit_raw.json").write_text(json.dumps(jr, indent=2))
        rj.write_text(json.dumps(report, indent=2))
        (runs / "report.md").write_text(render_md(report))
        m = report["merit"]
        print(json.dumps({"score": report.get("score", {}).get("total"),
                          "merit_score": m.get("merit_score"), "delta": m.get("delta"),
                          "status": m.get("status")}, indent=2))
        md = "\n".join(judge.render_merit_markdown(m))
        if md:
            print(md)
        print(f"report: {runs / 'report.md'}", file=sys.stderr)
        return

    # Model identity for the report: explicit --model wins; else the
    # dispatched model; else whatever dispatch.json records (re-grades).
    model_label = args.model

    if args.prebuilt:
        src = (ROOT / args.prebuilt).resolve()
        if src == sandbox.resolve():
            sys.exit(f"refusing: --prebuilt {args.prebuilt} is the run dir itself "
                     f"(--label {args.label}) — would delete the evidence")
        if sandbox.exists():
            shutil.rmtree(sandbox)
        shutil.copytree(src, sandbox)
        if not model_label:
            dj = runs / "dispatch.json"
            if dj.exists():
                model_label = json.loads(dj.read_text()).get("model")
    else:
        if sandbox.exists():
            shutil.rmtree(sandbox)
        shutil.copytree(scenario / "fixture", sandbox)
        from bench.dispatcher import dispatch_jcode, dispatch_opencode

        if args.runner == "jcode":
            res = dispatch_jcode(sandbox, scenario / "prompt.md", args.provider,
                                 timeout=args.timeout)
            model_label = model_label or args.provider
        else:
            model = args.model
            if not model:
                sys.exit("--model required for opencode runner "
                         "(--provider NAME --model NAME, or --model Provider/Model)")
            if "/" not in model and args.provider:
                model = f"{args.provider}/{model}"
            res = dispatch_opencode(sandbox, scenario / "prompt.md", model,
                                    timeout=args.timeout,
                                    max_nudges=args.max_nudges)
            model_label = model
        (runs / "dispatch.json").write_text(json.dumps(
            {"runner": args.runner, "provider": args.provider, "model": model_label,
             "workdir": str(sandbox), "exit": res["exit"],
             "nudges": res.get("nudges", 0),
             "stdout_bytes": len(res["stdout"]), "stderr_bytes": len(res["stderr"])},
            indent=2))
        (runs / "dispatch.stdout.log").write_text(res["stdout"])
        (runs / "dispatch.stderr.log").write_text(res["stderr"])

    # Controls = --prebuilt pointing at a smoke fixture (scripts/smoke_*):
    # the PASS/FAIL verdict is load-bearing grader self-validation.
    # Everything else (dispatched runs, re-grades of model sandboxes) is
    # a capability measurement — report leads with score + defect profile.
    kind = "control" if (args.prebuilt
                         and args.prebuilt.replace("\\", "/").startswith("scripts/")) \
        else "model"

    report = grade_fn(sandbox, scenario, args.label, seed=args.seed, model=model_label,
                      kind=kind)
    (runs / "report.json").write_text(json.dumps(report, indent=2))
    (runs / "report.md").write_text(render_md(report))

    if args.judge_model:
        from bench import judge
        jr = judge.judge_call(args.judge_url, args.judge_model,
                              judge.build_judge_input(report, sandbox, scenario),
                              timeout=args.judge_timeout,
                              reasoning_effort=args.judge_effort or None,
                              system=judge.system_prompt(scenario))
        report["merit"] = judge.compute_merit(report, jr, args.judge_model, args.judge_url)
        (runs / "merit_raw.json").write_text(json.dumps(jr, indent=2))
        (runs / "report.json").write_text(json.dumps(report, indent=2))
        (runs / "report.md").write_text(render_md(report))

    if kind == "control":
        # Controls (smoke fixtures): the verdict is the load-bearing
        # grader self-check — emit it (tests parse this JSON).
        print(json.dumps(report["verdict"], indent=2))
    else:
        # Model runs: capability measurement — lead with the score and
        # the defect profile, NOT a PASS/FAIL verdict (the verdict still
        # lives in report.json for the machine interface).
        rs = report.get("run_stats") or {}
        tok = rs.get("tokens", {})
        print(json.dumps({
            "score": report.get("score", {}).get("total"),
            "defects": report["verdict"]["reasons"],
            "elapsed_seconds": rs.get("elapsed_seconds"),
            "tokens_generated": tok.get("generated"),
            "tokens_output": tok.get("output"),
            "tokens_thinking": tok.get("reasoning"),
            "merit_score": (report.get("merit") or {}).get("merit_score"),
        }, indent=2))
    if report.get("merit"):
        from bench import judge as judge_mod
        md = "\n".join(judge_mod.render_merit_markdown(report["merit"]))
        if md:
            print(md)
    print(f"report: {runs / 'report.md'}", file=sys.stderr)


if __name__ == "__main__":
    main()
