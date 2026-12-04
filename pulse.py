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
from datetime import datetime
from pathlib import Path

DEFAULT_DB = Path.home() / ".hermes/plugin-data/call-cli/tasks.sqlite3"
LIVE = {"queued", "running", "waiting_reply"}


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--recent", type=int, default=0)
    ap.add_argument("--window", type=int, default=900)
    a = ap.parse_args()

    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    rows = con.execute("SELECT id, data FROM tasks ORDER BY rowid DESC").fetchall()
    tasks = []
    for tid, raw in rows:
        d = json.loads(raw)
        if d.get("state") in LIVE or (a.recent and len(tasks) < a.recent):
            tasks.append((tid, d))

    todo = []
    for tid, d in tasks:
        ev = [json.loads(r[0]).get("kind", "?") for r in
              con.execute("SELECT data FROM events WHERE task=?", (tid,))]
        texts = [json.loads(r[0]).get("text", "") for r in
                 con.execute("SELECT data FROM events WHERE task=? AND data LIKE '%completed%'", (tid,))]
        tools = Counter(t.split()[1] for t in texts if t.startswith("call_") and len(t.split()) > 2)
        cwd = d.get("reservation", {}).get("cwd") or d.get("cwd")
        todo.append((tid, d, ev, tools, cwd))

    with ThreadPoolExecutor(max_workers=4) as pool:
        written = list(pool.map(lambda x: files_written(x[4], a.window), todo))

    for (tid, d, ev, tools, cwd), n in zip(todo, written):
        secs = elapsed(d)
        age = f"{secs / 60:.0f}m" if secs is not None else "?"
        kinds = Counter(ev)
        top = ",".join(f"{k}:{v}" for k, v in kinds.most_common(3)) or "-"
        tl = ",".join(f"{k}:{v}" for k, v in tools.most_common(3)) or "-"
        flag = ""
        if d.get("state") == "running" and n == 0 and kinds.get("tool", 0) > 20:
            flag = "  <-- tool churn, nothing written: steer or cancel"
        print(f"{tid} {d.get('state'):<13} {age:>5} events[{top}] tools[{tl}] "
              f"files_written_{a.window // 60}m={n}\n    cwd={cwd}{flag}")


if __name__ == "__main__":
    main()
