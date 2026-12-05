#!/usr/bin/env python3
"""One line per live dispatch: what it is actually doing, not what it says.

Reading a full event stream costs context; a report costs more. This prints the
process shape instead - event kinds since the task started, which tools fired,
and whether any file in its cwd was written recently - so the coordinator can
calibrate (steer, wait, cancel) from one line.

Usage: pulse.py [--db PATH] [--recent N] [--window SEC]
"""
import argparse
import calendar
import json
import os
import sqlite3
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

try:
    from .events import EDIT_TOOL_KINDS, TOOL_KINDS, is_progress_stage, parse_tool_event
except ImportError:
    from events import EDIT_TOOL_KINDS, TOOL_KINDS, is_progress_stage, parse_tool_event

DEFAULT_DB = Path.home() / ".hermes/plugin-data/call-cli/tasks.sqlite3"
LIVE = {"queued", "running", "waiting_reply"}
BUSY_TIMEOUT_MS = 15000
PROCESS_SHAPE_MAX_BYTES = 450
ISOLATION_CHECKOUT_GRACE_S = 10


def _is_shared_cwd(cwd):
    if not cwd:
        return False
    resolved = os.path.realpath(os.path.expanduser(cwd))
    shared = {
        os.path.realpath(os.path.expanduser("~/.hermes/cache/scratch")),
        os.path.realpath(tempfile.gettempdir()),
        os.path.realpath("/tmp"),
        os.path.realpath("/private/tmp"),
    }
    return resolved in shared


def files_written(cwd, window, max_depth=4, max_entries=2000, *, min_mtime=None, now=None, allow_shared=False):
    """Count files touched under cwd in the window (bounded walk, skips .git)."""
    if not cwd or (not allow_shared and _is_shared_cwd(cwd)) or not os.path.isdir(cwd):
        return -1
    ref_now = time.time() if now is None else now
    cutoff = ref_now - window
    if min_mtime is not None:
        cutoff = max(cutoff, min_mtime)
    base = os.path.normpath(cwd)
    n = 0
    entries = 0
    dir_steps = 0
    for root, dirs, names in os.walk(base):
        rel = os.path.relpath(root, base)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if max_depth is not None and depth >= max_depth:
            dirs[:] = []
        else:
            kept = [d for d in dirs if d not in {".git", "__pycache__", "node_modules"}]
            if max_entries is not None:
                dirs[:] = kept[:max(0, max_entries - dir_steps)]
            else:
                dirs[:] = kept
        if depth > 0:
            dir_steps += 1
            if max_entries is not None and dir_steps > max_entries:
                dirs[:] = []
                break
        for name in names:
            if max_entries is not None and entries >= max_entries:
                return n
            entries += 1
            try:
                if os.stat(os.path.join(root, name)).st_mtime > cutoff:
                    n += 1
            except OSError:
                pass
    return n


def _started_at_ts(data):
    if not isinstance(data, dict):
        return None
    identity = data.get("runner_identity")
    if not isinstance(identity, dict):
        return None
    started = identity.get("started_at", "")
    if not isinstance(started, str) or not started:
        return None
    try:  # runner stamps started_at in UTC; mktime would read it as local time
        return calendar.timegm(time.strptime(started, "%a %b %d %H:%M:%S %Y"))
    except (ValueError, OverflowError):
        return None


def elapsed(data, *, now=None):
    started_ts = _started_at_ts(data)
    if started_ts is None:
        return None
    ref = time.time() if now is None else now
    return ref - started_ts


def _task_files_written(task, cwd, window, *, now=None, max_depth=4, max_entries=2000):
    is_isolated = bool(isinstance(task, dict) and task.get("isolation"))
    min_mtime = None
    if is_isolated:
        started_ts = _started_at_ts(task)
        if started_ts is None:
            return -1
        min_mtime = started_ts + ISOLATION_CHECKOUT_GRACE_S
    return files_written(
        cwd,
        window,
        max_depth=max_depth,
        max_entries=max_entries,
        min_mtime=min_mtime,
        now=now,
        allow_shared=is_isolated,
    )


def _is_numeric_ts(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _effective_kind(kind, name):
    if kind:
        return kind
    if name in TOOL_KINDS:
        return name
    return ""


def _record_label(rec):
    return rec["name"] or rec["kind"] or ("call" if rec["tool_id"] else "")


def summarize_events(events, *, window=900, now=None):
    """Summarize task events while coalescing tool calls and isolating window progress."""
    now = time.time() if now is None else now
    cutoff = now - window
    kinds = Counter()
    tools = Counter()
    tool_calls = {}
    unkeyed_tools = []
    open_unkeyed_stack = []
    window_unattributed_failures = 0
    unattributed_ts_points = []
    window_stages = 0

    for ev in events:
        if not isinstance(ev, dict):
            continue
        kind = ev.get("kind", "?")
        ts = ev.get("ts")
        in_window = (ts >= cutoff) if _is_numeric_ts(ts) else True

        if kind == "stage":
            if ev.get("quiet_notice") is True:
                continue
            kinds["stage"] += 1
            if in_window and is_progress_stage(ev):
                window_stages += 1
            continue

        if kind != "tool":
            kinds[kind] += 1
            continue

        parsed = parse_tool_event(ev.get("text", ""))
        tool_id = parsed["tool_id"]
        if not tool_id:
            if not parsed["label"]:
                st = parsed["status"]
                if st == "in_progress":
                    if open_unkeyed_stack:
                        top = open_unkeyed_stack[-1]
                        top["in_window"] = top["in_window"] or in_window
                        if top["status"] == "pending":
                            top["status"] = "in_progress"
                elif st == "completed":
                    if open_unkeyed_stack:
                        top = open_unkeyed_stack.pop()
                        top["in_window"] = top["in_window"] or in_window
                        top["status"] = "completed"
                elif st == "failed":
                    if open_unkeyed_stack:
                        top = open_unkeyed_stack.pop()
                        top["in_window"] = top["in_window"] or in_window
                        top["status"] = "failed"
                    else:
                        if in_window:
                            window_unattributed_failures += 1
                            if _is_numeric_ts(ts):
                                unattributed_ts_points.append(ts)
                continue
            rec = {
                "tool_id": "",
                "name": parsed["name"],
                "kind": parsed["kind"],
                "status": parsed["status"],
                "in_window": in_window,
            }
            unkeyed_tools.append(rec)
            if rec["status"] not in ("completed", "failed"):
                open_unkeyed_stack.append(rec)
            continue

        rec = tool_calls.get(tool_id)
        if rec is None:
            tool_calls[tool_id] = {
                "tool_id": tool_id,
                "name": parsed["name"],
                "kind": parsed["kind"],
                "status": parsed["status"],
                "in_window": in_window,
            }
        else:
            if parsed["name"]:
                rec["name"] = parsed["name"]
            if parsed["kind"]:
                rec["kind"] = parsed["kind"]
            if parsed["status"]:
                rec["status"] = parsed["status"]
            rec["in_window"] = rec["in_window"] or in_window

    all_tools = list(tool_calls.values()) + unkeyed_tools
    if all_tools:
        kinds["tool"] = len(all_tools)

    window_tool_events = 0
    window_edit_tools = 0
    window_unsettled_tools = sum(1 for rec in open_unkeyed_stack if rec["in_window"])
    for rec in all_tools:
        label = _record_label(rec)
        if label:
            tools[label] += 1
        if rec["in_window"]:
            window_tool_events += 1
            effective_kind = _effective_kind(rec["kind"], rec["name"])
            if effective_kind in EDIT_TOOL_KINDS and rec["status"] != "failed":
                window_edit_tools += 1

    window_unattributed_failure_span_s = (
        round(max(unattributed_ts_points) - min(unattributed_ts_points), 3)
        if window_unattributed_failures > 0 and unattributed_ts_points
        else None
    )

    return {
        "kinds": kinds,
        "tools": tools,
        "window_tool_events": window_tool_events,
        "window_edit_tools": window_edit_tools,
        "window_stages": window_stages,
        "window_unsettled_tools": window_unsettled_tools,
        "window_unattributed_failures": window_unattributed_failures,
        "window_unattributed_failure_span_s": window_unattributed_failure_span_s,
    }


def should_warn_churn(task, summary, files_written_count, *, tool_threshold=20):
    """Warn only for active write-enabled tasks churning on reads without progress."""
    return (
        task.get("state") == "running"
        and task.get("write") is not False
        and files_written_count == 0
        and summary.get("window_edit_tools", 0) == 0
        and summary.get("window_stages", 0) == 0
        and summary.get("window_tool_events", 0) > tool_threshold
    )


def _format_events_kinds(kinds):
    top = kinds.most_common(3)
    if kinds.get("stage", 0) > 0 and all(k != "stage" for k, _ in top):
        top.append(("stage", kinds["stage"]))
    return ",".join(f"{k}:{v}" for k, v in top) or "-"


def _shape_bytes(shape):
    return len(json.dumps(shape, ensure_ascii=False).encode("utf-8"))


def _event_counts_dict(kinds):
    top = list(kinds.most_common(3))
    if kinds.get("stage", 0) > 0 and all(k != "stage" for k, _ in top):
        top.append(("stage", kinds["stage"]))
    return {str(k): int(v) for k, v in top}


def _shorten_tool_names(top_tools, max_len=24):
    shortened = {}
    for name, count in top_tools.items():
        key = name if len(name) <= max_len else name[:max_len - 1] + "…"
        shortened[key] = shortened.get(key, 0) + count
    return shortened


def _fit_last_stage(shape, text, max_bytes):
    if not isinstance(text, str) or not text:
        shape["last_stage"] = text
        return
    shape["last_stage"] = text
    if _shape_bytes(shape) <= max_bytes:
        return
    lo, hi = 0, len(text) - 1
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = (text[:mid].rstrip() + "…") if 0 < mid < len(text) else text[:mid]
        shape["last_stage"] = candidate
        if _shape_bytes(shape) <= max_bytes:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    shape["last_stage"] = best


def build_process_shape(task, events, *, now=None, window=900):
    """Build a bounded 11-key process shape summary for a task and its events."""
    task = task if isinstance(task, dict) else {}
    events = events if isinstance(events, (list, tuple)) else list(events or ())
    ref_now = time.time() if now is None else now
    summary = summarize_events(events, window=window, now=ref_now)
    secs = elapsed(task, now=ref_now)
    elapsed_s = max(0, int(secs)) if secs is not None else None

    non_quiet_exists = False
    last_ts = None
    last_stage = None
    for ev in events:
        if not isinstance(ev, dict) or ev.get("quiet_notice") is True:
            continue
        non_quiet_exists = True
        ts = ev.get("ts")
        if _is_numeric_ts(ts) and (last_ts is None or ts > last_ts):
            last_ts = ts
        if ev.get("kind") == "stage" and is_progress_stage(ev):
            text = " ".join(ev.get("text", "").split())
            if text:
                last_stage = text

    if last_ts is not None:
        idle_s = max(0, int(ref_now - last_ts))
    elif not non_quiet_exists:
        idle_s = elapsed_s
    else:
        idle_s = None

    is_active_local = task.get("device") == "local" and task.get("state") in LIVE
    if is_active_local:
        reservation = task.get("reservation")
        cwd = (reservation.get("cwd") if isinstance(reservation, dict) else None) or task.get("cwd")
        fw = _task_files_written(task, cwd, window, now=ref_now, max_depth=4, max_entries=2000)
        churn_warn = bool(should_warn_churn(task, summary, fw))
    else:
        fw = -1
        churn_warn = False

    shape = {
        "elapsed_s": elapsed_s,
        "idle_s": idle_s,
        "event_counts": _event_counts_dict(summary["kinds"]),
        "top_tools": {str(k): int(v) for k, v in summary["tools"].most_common(3)},
        "window_s": int(window),
        "window_tools": int(summary["window_tool_events"]),
        "window_edits": int(summary["window_edit_tools"]),
        "window_stages": int(summary["window_stages"]),
        "files_written": int(fw),
        "last_stage": last_stage,
        "churn_warn": churn_warn,
    }

    if _shape_bytes(shape) > PROCESS_SHAPE_MAX_BYTES:
        if any(len(k) > 24 for k in shape["top_tools"]):
            shape["top_tools"] = _shorten_tool_names(shape["top_tools"], max_len=24)
        if _shape_bytes(shape) > PROCESS_SHAPE_MAX_BYTES and shape["last_stage"]:
            _fit_last_stage(shape, shape["last_stage"], PROCESS_SHAPE_MAX_BYTES)
        while _shape_bytes(shape) > PROCESS_SHAPE_MAX_BYTES and shape["top_tools"]:
            shape["top_tools"].popitem()
        while _shape_bytes(shape) > PROCESS_SHAPE_MAX_BYTES and shape["event_counts"]:
            shape["event_counts"].popitem()

    return shape


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--recent", type=int, default=0)
    ap.add_argument("--window", type=int, default=900)
    a = ap.parse_args()

    now = time.time()
    db_uri = Path(a.db).resolve().as_uri() + "?mode=ro"
    todo = []
    with closing(sqlite3.connect(db_uri, uri=True, timeout=BUSY_TIMEOUT_MS / 1000)) as con:
        con.execute(f"PRAGMA busy_timeout={int(BUSY_TIMEOUT_MS)}")
        con.execute("PRAGMA query_only=ON")
        rows = con.execute("SELECT id, data FROM tasks ORDER BY rowid DESC").fetchall()
        tasks = []
        for tid, raw in rows:
            d = json.loads(raw)
            if d.get("state") in LIVE or (a.recent and len(tasks) < a.recent):
                tasks.append((tid, d))

        for tid, d in tasks:
            events = [json.loads(r[0]) for r in
                      con.execute("SELECT data FROM events WHERE task=? ORDER BY rowid", (tid,))]
            summary = summarize_events(events, window=a.window, now=now)
            cwd = d.get("reservation", {}).get("cwd") or d.get("cwd")
            todo.append((tid, d, summary, cwd))

    with ThreadPoolExecutor(max_workers=4) as pool:
        written = list(pool.map(lambda x: _task_files_written(x[1], x[3], a.window, now=now), todo))

    for (tid, d, summary, cwd), n in zip(todo, written):
        secs = elapsed(d)
        age = f"{secs / 60:.0f}m" if secs is not None else "?"
        top = _format_events_kinds(summary["kinds"])
        tl = ",".join(f"{k}:{v}" for k, v in summary["tools"].most_common(3)) or "-"
        flag = ""
        if should_warn_churn(d, summary, n):
            flag = "  <-- tool churn, nothing written: steer or cancel"
        print(f"{tid} {d.get('state'):<13} {age:>5} events[{top}] tools[{tl}] "
              f"files_written_{a.window // 60}m={n}\n    cwd={cwd}{flag}")


if __name__ == "__main__":
    main()
