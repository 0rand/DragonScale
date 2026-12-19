"""Tool-call trace parser for DragonScale.

Parses session output (jcode --json / opencode --format json) into
tool-call events. Lenient: walks nested JSON for tool-shaped records,
falls back to regex scanning of known tool names.

Diagnostic only — the trace is the report card, never the score.
"""

from __future__ import annotations

import json
import re
from collections import Counter

TOOL_TYPES = {"tool_use", "tool_call", "function_call", "tool"}
NAME_KEYS = ("name", "tool_name", "function", "tool")
INPUT_KEYS = ("input", "arguments", "args")
OUTPUT_KEYS = ("output", "result", "content", "response")
KNOWN_TOOLS = [
    "read_file", "write_file", "edit_file", "bash", "terminal", "execute",
    "grep", "rg", "find", "git", "python3", "python", "pytest", "ls", "cat",
    "mkdir", "mv", "cp", "rm", "cd", "chmod", "curl", "pip",
]


def _is_tool_call(node: dict) -> bool:
    t = str(node.get("type", "")).lower()
    if t in TOOL_TYPES:
        return True
    # shape heuristic: has a name-ish key AND an input-ish key
    has_name = any(k in node for k in NAME_KEYS)
    has_input = any(k in node for k in INPUT_KEYS)
    return bool(has_name and has_input and ("tool" in t or "call" in t or "function" in t))


def _normalize(node: dict) -> dict:
    """Normalize a tool-call dict from either harness shape.

    jcode:    {"type":"tool_use","name":...,"input":...,"output":...,"is_error":bool}
    opencode: {"type":"tool_use","part":{"type":"tool","tool":"read",
               "state":{"status":"completed|error","input":...,"output":...}}}
    """
    part = node.get("part") if isinstance(node.get("part"), dict) else None
    if part is not None:
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        tool = part.get("tool") or node.get("name")
        inp = state.get("input") or part.get("input") or node.get("input")
        out = state.get("output") or part.get("output") or node.get("output")
        err = state.get("status") in ("error", "cancelled") or bool(part.get("is_error"))
        return {"tool": str(tool) if tool is not None else "?",
                "input": inp, "output": out, "is_error": bool(err)}
    tool = next((node[k] for k in NAME_KEYS if k in node), None)
    inp = next((node[k] for k in INPUT_KEYS if k in node), None)
    out = next((node[k] for k in OUTPUT_KEYS if k in node), None)
    err = node.get("is_error", False) or node.get("error", False)
    if isinstance(err, dict):
        err = bool(err)
    return {"tool": str(tool) if tool is not None else "?", "input": inp,
            "output": out, "is_error": bool(err)}


def _walk(node, events: list):
    if isinstance(node, dict):
        # opencode shape: outer event carries the whole part; count once.
        if node.get("type") in TOOL_TYPES and isinstance(node.get("part"), dict):
            events.append(_normalize(node))
            for v in node.values():
                if v is node.get("part"):
                    continue
                _walk(v, events)
            return
        if _is_tool_call(node):
            events.append(_normalize(node))
        for v in node.values():
            _walk(v, events)
    elif isinstance(node, list):
        for v in node:
            _walk(v, events)


def extract_events(text: str) -> list:
    events: list = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        _walk(obj, events)
    if not events:
        try:
            _walk(json.loads(text), events)
        except Exception:  # noqa: BLE001
            pass
    return events


def _extract_tokens(text: str):
    """Collect usage dicts at any depth; return the LAST seen (final usage).

    Handles both flat (`{"type":"usage","prompt_tokens":N,...}`) and nested
    (`{"usage": {"prompt_tokens": N, ...}}`) JSON shapes.
    """
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "prompt_tokens" in node and isinstance(node.get("prompt_tokens"), int):
                found.append({"in": node["prompt_tokens"],
                              "out": node.get("completion_tokens")})
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for line in text.splitlines():
        if "prompt_tokens" not in line:
            continue
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        walk(obj)
    return found[-1] if found else None


def _regex_fallback(text: str):
    counts = Counter()
    for tool in KNOWN_TOOLS:
        counts[tool] = len(re.findall(rf"\b{tool}\b", text))
    return {k: v for k, v in counts.items() if v > 0}


def summarize(text: str) -> dict:
    tokens = _extract_tokens(text)
    events = extract_events(text)
    if events:
        calls = Counter()
        fails = Counter()
        for e in events:
            calls[e["tool"]] += 1
            if e["is_error"]:
                fails[e["tool"]] += 1
        return {
            "parser": "structured",
            "total_calls": len(events),
            "calls_by_tool": dict(calls),
            "failures_by_tool": dict(fails),
            "tokens": tokens,
        }
    return {
        "parser": "regex",
        "total_calls": None,
        "calls_by_tool": _regex_fallback(text),
        "failures_by_tool": {},
        "tokens": tokens,
    }


def run_stats(text: str) -> dict:
    """Wall time and token totals from an opencode NDJSON run log.

    Sums every step_finish part's tokens (output / reasoning / input /
    cache read / cache write) and spans the event timestamps (ms).
    """
    out = reas = inp = cr = cw = 0
    steps = 0
    ts = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        t = ev.get("timestamp")
        if isinstance(t, (int, float)):
            ts.append(t)
        if ev.get("type") == "step_finish":
            tok = (ev.get("part") or {}).get("tokens") or {}
            out += tok.get("output", 0) or 0
            reas += tok.get("reasoning", 0) or 0
            inp += tok.get("input", 0) or 0
            cache = tok.get("cache") or {}
            cr += cache.get("read", 0) or 0
            cw += cache.get("write", 0) or 0
            steps += 1
    elapsed = (max(ts) - min(ts)) / 1000.0 if ts else None
    return {
        "steps": steps,
        "elapsed_seconds": round(elapsed, 1) if elapsed is not None else None,
        "tokens": {
            "output": out,
            "reasoning": reas,
            "generated": out + reas,
            "input": inp,
            "cache_read": cr,
            "cache_write": cw,
        },
    }


def run_stats_from_session(db_path: str, sandbox_dir: str) -> dict | None:
    """Recover run stats from the opencode session row (opencode.db) for a sandbox.

    Fallback for older runs whose report predates run_stats: the session row
    still carries tokens and the time span.
    """
    import sqlite3

    try:
        con = sqlite3.connect(db_path)
    except Exception:  # noqa: BLE001
        return None
    try:
        row = con.execute(
            "select time_created, time_updated, tokens_input, tokens_output,"
            " tokens_reasoning, tokens_cache_read, tokens_cache_write from session"
            " where directory = ? order by time_created desc limit 1",
            (sandbox_dir,)).fetchone()
    except Exception:  # noqa: BLE001
        return None
    finally:
        con.close()
    if not row:
        return None
    tc, tu, ti, to, tr, tcr, tcw = row
    return {
        "steps": None,
        "elapsed_seconds": round(max(0, tu - tc) / 1000.0, 1),
        "tokens": {
            "output": to or 0,
            "reasoning": tr or 0,
            "generated": (to or 0) + (tr or 0),
            "input": ti or 0,
            "cache_read": tcr or 0,
            "cache_write": tcw or 0,
        },
        "source": "opencode.db",
    }
