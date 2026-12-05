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


def files_written(cwd, window):
    """Count files touched under cwd in the window (shallow walk, skips .git)."""
    if not cwd or not os.path.isdir(cwd):
        return -1
    cutoff = time.time() - window
    n = 0
    for root, dirs, names in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", "node_modules"}]
        for name in names:
            try:
                if os.stat(os.path.join(root, name)).st_mtime > cutoff:
                    n += 1
            except OSError:
                pass
    return n


def elapsed(data):
    started = data.get("runner_identity", {}).get("started_at", "")
    try:  # runner stamps started_at in UTC; mktime would read it as local time
        return time.time() - calendar.timegm(time.strptime(started, "%a %b %d %H:%M:%S %Y"))
    except (ValueError, OverflowError):
        return None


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
    open_unkeyed = []
    batch_completed = 0
    batch_fail_events = []  # list of (ts, in_window) for bare 'failed' events
    batch_start_ts = None
    window_unattributed_failures = 0
    unattributed_ts_points = []
    window_stages = 0

    def flush_unkeyed_batch():
        nonlocal open_unkeyed, batch_completed, batch_fail_events, batch_start_ts, window_unattributed_failures
        if not open_unkeyed:
            batch_completed = 0
            batch_fail_events = []
            batch_start_ts = None
            return
        total = len(open_unkeyed)
        n_fail = len(batch_fail_events)
        if n_fail == 0:
            if batch_completed >= total:
                for item in open_unkeyed:
                    item["status"] = "completed"
        elif n_fail >= total and batch_completed == 0:
            for item in open_unkeyed:
                item["status"] = "failed"
        else:
            signatures = {(_effective_kind(item["kind"], item["name"]), item["in_window"]) for item in open_unkeyed}
            if len(signatures) == 1:
                fail_n = min(n_fail, total)
                for item in open_unkeyed[:fail_n]:
                    item["status"] = "failed"
                for item in open_unkeyed[fail_n:fail_n + batch_completed]:
                    item["status"] = "completed"
            else:
                # Mixed concurrent unkeyed batch with partial failure: do NOT blindly merge.
                for item in open_unkeyed:
                    item["status"] = "unsettled"
                for f_ts, f_in_window in batch_fail_events:
                    if f_in_window:
                        window_unattributed_failures += 1
                        if _is_numeric_ts(f_ts):
                            unattributed_ts_points.append(f_ts)
                            if _is_numeric_ts(batch_start_ts):
                                unattributed_ts_points.append(batch_start_ts)
        open_unkeyed = []
        batch_completed = 0
        batch_fail_events = []
        batch_start_ts = None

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
                    if len(open_unkeyed) == 1:
                        open_unkeyed[0]["in_window"] = open_unkeyed[0]["in_window"] or in_window
                        if open_unkeyed[0]["status"] == "pending":
                            open_unkeyed[0]["status"] = "in_progress"
                elif st == "completed":
                    if open_unkeyed:
                        if len(open_unkeyed) == 1:
                            open_unkeyed[0]["in_window"] = open_unkeyed[0]["in_window"] or in_window
                        batch_completed += 1
                        if batch_completed + len(batch_fail_events) >= len(open_unkeyed):
                            flush_unkeyed_batch()
                elif st == "failed":
                    if open_unkeyed:
                        if len(open_unkeyed) == 1:
                            open_unkeyed[0]["in_window"] = open_unkeyed[0]["in_window"] or in_window
                        batch_fail_events.append((ts, in_window))
                        if batch_completed + len(batch_fail_events) >= len(open_unkeyed):
                            flush_unkeyed_batch()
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
                open_unkeyed.append(rec)
                if _is_numeric_ts(ts) and (batch_start_ts is None or ts < batch_start_ts):
                    batch_start_ts = ts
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

    flush_unkeyed_batch()

    all_tools = list(tool_calls.values()) + unkeyed_tools
    if all_tools:
        kinds["tool"] = len(all_tools)

    window_tool_events = 0
    window_edit_tools = 0
    window_unsettled_tools = 0
    for rec in all_tools:
        label = _record_label(rec)
        if label:
            tools[label] += 1
        if rec["in_window"]:
            window_tool_events += 1
            if rec["status"] == "unsettled":
                window_unsettled_tools += 1
            effective_kind = _effective_kind(rec["kind"], rec["name"])
            if effective_kind in EDIT_TOOL_KINDS and rec["status"] not in ("failed", "unsettled"):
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
        written = list(pool.map(lambda x: files_written(x[3], a.window), todo))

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
