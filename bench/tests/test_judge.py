"""Unit tests for the LLM merit judge (bench/judge.py)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from bench import judge


def _report():
    return {
        "score": {"total": 85.0, "components": {
            "hidden_suite": 25.0, "passability": 3.0, "replay": 2.0,
            "own_tests": 5.0, "mutation": 5.0, "contract": 8.0,
            "git": 5.0, "human_play": 25.0, "flap_rate": 5.0, "packaging": 2.0}},
        "verdict": {"result": "PASS", "reasons": []},
        "human_play": {"ok": True}, "solver": {}, "git": {}, "mutation": {},
        "packaging": {}, "visible_tests": {}, "model_tests": {}, "hidden_tests": {},
    }


def test_compute_merit_recovers_false_negatives():
    jr = {"status": "ok", "components": [
        {"name": "passability", "algo": 3.0, "merit": 12.0, "reason": "solver probe died, game passable"},
        {"name": "replay", "algo": 2.0, "merit": 8.0, "reason": "replay failed for the same solver reason"},
    ], "summary": "good game", "cited_excerpt": "LEVEL_COMPLETE", "confidence": "high"}
    m = judge.compute_merit(_report(), jr, "judge/model", "http://x/v1/chat/completions")
    assert m["status"] == "ok"
    assert m["algo_score"] == 85.0 and m["merit_score"] == 100.0
    assert m["delta"] == 15.0 and m["recovered"] == 15.0 and m["deducted"] == 0.0
    assert m["closes"] is True
    rows = {r["name"]: r for r in m["components"]}
    assert rows["passability"]["merit"] == 12.0 and rows["passability"]["delta"] == 9.0
    assert rows["hidden_suite"]["merit"] == 25.0  # kept (judge did not score it)


def test_compute_merit_deducts_and_clamps():
    jr = {"status": "ok", "components": [
        {"name": "human_play", "algo": 30.0, "merit": 99.0, "reason": "clamped to max"},
        {"name": "git", "algo": 5.0, "merit": 0.0, "reason": "no repo"},
    ]}
    m = judge.compute_merit(_report(), jr, "j", "u")
    rows = {r["name"]: r for r in m["components"]}
    assert rows["human_play"]["merit"] == 25.0  # clamped to the v3 max
    assert rows["git"]["merit"] == 0.0 and rows["git"]["delta"] == -5.0
    assert m["merit_score"] == 80.0 and m["delta"] == -5.0
    assert m["deducted"] == 5.0 and m["recovered"] == 0.0 and m["closes"] is True


def test_compute_merit_inconclusive_keeps_algo():
    m = judge.compute_merit(_report(), {"status": "inconclusive", "why": "truncated"}, "j", "u")
    assert m["status"] == "inconclusive" and m["merit_score"] is None
    assert m["algo_score"] == 85.0 and "truncated" in m["why"]


def test_extract_json_variants():
    assert judge.extract_json('{"a": 1}') == {"a": 1}
    assert judge.extract_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert judge.extract_json('prose {"a": 3} tail') == {"a": 3}
    assert judge.extract_json("not json") is None


def test_render_merit_markdown():
    jr = {"status": "ok", "components": [
        {"name": "passability", "algo": 3.0, "merit": 12.0, "reason": "solver probe died"}],
        "summary": "good game", "cited_excerpt": "LEVEL_COMPLETE", "confidence": "high"}
    m = judge.compute_merit(_report(), jr, "judge/model", "http://x/v1/chat/completions")
    md = "\n".join(judge.render_merit_markdown(m))
    assert "## Merit review (LLM judge)" in md
    assert "algorithmic: **85.0 / 100** → merit: **94.0 / 100**" in md
    assert "| passability | 12.0 | 3.0 | 12.0 | +9.0 | solver probe died |" in md
    bad = judge.compute_merit(_report(), {"status": "error", "why": "unreachable"}, "j", "u")
    md2 = "\n".join(judge.render_merit_markdown(bad))
    assert "status: **error**" in md2 and "algorithmic score stands" in md2


def test_judge_call_payload_defaults():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = {}
    mode = {"finish": "stop"}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            seen["payload"] = json.loads(self.rfile.read(n))
            content = json.dumps({"components": [{"name": "passability", "algo": 3.0, "merit": 12.0,
                                                  "reason": "ok"}],
                                  "merit_score": 94.0, "summary": "s", "cited_excerpt": "x",
                                  "confidence": "high"})
            body = json.dumps({"choices": [{"message": {"content": content},
                                            "finish_reason": mode["finish"]}],
                               "usage": {}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
    try:
        jr = judge.judge_call(url, "m", "t")
        assert jr["status"] == "ok" and jr["merit_score"] == 94.0
        assert seen["payload"]["max_tokens"] == 32768
        assert seen["payload"]["reasoning_effort"] == "low"
        assert seen["payload"]["temperature"] == 0.0
        mode["finish"] = "length"
        jr2 = judge.judge_call(url, "m", "t")
        assert jr2["status"] == "inconclusive" and "truncated" in jr2["why"]
    finally:
        srv.shutdown()


def test_build_judge_input_contains_task_grade_artifacts(tmp_path):
    sandbox = tmp_path / "sandbox"
    (sandbox / "game").mkdir(parents=True)
    (sandbox / "game" / "core.py").write_text("GRAVITY = 12.0\n")
    (sandbox / "README.md").write_text("# game\n")
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    (scenario / "prompt.md").write_text("Build Flappsy per reference.md")
    text = judge.build_judge_input(_report(), sandbox, scenario)
    assert "=== TASK (prompt.md) ===" in text and "Build Flappsy" in text
    assert "=== ALGORITHMIC GRADE ===" in text and "score: 85.0 / 100" in text
    assert "passability: 3.0 / 12.0" in text
    assert "=== FILE game/core.py ===" in text and "GRAVITY = 12.0" in text
    assert "=== FILE README.md ===" in text


def test_system_prompt_is_scenario_aware():
    fl = judge.system_prompt("flappy-build")
    st = judge.system_prompt("starship-build")
    assert "scenario: flappy-build" in fl and "terminal flappy-bird" in fl
    assert "scenario: starship-build" in st and "browser starship" in st
    assert "flap_rate 5" in st and "human_play 25" in st
    assert "human_play 30" not in st


def test_build_judge_input_js_report_shape(tmp_path):
    sandbox = tmp_path / "sandbox"
    (sandbox / "src").mkdir(parents=True)
    (sandbox / "src" / "physics.js").write_text("export const GRAVITY = 120;\n")
    (sandbox / "package.json").write_text('{"type": "module"}')
    scenario = tmp_path / "starship-build"
    scenario.mkdir()
    (scenario / "prompt.md").write_text("Build STARSHIP per reference.md")
    rep = {
        "score": {"total": 99.0, "components": {"hidden_suite": 25.0, "flap_rate": 5.0}},
        "verdict": {"result": "PASS", "reasons": []},
        "human_play": {"ok": True, "checks": {"takeoff": True, "tilt_sign": True}},
        "solver": {"checks": {"takeoff": True, "determinism": True}},
        "git": {}, "mutation": {}, "packaging": {},
        "visible_tests": {}, "model_tests": {}, "hidden_tests": {},
    }
    text = judge.build_judge_input(rep, sandbox, scenario)
    assert "solver checks:" in text and "takeoff" in text
    assert "=== FILE src/physics.js ===" in text and "GRAVITY = 120" in text
    assert "=== FILE package.json ===" in text
