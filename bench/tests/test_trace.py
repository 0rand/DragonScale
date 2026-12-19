"""Unit tests for the tool-call trace parser (both harness shapes).

Covers: opencode part/state shape, jcode flat shape, failure marking,
token extraction (flat + nested), regex fallback.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from bench import trace

OC_LOG = "\n".join([
    '{"type":"tool_use","timestamp":1,"sessionID":"s","part":{"id":"p","type":"tool","tool":"read","callID":"c","state":{"status":"completed","input":{"filePath":"/tmp/x"},"output":"ok"}}}',
    '{"type":"tool_use","timestamp":2,"sessionID":"s","part":{"id":"p","type":"tool","tool":"bash","callID":"c2","state":{"status":"error","input":{"command":"pytest"},"output":"exit 1"}}}',
    '{"type":"usage","prompt_tokens":1200,"completion_tokens":900}',
])

JC_LOG = "\n".join([
    '{"type":"tool_use","name":"read_file","input":{"path":"reference.md"},"output":"x","is_error":false}',
    '{"type":"tool_use","name":"bash","input":{"command":"pytest"},"output":"err","is_error":true}',
])


def test_opencode_shape():
    ev = trace.extract_events(OC_LOG)
    assert len(ev) == 2
    assert [e["tool"] for e in ev] == ["read", "bash"]
    assert sum(1 for e in ev if e["is_error"]) == 1
    assert ev[0]["input"] == {"filePath": "/tmp/x"}


def test_jcode_shape():
    ev = trace.extract_events(JC_LOG)
    assert len(ev) == 2
    assert [e["tool"] for e in ev] == ["read_file", "bash"]
    assert sum(1 for e in ev if e["is_error"]) == 1


def test_token_extraction():
    s = trace.summarize(OC_LOG)
    assert s["tokens"] == {"in": 1200, "out": 900}
    assert s["total_calls"] == 2


def test_nested_tokens():
    s = trace.summarize('{"usage":{"prompt_tokens":500,"completion_tokens":200}}')
    assert s["tokens"] == {"in": 500, "out": 200}


def test_regex_fallback():
    s = trace.summarize("called bash twice and read_file once")
    assert s["parser"] == "regex"
    assert s["calls_by_tool"]["bash"] >= 1


OC_STEPS = "\n".join([
    '{"type":"step_start","timestamp":1000,"sessionID":"s","part":{"type":"step-start"}}',
    '{"type":"step_finish","timestamp":4000,"sessionID":"s","part":{"type":"step-finish","tokens":{"total":100,"input":60,"output":10,"reasoning":30,"cache":{"write":0,"read":0}}}}',
    '{"type":"step_finish","timestamp":9000,"sessionID":"s","part":{"type":"step-finish","tokens":{"total":200,"input":50,"output":20,"reasoning":40,"cache":{"write":5,"read":85}}}}',
])


def test_run_stats_sums_tokens_and_spans_time():
    s = trace.run_stats(OC_STEPS)
    assert s["steps"] == 2
    assert s["elapsed_seconds"] == 8.0
    assert s["tokens"] == {"output": 30, "reasoning": 70, "generated": 100,
                           "input": 110, "cache_read": 85, "cache_write": 5}


def test_run_stats_empty_log():
    s = trace.run_stats("")
    assert s["steps"] == 0 and s["elapsed_seconds"] is None
    assert s["tokens"]["generated"] == 0


def test_run_stats_from_session(tmp_path):
    import sqlite3
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.execute("create table session (id text primary key, directory text, time_created integer,"
                " time_updated integer, tokens_input integer, tokens_output integer,"
                " tokens_reasoning integer, tokens_cache_read integer, tokens_cache_write integer)")
    con.execute("insert into session values ('s1', '/x/sandbox', 1000, 9000, 500, 100, 200, 300, 5)")
    con.commit(); con.close()
    s = trace.run_stats_from_session(str(db), "/x/sandbox")
    assert s["elapsed_seconds"] == 8.0 and s["steps"] is None
    assert s["tokens"] == {"output": 100, "reasoning": 200, "generated": 300,
                           "input": 500, "cache_read": 300, "cache_write": 5}
    assert trace.run_stats_from_session(str(db), "/nope") is None
