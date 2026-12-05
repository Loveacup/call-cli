import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import bridge
import events
import oar_backend
import pulse
from origin import Origin

PULSE = Path(__file__).with_name("pulse.py")


def _make_pulse_db(db_path, tasks_and_events):
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)")
    con.execute("CREATE TABLE events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))")
    for tid, task_data, ev_list in tasks_and_events:
        con.execute("INSERT INTO tasks VALUES (?,?,?)", (tid, "o", json.dumps(task_data)))
        for idx, ev in enumerate(ev_list, 1):
            token = ev.get("token", f"1:{idx}")
            con.execute("INSERT INTO events VALUES (?,?,?)", (tid, token, json.dumps(ev)))
    con.commit()
    con.close()


class PulseTest(unittest.TestCase):
    def test_flags_tool_churn_when_nothing_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.sqlite3"
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)")
            con.execute("CREATE TABLE events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))")
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(time.time() - 120))
            data = {"state": "running", "cwd": str(cwd),
                    "runner_identity": {"started_at": started}}
            con.execute("INSERT INTO tasks VALUES (?,?,?)", ("t1", "o", json.dumps(data)))
            for i in range(25):
                con.execute("INSERT INTO events VALUES (?,?,?)", (
                    "t1", f"1:{i}",
                    json.dumps({"kind": "tool", "text": f"call_{i} read_file read completed"})))
            con.commit()
            con.close()

            out = subprocess.run([sys.executable, str(PULSE), "--db", str(db)],
                                 capture_output=True, text=True, check=True).stdout

        self.assertIn("t1 running", out)
        self.assertIn("read_file:25", out)
        self.assertIn("files_written_15m=0", out)
        self.assertIn(f"cwd={cwd}", out)
        self.assertIn("steer or cancel", out)

    def test_reads_legacy_reservation_cwd_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.sqlite3"
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            (cwd / "probe.txt").write_text("ok")
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)")
            con.execute("CREATE TABLE events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))")
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(time.time() - 120))
            data = {"state": "running", "reservation": {"cwd": str(cwd)},
                    "runner_identity": {"started_at": started}}
            con.execute("INSERT INTO tasks VALUES (?,?,?)", ("t2", "o", json.dumps(data)))
            con.commit()
            con.close()

            out = subprocess.run([sys.executable, str(PULSE), "--db", str(db)],
                                 capture_output=True, text=True, check=True).stdout

        self.assertIn("t2 running", out)
        self.assertIn(f"cwd={cwd}", out)
        self.assertIn("files_written_15m=1", out)
        self.assertNotIn("steer or cancel", out)


class ToolParsingTests(unittest.TestCase):
    def test_existing_event_constants_preserved_and_edit_kinds_added(self):
        self.assertEqual(events.TOOL_STATUSES, frozenset({"pending", "in_progress", "completed", "failed"}))
        self.assertEqual(events.SUBSTANTIVE_EVENT_KINDS, frozenset({"stage", "question", "skill", "answer"}))
        self.assertEqual(
            events.TOOL_KINDS,
            frozenset({"read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode", "other"}),
        )
        self.assertEqual(events.EDIT_TOOL_KINDS, frozenset({"edit", "delete", "move"}))

    def test_parse_tool_event_across_all_clis(self):
        cases = [
            # OMP (no tool_id; kind/name on pending; bare status follow-ups)
            ("read pending", {"tool_id": "", "name": "", "kind": "read", "status": "pending", "label": "read"}),
            ("search pending", {"tool_id": "", "name": "", "kind": "search", "status": "pending", "label": "search"}),
            ("execute pending", {"tool_id": "", "name": "", "kind": "execute", "status": "pending", "label": "execute"}),
            ("todo think pending", {"tool_id": "", "name": "todo", "kind": "think", "status": "pending", "label": "todo"}),
            ("wait other pending", {"tool_id": "", "name": "wait", "kind": "other", "status": "pending", "label": "wait"}),
            ("edit edit pending", {"tool_id": "", "name": "edit", "kind": "edit", "status": "pending", "label": "edit"}),
            ("edit pending", {"tool_id": "", "name": "", "kind": "edit", "status": "pending", "label": "edit"}),
            ("in_progress", {"tool_id": "", "name": "", "kind": "", "status": "in_progress", "label": ""}),
            ("completed", {"tool_id": "", "name": "", "kind": "", "status": "completed", "label": ""}),
            ("failed", {"tool_id": "", "name": "", "kind": "", "status": "failed", "label": ""}),
            ("pending", {"tool_id": "", "name": "", "kind": "", "status": "pending", "label": ""}),
            # Pi (2 tokens: call_<id>|fc_<id> and call_<id>|ctc_<id>/N)
            (
                "call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df pending",
                {
                    "tool_id": "call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df",
                    "name": "",
                    "kind": "",
                    "status": "pending",
                    "label": "call",
                },
            ),
            (
                "call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/1 in_progress",
                {
                    "tool_id": "call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/1",
                    "name": "",
                    "kind": "",
                    "status": "in_progress",
                    "label": "call",
                },
            ),
            (
                "call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/2 completed",
                {
                    "tool_id": "call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/2",
                    "name": "",
                    "kind": "",
                    "status": "completed",
                    "label": "call",
                },
            ),
            # Kiro (tooluse_* 1/2/3/4 tokens and toolu_bdrk_*)
            ("tooluse_HZ00VkMdY5s4rizKXl6gmJ", {"tool_id": "tooluse_HZ00VkMdY5s4rizKXl6gmJ", "name": "", "kind": "", "status": "", "label": "call"}),
            ("tooluse_mRVGe5xppy7Xe9fkJX7zue read", {"tool_id": "tooluse_mRVGe5xppy7Xe9fkJX7zue", "name": "", "kind": "read", "status": "", "label": "read"}),
            ("tooluse_mRVGe5xppy7Xe9fkJX7zue read completed", {"tool_id": "tooluse_mRVGe5xppy7Xe9fkJX7zue", "name": "", "kind": "read", "status": "completed", "label": "read"}),
            ("tooluse_HZ00VkMdY5s4rizKXl6gmJ other completed", {"tool_id": "tooluse_HZ00VkMdY5s4rizKXl6gmJ", "name": "", "kind": "other", "status": "completed", "label": "other"}),
            ("tooluse_Zu6GbObcSmrd2HIb1FQXhP write edit failed", {"tool_id": "tooluse_Zu6GbObcSmrd2HIb1FQXhP", "name": "write", "kind": "edit", "status": "failed", "label": "write"}),
            ("toolu_bdrk_011ZYMo9aqSJV4Q5PoZG51TY execute completed", {"tool_id": "toolu_bdrk_011ZYMo9aqSJV4Q5PoZG51TY", "name": "", "kind": "execute", "status": "completed", "label": "execute"}),
            # Codex (1-3 tokens)
            ("call_YJBYBH0WmCG8MyFOht4caf4k execute in_progress", {"tool_id": "call_YJBYBH0WmCG8MyFOht4caf4k", "name": "", "kind": "execute", "status": "in_progress", "label": "execute"}),
            ("call_YJBYBH0WmCG8MyFOht4caf4k execute", {"tool_id": "call_YJBYBH0WmCG8MyFOht4caf4k", "name": "", "kind": "execute", "status": "", "label": "execute"}),
            ("call_YJBYBH0WmCG8MyFOht4caf4k execute completed", {"tool_id": "call_YJBYBH0WmCG8MyFOht4caf4k", "name": "", "kind": "execute", "status": "completed", "label": "execute"}),
            ("call_DGWAgrpceNGOThkFnqoJjxeT completed", {"tool_id": "call_DGWAgrpceNGOThkFnqoJjxeT", "name": "", "kind": "", "status": "completed", "label": "call"}),
            ("call_DGWAgrpceNGOThkFnqoJjxeT", {"tool_id": "call_DGWAgrpceNGOThkFnqoJjxeT", "name": "", "kind": "", "status": "", "label": "call"}),
            # AGY (4 tokens)
            ("call_13933290722940178197 write_file edit in_progress", {"tool_id": "call_13933290722940178197", "name": "write_file", "kind": "edit", "status": "in_progress", "label": "write_file"}),
            ("call_9755687680932106439 read_file read completed", {"tool_id": "call_9755687680932106439", "name": "read_file", "kind": "read", "status": "completed", "label": "read_file"}),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(events.parse_tool_event(raw), expected)

        self.assertEqual(events.parse_tool_event(""), {"tool_id": "", "name": "", "kind": "", "status": "", "label": ""})
        self.assertEqual(events.parse_tool_event(None), {"tool_id": "", "name": "", "kind": "", "status": "", "label": ""})


class PulseCrossCliAndChurnTests(unittest.TestCase):
    def _task(self, cwd, *, agent="omp", write=True, state="running"):
        started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(time.time() - 120))
        return {
            "state": state,
            "agent": agent,
            "write": write,
            "cwd": str(cwd),
            "runner_identity": {"started_at": started},
        }

    def test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.sqlite3"
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            now = time.time()

            omp_events = [
                {"kind": "tool", "text": "read pending", "ts": now - 30},
                {"kind": "tool", "text": "in_progress", "ts": now - 29},
                {"kind": "tool", "text": "completed", "ts": now - 28},
                {"kind": "tool", "text": "todo think pending", "ts": now - 25},
                {"kind": "tool", "text": "in_progress", "ts": now - 24},
                {"kind": "tool", "text": "completed", "ts": now - 23},
            ]
            pi_events = [
                {"kind": "tool", "text": "call_p1|fc_f1 pending", "ts": now - 20},
                {"kind": "tool", "text": "call_p1|fc_f1 in_progress", "ts": now - 19},
                {"kind": "tool", "text": "call_p1|fc_f1 completed", "ts": now - 18},
                {"kind": "tool", "text": "call_p2|ctc_c2/1 in_progress", "ts": now - 15},
                {"kind": "tool", "text": "call_p2|ctc_c2/1 completed", "ts": now - 14},
            ]
            kiro_events = [
                {"kind": "tool", "text": "tooluse_k1 read", "ts": now - 20},
                {"kind": "tool", "text": "tooluse_k1 read completed", "ts": now - 19},
                {"kind": "tool", "text": "tooluse_k2", "ts": now - 18},
                {"kind": "tool", "text": "tooluse_k2 other completed", "ts": now - 17},
                {"kind": "tool", "text": "tooluse_k3 write edit failed", "ts": now - 16},
                {"kind": "tool", "text": "toolu_bdrk_k4 execute completed", "ts": now - 15},
            ]
            codex_events = [
                {"kind": "tool", "text": "call_c1 execute in_progress", "ts": now - 20},
                {"kind": "tool", "text": "call_c1 execute", "ts": now - 19},
                {"kind": "tool", "text": "call_c1 execute completed", "ts": now - 18},
                {"kind": "tool", "text": "call_c2 in_progress", "ts": now - 17},
                {"kind": "tool", "text": "call_c2 completed", "ts": now - 16},
            ]
            agy_events = [
                {"kind": "started", "text": "local/agy", "ts": now - 100},
                {"kind": "stage", "text": "Coordinator review requested: quiet", "quiet_notice": True, "ts": now - 90},
                {"kind": "stage", "text": "Coordinator review requested: quiet", "quiet_notice": True, "ts": now - 80},
                {"kind": "stage", "text": "Coordinator review requested: quiet", "quiet_notice": True, "ts": now - 70},
                {"kind": "stage", "text": "Phase 1 analyzed", "ts": now - 60},
                {"kind": "stage", "text": "Phase 2 implementing", "ts": now - 50},
            ]
            for i in range(5):
                agy_events.append({"kind": "tool", "text": f"call_a{i} read_file read in_progress", "ts": now - 40 + i})
                agy_events.append({"kind": "tool", "text": f"call_a{i} read_file read completed", "ts": now - 39 + i})
            for i in range(4):
                agy_events.append({"kind": "answer", "text": f"note {i}", "ts": now - 30 + i})
            for i in range(3):
                agy_events.append({"kind": "diagnostic", "text": f"diag {i}", "ts": now - 20 + i})

            _make_pulse_db(db, [
                ("t_omp", self._task(cwd, agent="omp"), omp_events),
                ("t_pi", self._task(cwd, agent="pi"), pi_events),
                ("t_kiro", self._task(cwd, agent="kiro"), kiro_events),
                ("t_codex", self._task(cwd, agent="codex"), codex_events),
                ("t_agy", self._task(cwd, agent="agy"), agy_events),
            ])

            out = subprocess.run([sys.executable, str(PULSE), "--db", str(db), "--recent", "10"],
                                 capture_output=True, text=True, check=True).stdout

        self.assertNotIn("tools[-]", out)
        self.assertIn("t_omp", out)
        self.assertRegex(out, r"t_omp running .* events\[tool:2\] tools\[read:1,todo:1\]")
        self.assertRegex(out, r"t_pi running .* events\[tool:2\] tools\[call:2\]")
        self.assertRegex(out, r"t_kiro running .* events\[tool:4\] tools\[")
        self.assertRegex(out, r"t_codex running .* events\[tool:2\] tools\[execute:1,call:1\]")
        self.assertRegex(out, r"t_agy running .* events\[tool:5,answer:4,diagnostic:3,stage:2\] tools\[read_file:5\]")

    def test_conditional_churn_warning_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cwd_empty = tmp_path / "empty"
            cwd_empty.mkdir()
            cwd_written = tmp_path / "written"
            cwd_written.mkdir()
            (cwd_written / "out.py").write_text("x = 1\n")

            now = time.time()
            read_25 = [{"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i} for i in range(25)]

            # 1. write=False long-running task -> 0 warnings
            ro_events = list(read_25)

            # 2. write=True churn: >20 reads in window, quiet_notice stage in window,
            #    stale out-of-window real stage + edit, failed edit in window, 0 files written -> 1 warning
            churn_events = [
                {"kind": "stage", "text": "Old stage", "ts": now - 2000},
                {"kind": "tool", "text": "call_old_edit write_file edit completed", "ts": now - 1900},
                {"kind": "stage", "text": "Quiet notice", "quiet_notice": True, "ts": now - 100},
                {"kind": "tool", "text": "tooluse_fail write edit failed", "ts": now - 5},
                *read_25,
            ]

            # 3. write=True with recent real stage in window -> 0 warnings
            stage_events = [
                *read_25,
                {"kind": "stage", "text": "Synthesizing findings", "ts": now - 10},
            ]

            # 4a. write=True with recent OMP edit tool call in window -> 0 warnings
            omp_read_25 = [{"kind": "tool", "text": "read pending", "ts": now - 60 + i} for i in range(25)]
            omp_edit_events = [
                *omp_read_25,
                {"kind": "tool", "text": "edit edit pending", "ts": now - 5},
            ]

            # 4b. write=True with recent AGY edit tool call in window -> 0 warnings
            agy_edit_events = [
                *read_25,
                {"kind": "tool", "text": "call_edit1 edit_file edit completed", "ts": now - 5},
            ]

            # 5. write=True with recent file written on disk -> 0 warnings
            file_written_events = list(read_25)

            db = tmp_path / "churn.sqlite3"
            _make_pulse_db(db, [
                ("ro_task", self._task(cwd_empty, agent="omp", write=False), ro_events),
                ("churn_task", self._task(cwd_empty, agent="agy", write=True), churn_events),
                ("stage_task", self._task(cwd_empty, agent="agy", write=True), stage_events),
                ("omp_edit_task", self._task(cwd_empty, agent="omp", write=True), omp_edit_events),
                ("agy_edit_task", self._task(cwd_empty, agent="agy", write=True), agy_edit_events),
                ("written_task", self._task(cwd_written, agent="agy", write=True), file_written_events),
            ])

            out = subprocess.run([sys.executable, str(PULSE), "--db", str(db), "--window", "900"],
                                 capture_output=True, text=True, check=True).stdout

        lines = out.strip().splitlines()
        warn_lines = [line for line in lines if "steer or cancel" in line]
        self.assertEqual(len(warn_lines), 1, f"Expected exactly 1 warning, got:\n{out}")
        churn_idx = next(i for i, line in enumerate(lines) if line.startswith("churn_task "))
        self.assertIn("steer or cancel", lines[churn_idx + 1])

    def test_summarize_events_legacy_ts_and_should_warn_churn_unit(self):
        now = 1_800_000_000.0
        legacy_reads = [{"kind": "tool", "text": f"call_l{i} read_file read completed"} for i in range(21)]
        summary = pulse.summarize_events(legacy_reads, window=900, now=now)
        self.assertEqual(summary["window_tool_events"], 21)
        self.assertEqual(summary["window_edit_tools"], 0)
        self.assertEqual(summary["window_stages"], 0)
        self.assertTrue(pulse.should_warn_churn({"state": "running", "write": True}, summary, 0))
        self.assertFalse(pulse.should_warn_churn({"state": "running", "write": False}, summary, 0))
        self.assertFalse(pulse.should_warn_churn({"state": "running", "write": True}, summary, 1))
        self.assertFalse(pulse.should_warn_churn({"state": "running", "write": True}, summary, -1))

        # Coalesced edit where follow-up drops kind
        coalesced_edit = pulse.summarize_events([
            *[{"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 10} for i in range(21)],
            {"kind": "tool", "text": "call_e1 write_file edit in_progress", "ts": now - 5},
            {"kind": "tool", "text": "call_e1 completed", "ts": now - 4},
        ], window=900, now=now)
        self.assertEqual(coalesced_edit["window_edit_tools"], 1)
        self.assertFalse(pulse.should_warn_churn({"state": "running", "write": True}, coalesced_edit, 0))


class StoreTsAndWalTests(unittest.TestCase):
    def setUp(self):
        self.origin = Origin("default", "s1", "k1", "cli", "", "")

    def test_event_and_finish_turn_persist_wall_clock_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ts.sqlite3"
            store = bridge.Store(db_path)
            task = store.create(self.origin, "local", "omp", tmp, "inspect", False)
            store.claim_launch(task["id"], 1, 1)
            store.update(task["id"], state="running")

            before_ev = time.time()
            store.event(task["id"], "1:1", "tool", "read pending", turn=1)
            after_ev = time.time()

            before_fin = time.time()
            store.finish_turn(task["id"], 1, "completed", 0, "end_turn", text="done")
            after_fin = time.time()

            with store.ro_connect() as db:
                rows = [json.loads(r[0]) for r in db.execute(
                    "SELECT data FROM events WHERE task=? ORDER BY rowid", (task["id"],)
                ).fetchall()]

        self.assertEqual(len(rows), 2)
        ev_ts = rows[0].get("ts")
        fin_ts = rows[1].get("ts")
        self.assertIs(type(ev_ts), float)
        self.assertIs(type(fin_ts), float)
        self.assertGreater(ev_ts, 1_700_000_000)
        self.assertGreater(fin_ts, 1_700_000_000)
        self.assertTrue(before_ev <= ev_ts <= after_ev, f"ev_ts={ev_ts} outside [{before_ev}, {after_ev}]")
        self.assertTrue(before_fin <= fin_ts <= after_fin, f"fin_ts={fin_ts} outside [{before_fin}, {after_fin}]")

    def test_new_store_sets_wal_once_and_preserves_existing_delete_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wal_path = tmp_path / "wal.sqlite3"
            del_path = tmp_path / "existing_delete.sqlite3"

            real_connect = sqlite3.connect
            traces = []

            def tracing_connect(*args, **kwargs):
                conn = real_connect(*args, **kwargs)
                conn.set_trace_callback(traces.append)
                return conn

            with closing(real_connect(del_path)) as init_db:
                init_db.execute("PRAGMA journal_mode=DELETE")
                init_db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)")
                init_db.execute("CREATE TABLE IF NOT EXISTS events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))")
                init_db.commit()

            with patch.object(bridge.sqlite3, "connect", side_effect=tracing_connect):
                wal_store = bridge.Store(wal_path)
                init_jm = [s for s in traces if "journal_mode" in s.lower()]
                self.assertEqual(len(init_jm), 1, f"Expected 1 PRAGMA journal_mode on new Store, got {init_jm}")

                traces.clear()
                with wal_store.connect() as db:
                    db.execute("SELECT 1").fetchall()
                with wal_store.connect() as db:
                    db.execute("SELECT 1").fetchall()
                reopened = bridge.Store(wal_path)
                repeat_jm = [s for s in traces if "journal_mode" in s.lower()]
                self.assertEqual(repeat_jm, [], f"Repeated connect/reopen ran journal_mode: {repeat_jm}")
                with reopened.ro_connect() as db:
                    mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")

                traces.clear()
                del_store = bridge.Store(del_path)
                del_jm = [s for s in traces if "journal_mode" in s.lower()]
                self.assertEqual(del_jm, [], f"Existing delete DB ran journal_mode: {del_jm}")
                with del_store.ro_connect() as db:
                    del_mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(del_mode.lower(), "delete")

    def test_connect_and_ro_connect_set_busy_timeout_15000(self):
        self.assertEqual(getattr(bridge, "BUSY_TIMEOUT_MS", None), 15000)
        with tempfile.TemporaryDirectory() as tmp:
            store = bridge.Store(Path(tmp) / "bt.sqlite3")
            with store.connect() as db:
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 15000)
            with store.ro_connect() as db:
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 15000)
                self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)

    def test_discriminative_reader_transaction_delete_locks_wal_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            del_path = tmp_path / "delete.sqlite3"
            wal_path = tmp_path / "wal.sqlite3"

            with closing(sqlite3.connect(del_path)) as init_db:
                init_db.execute("PRAGMA journal_mode=DELETE")
                init_db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)")
                init_db.execute("CREATE TABLE IF NOT EXISTS events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))")
                init_db.commit()

            with patch.object(bridge, "BUSY_TIMEOUT_MS", 200, create=True):
                del_store = bridge.Store(del_path)
                t_del = del_store.create(self.origin, "local", "omp", tmp, "delete lock probe", False)
                del_reader = sqlite3.connect(del_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)
                try:
                    del_reader.execute("PRAGMA query_only=ON")
                    del_reader.execute("BEGIN")
                    del_reader.execute("SELECT id FROM tasks").fetchall()
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        del_store.event(t_del["id"], "1:1", "tool", "read pending", turn=1)
                finally:
                    try:
                        del_reader.rollback()
                    finally:
                        del_reader.close()

                wal_store = bridge.Store(wal_path)
                t_wal = wal_store.create(self.origin, "local", "omp", tmp, "wal lock probe", False)
                wal_reader = sqlite3.connect(wal_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)
                try:
                    wal_reader.execute("PRAGMA query_only=ON")
                    wal_reader.execute("BEGIN")
                    wal_reader.execute("SELECT id FROM tasks").fetchall()
                    seq = wal_store.event(t_wal["id"], "1:1", "tool", "read pending", turn=1)
                    self.assertTrue(seq)
                finally:
                    try:
                        wal_reader.rollback()
                    finally:
                        wal_reader.close()

                evs = wal_store.events(t_wal["id"], self.origin)
                self.assertEqual(len(evs), 1)
                self.assertEqual(evs[0]["text"], "read pending")


class ProcessShapeTests(unittest.TestCase):
    EXPECTED_KEYS = {
        "elapsed_s",
        "idle_s",
        "event_counts",
        "top_tools",
        "window_s",
        "window_tools",
        "window_edits",
        "window_stages",
        "files_written",
        "last_stage",
        "churn_warn",
    }

    def test_build_process_shape_exact_11_keys_and_no_state_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            (cwd / "out.txt").write_text("ok\n")
            now = time.time()
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(now - 120))
            task = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(cwd),
                "runner_identity": {"started_at": started},
            }
            ev = [
                {"kind": "started", "text": "local/agy", "ts": now - 115},
                {"kind": "stage", "text": "analyzing", "ts": now - 90},
                {"kind": "tool", "text": "call_1 read_file read completed", "ts": now - 70},
                {"kind": "tool", "text": "call_2 write_file edit completed", "ts": now - 50},
                {"kind": "answer", "text": "draft", "ts": now - 40},
                {"kind": "stage", "text": "implementing", "ts": now - 20},
            ]

            shape = pulse.build_process_shape(task, ev, now=now, window=900)

        self.assertEqual(set(shape.keys()), self.EXPECTED_KEYS)
        self.assertNotIn("state", shape)
        self.assertGreaterEqual(shape["elapsed_s"], 115)
        self.assertLessEqual(shape["elapsed_s"], 135)
        self.assertGreaterEqual(shape["idle_s"], 15)
        self.assertLessEqual(shape["idle_s"], 30)
        self.assertEqual(shape["window_s"], 900)
        self.assertEqual(shape["window_tools"], 2)
        self.assertEqual(shape["window_edits"], 1)
        self.assertEqual(shape["window_stages"], 2)
        self.assertEqual(shape["files_written"], 1)
        self.assertEqual(shape["last_stage"], "implementing")
        self.assertIs(shape["churn_warn"], False)
        self.assertTrue(shape["event_counts"])
        if isinstance(shape["event_counts"], dict):
            self.assertEqual(shape["event_counts"].get("stage"), 2)
            self.assertEqual(shape["event_counts"].get("tool"), 2)
        self.assertTrue(shape["top_tools"])
        if isinstance(shape["top_tools"], dict):
            self.assertEqual(shape["top_tools"].get("read_file"), 1)
            self.assertEqual(shape["top_tools"].get("write_file"), 1)
        else:
            serialized = json.dumps(shape["top_tools"], ensure_ascii=False)
            self.assertIn("read_file", serialized)
            self.assertIn("write_file", serialized)

    def test_build_process_shape_hard_450_utf8_byte_cap_with_cjk_and_long_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            now = time.time()
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(now - 200))
            task = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(cwd),
                "runner_identity": {"started_at": started},
            }
            tool_a = "tool_alpha_" + "a" * 59
            tool_b = "tool_bravo_" + "b" * 59
            tool_c = "tool_charlie_" + "c" * 57
            long_stage = "甲" * 120
            ev = [
                {"kind": "started", "text": "local/agy", "ts": now - 190},
                {"kind": "diagnostic", "text": "routine obs", "ts": now - 150},
                {"kind": "skill", "text": "skill-1", "ts": now - 120},
                {"kind": "tool", "text": f"call_1 {tool_a} read completed", "ts": now - 90},
                {"kind": "tool", "text": f"call_2 {tool_a} read completed", "ts": now - 80},
                {"kind": "tool", "text": f"call_3 {tool_b} read completed", "ts": now - 70},
                {"kind": "tool", "text": f"call_4 {tool_b} read completed", "ts": now - 60},
                {"kind": "tool", "text": f"call_5 {tool_c} read completed", "ts": now - 50},
                {"kind": "stage", "text": long_stage, "ts": now - 10},
            ]

            shape = pulse.build_process_shape(task, ev, now=now, window=900)

        encoded = json.dumps(shape, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(encoded), 450)
        self.assertEqual(set(shape.keys()), self.EXPECTED_KEYS)
        self.assertNotIn("state", shape)
        self.assertTrue(shape["top_tools"])
        self.assertTrue(shape["event_counts"])
        last_stage = shape["last_stage"]
        self.assertIsInstance(last_stage, str)
        self.assertTrue(last_stage)
        self.assertNotIn("\ufffd", last_stage)
        self.assertEqual(last_stage.encode("utf-8").decode("utf-8"), last_stage)
        prefix = (
            last_stage[:-1]
            if last_stage.endswith("…")
            else (last_stage[:-3] if last_stage.endswith("...") else last_stage)
        )
        self.assertTrue(prefix)
        self.assertTrue(long_stage.startswith(prefix))

    def test_build_process_shape_idle_s_excludes_quiet_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "work"
            cwd.mkdir()
            now = time.time()
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(now - 700))
            task = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(cwd),
                "runner_identity": {"started_at": started},
            }
            ev = [
                {"kind": "stage", "text": "real step", "ts": now - 650},
                {
                    "kind": "stage",
                    "text": "Coordinator review requested (checkpoint); elapsed 650s.",
                    "quiet_notice": True,
                    "notice_kind": "checkpoint",
                    "ts": now - 5,
                },
            ]

            shape = pulse.build_process_shape(task, ev, now=now, window=900)

        self.assertGreaterEqual(shape["idle_s"], 650)
        self.assertEqual(shape["last_stage"], "real step")

    def test_files_written_bounded_depth_and_entries_and_skipped_for_inactive_or_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # (a) Deep nesting: depth 4 included, depth 5 excluded
            deep_root = tmp_path / "depth"
            (deep_root / "a" / "b" / "c" / "d" / "e").mkdir(parents=True)
            (deep_root / "a" / "b" / "c" / "d" / "ok.txt").write_text("ok\n")
            (deep_root / "a" / "b" / "c" / "d" / "e" / "deep.txt").write_text("deep\n")
            self.assertEqual(
                pulse.files_written(str(deep_root), 900, max_depth=4, max_entries=2000),
                1,
            )

            # (b) Entry cap: default <= 2000 and explicit max_entries=50 <= 50
            cap_default = tmp_path / "cap_default"
            cap_default.mkdir()
            for i in range(2050):
                (cap_default / f"f_{i:04d}.txt").write_text("x\n")
            default_count = pulse.files_written(str(cap_default), 900)
            self.assertGreater(default_count, 0)
            self.assertLessEqual(default_count, 2000)

            cap_50 = tmp_path / "cap_50"
            cap_50.mkdir()
            for i in range(80):
                (cap_50 / f"g_{i:02d}.txt").write_text("x\n")
            bounded_count = pulse.files_written(str(cap_50), 900, max_depth=4, max_entries=50)
            self.assertGreater(bounded_count, 0)
            self.assertLessEqual(bounded_count, 50)

            # (c) Inactive local tasks and remote tasks skip os.walk
            now = time.time()
            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]
            cases = [
                {"state": "completed", "device": "local", "write": True, "cwd": str(deep_root)},
                {"state": "closed", "device": "local", "write": True, "cwd": str(deep_root)},
                {"state": "cancelled", "device": "local", "write": True, "cwd": str(deep_root)},
                {"state": "running", "device": "worker-laptop", "write": True, "cwd": str(deep_root)},
            ]
            with patch.object(pulse.os, "walk", side_effect=AssertionError("must not walk")):
                for task in cases:
                    with self.subTest(state=task["state"], device=task["device"]):
                        shape = pulse.build_process_shape(task, reads, now=now, window=900)
                        self.assertEqual(shape["files_written"], -1)
                        self.assertIs(shape["churn_warn"], False)

    def test_shared_scratch_root_excluded_while_dedicated_subdir_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            scratch_root = fake_home / ".hermes" / "cache" / "scratch"
            scratch_root.mkdir(parents=True)
            (scratch_root / "shared_artifact.txt").write_text("shared\n")
            subdir = scratch_root / "writer-task"
            subdir.mkdir()
            (subdir / "task_output.txt").write_text("dedicated\n")

            now = time.time()
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(int(now) - 120))
            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]
            task_root = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(scratch_root),
                "runner_identity": {"started_at": started},
            }
            task_sub = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(subdir),
                "runner_identity": {"started_at": started},
            }

            with patch.dict(os.environ, {"HOME": str(fake_home)}):
                with patch.object(pulse.os, "walk", side_effect=AssertionError("must not walk")):
                    self.assertEqual(pulse.files_written(str(scratch_root), 900), -1)
                    shape_root = pulse.build_process_shape(task_root, reads, now=now, window=900)
                self.assertEqual(shape_root["files_written"], -1)
                self.assertIs(shape_root["churn_warn"], False)

                shape_sub = pulse.build_process_shape(task_sub, reads, now=now, window=900)
                self.assertEqual(shape_sub["files_written"], 1)
                self.assertIs(shape_sub["churn_warn"], False)

    def test_shared_temp_roots_excluded_without_walking(self):
        with tempfile.TemporaryDirectory() as tmp:
            patched_tmp = Path(tmp) / "patched_tmp"
            patched_tmp.mkdir()
            (patched_tmp / "fresh.txt").write_text("fresh\n")

            now = time.time()
            started = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(int(now) - 120))
            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]
            roots = ["/tmp"]
            if os.path.isdir("/private/tmp"):
                roots.append("/private/tmp")
            roots.append(str(patched_tmp))

            with patch.object(pulse.tempfile, "gettempdir", return_value=str(patched_tmp)):
                with patch.object(pulse.os, "walk", side_effect=AssertionError("must not walk")):
                    for root in roots:
                        with self.subTest(root=root):
                            self.assertEqual(pulse.files_written(root, 900), -1)
                            task = {
                                "state": "running",
                                "device": "local",
                                "write": True,
                                "cwd": root,
                                "runner_identity": {"started_at": started},
                            }
                            shape = pulse.build_process_shape(task, reads, now=now, window=900)
                            self.assertEqual(shape["files_written"], -1)
                            self.assertIs(shape["churn_warn"], False)

    def test_isolated_task_excludes_checkout_band_and_counts_post_grace_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            wt.mkdir()
            now = time.time()
            started_ts = int(now) - 120
            started_at = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(started_ts))
            task = {
                "state": "running",
                "device": "local",
                "write": True,
                "cwd": str(wt),
                "isolation": {"worktree": str(wt), "branch": "call/test"},
                "runner_identity": {"started_at": started_at},
            }
            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]

            checkout_file = wt / "checkout.py"
            checkout_file.write_text("base\n")
            os.utime(checkout_file, (started_ts + 5, started_ts + 5))
            boundary_file = wt / "boundary.py"
            boundary_file.write_text("boundary\n")
            os.utime(boundary_file, (started_ts + 10, started_ts + 10))

            shape_checkout = pulse.build_process_shape(task, reads, now=now, window=900)
            self.assertEqual(shape_checkout["files_written"], 0)
            self.assertIs(shape_checkout["churn_warn"], True)

            edit_file = wt / "edit.py"
            edit_file.write_text("edited\n")
            os.utime(edit_file, (started_ts + 15, started_ts + 15))

            shape_edited = pulse.build_process_shape(task, reads, now=now, window=900)
            self.assertEqual(shape_edited["files_written"], 1)
            self.assertIs(shape_edited["churn_warn"], False)

    def test_isolated_task_missing_started_at_returns_minus_one_without_churn_warn(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            wt.mkdir()
            (wt / "recent.py").write_text("x = 1\n")
            now = time.time()
            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]
            for identity in (None, {}, {"started_at": ""}):
                task = {
                    "state": "running",
                    "device": "local",
                    "write": True,
                    "cwd": str(wt),
                    "isolation": {"worktree": str(wt), "branch": "call/test"},
                }
                if identity is not None:
                    task["runner_identity"] = identity
                with self.subTest(runner_identity=identity):
                    with patch.object(pulse.os, "walk", side_effect=AssertionError("must not walk")):
                        shape = pulse.build_process_shape(task, reads, now=now, window=900)
                    self.assertEqual(shape["files_written"], -1)
                    self.assertIs(shape["churn_warn"], False)

    def test_pulse_cli_excludes_shared_tmp_and_isolation_checkout_band(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = tmp_path / "cli_guards.sqlite3"
            wt_edit = tmp_path / "wt_edit"
            wt_edit.mkdir()
            wt_churn = tmp_path / "wt_churn"
            wt_churn.mkdir()

            now = time.time()
            started_ts = int(now) - 120
            started_at = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(started_ts))

            f_early = wt_edit / "checkout.py"
            f_early.write_text("base\n")
            os.utime(f_early, (started_ts + 5, started_ts + 5))
            f_real = wt_edit / "real_edit.py"
            f_real.write_text("edited\n")
            os.utime(f_real, (started_ts + 15, started_ts + 15))

            f_churn_early = wt_churn / "checkout_only.py"
            f_churn_early.write_text("base\n")
            os.utime(f_churn_early, (started_ts + 5, started_ts + 5))

            reads = [
                {"kind": "tool", "text": f"call_r{i} read_file read completed", "ts": now - 60 + i}
                for i in range(25)
            ]
            _make_pulse_db(db, [
                ("t_tmp", {
                    "state": "running",
                    "write": True,
                    "cwd": "/tmp",
                    "runner_identity": {"started_at": started_at},
                }, reads),
                ("t_iso_edit", {
                    "state": "running",
                    "write": True,
                    "cwd": str(wt_edit),
                    "isolation": {"worktree": str(wt_edit), "branch": "call/edit"},
                    "runner_identity": {"started_at": started_at},
                }, reads),
                ("t_iso_churn", {
                    "state": "running",
                    "write": True,
                    "cwd": str(wt_churn),
                    "isolation": {"worktree": str(wt_churn), "branch": "call/churn"},
                    "runner_identity": {"started_at": started_at},
                }, reads),
            ])

            out = subprocess.run(
                [sys.executable, str(PULSE), "--db", str(db), "--window", "900"],
                capture_output=True, text=True, check=True,
            ).stdout

        lines = out.strip().splitlines()
        tmp_idx = next(i for i, line in enumerate(lines) if line.startswith("t_tmp "))
        self.assertIn("files_written_15m=-1", lines[tmp_idx])
        self.assertNotIn("steer or cancel", lines[tmp_idx + 1])

        iso_edit_idx = next(i for i, line in enumerate(lines) if line.startswith("t_iso_edit "))
        self.assertIn("files_written_15m=1", lines[iso_edit_idx])
        self.assertNotIn("steer or cancel", lines[iso_edit_idx + 1])

        iso_churn_idx = next(i for i, line in enumerate(lines) if line.startswith("t_iso_churn "))
        self.assertIn("files_written_15m=0", lines[iso_churn_idx])
        self.assertIn("steer or cancel", lines[iso_churn_idx + 1])


class ParserFixRegressionTests(unittest.TestCase):
    def _decode_oar_tool_events(self, raw_events):
        decoder = events.EventDecoder()
        tool_names = {}
        raw_texts = []
        for raw_ev in raw_events:
            for kind, text in oar_backend._feed_decoder(decoder, raw_ev, tool_names):
                if kind == "tool":
                    raw_texts.append(text)
        parsed = [events.parse_tool_event(text) for text in raw_texts]
        pulse_events = [{"kind": "tool", "text": text} for text in raw_texts]
        return raw_texts, parsed, pulse_events

    def test_case1_oar_write_edit_and_unknown(self):
        with self.subTest(case="write_file_ok"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_w1", "tool": "write_file"},
                {"kind": "tool_call_ended", "callId": "call_oar_w1", "result": "ok"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertEqual(p["kind"], "edit")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 1)

        with self.subTest(case="edit_file_ok"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_e1", "tool": "edit_file"},
                {"kind": "tool_call_ended", "callId": "call_oar_e1", "result": "ok"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertEqual(p["kind"], "edit")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 1)

        with self.subTest(case="write_file_failed"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_wf1", "tool": "write_file"},
                {"kind": "tool_call_ended", "callId": "call_oar_wf1", "result": "failed"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertEqual(p["kind"], "edit")
            self.assertEqual(parsed[-1]["status"], "failed")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)

        with self.subTest(case="natural_language_title_without_toolKind"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_nl1", "tool": "Write /tmp/foo.txt"},
                {"kind": "tool_call_ended", "callId": "call_oar_nl1", "result": "ok"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertNotEqual(p["kind"], "other")
                self.assertEqual(p["kind"], "")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)

        with self.subTest(case="natural_language_title_with_toolKind_preserved"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_nl2", "tool": "Write /tmp/foo.txt", "toolKind": "edit"},
                {"kind": "tool_call_ended", "callId": "call_oar_nl2", "result": "ok"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertEqual(p["kind"], "edit")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 1)

        with self.subTest(case="mcp_server_tool_without_toolKind"):
            _, parsed, evs = self._decode_oar_tool_events([
                {"kind": "tool_call_started", "callId": "call_oar_mcp1", "tool": "write_file", "server": "mcp_srv"},
                {"kind": "tool_call_ended", "callId": "call_oar_mcp1", "result": "ok"},
            ])
            self.assertEqual(len(parsed), 2)
            for p in parsed:
                self.assertEqual(p["kind"], "")
            self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)

    def test_case2_omp_failed_edit(self):
        cases = [
            (
                "edit_edit_pending_failed",
                [
                    {"kind": "tool", "text": "edit edit pending"},
                    {"kind": "tool", "text": "failed"},
                ],
            ),
            (
                "edit_pending_in_progress_failed",
                [
                    {"kind": "tool", "text": "edit pending"},
                    {"kind": "tool", "text": "in_progress"},
                    {"kind": "tool", "text": "failed"},
                ],
            ),
        ]
        for label, evs in cases:
            with self.subTest(case=label):
                self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)

    def test_case3_normal_completed_edits(self):
        cases = [
            (
                "edit_edit_pending_completed",
                [
                    {"kind": "tool", "text": "edit edit pending"},
                    {"kind": "tool", "text": "completed"},
                ],
                1,
            ),
            (
                "edit_pending_in_progress_completed",
                [
                    {"kind": "tool", "text": "edit pending"},
                    {"kind": "tool", "text": "in_progress"},
                    {"kind": "tool", "text": "completed"},
                ],
                1,
            ),
            (
                "one_completed_and_one_failed_edit",
                [
                    {"kind": "tool", "text": "edit edit pending"},
                    {"kind": "tool", "text": "completed"},
                    {"kind": "tool", "text": "edit edit pending"},
                    {"kind": "tool", "text": "failed"},
                ],
                1,
            ),
        ]
        for label, evs, expected in cases:
            with self.subTest(case=label):
                self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], expected)

    def test_case4_non_edit_tools_unaffected(self):
        _, parsed, oar_evs = self._decode_oar_tool_events([
            {"kind": "tool_call_started", "callId": "call_oar_r1", "tool": "read_file"},
            {"kind": "tool_call_ended", "callId": "call_oar_r1", "result": "ok"},
            {"kind": "tool_call_started", "callId": "call_oar_s1", "tool": "swarm"},
            {"kind": "tool_call_ended", "callId": "call_oar_s1", "result": "ok"},
            {"kind": "tool_call_started", "callId": "call_oar_rb1", "tool": "read_board"},
            {"kind": "tool_call_ended", "callId": "call_oar_rb1", "result": "ok"},
        ])
        self.assertEqual(
            [p["label"] for p in parsed],
            ["read_file", "read_file", "swarm", "swarm", "read_board", "read_board"],
        )
        for p in parsed:
            self.assertNotIn(p["kind"], events.EDIT_TOOL_KINDS)

        omp_read = events.parse_tool_event("read pending")
        self.assertEqual(omp_read["label"], "read")
        self.assertEqual(omp_read["kind"], "read")

        evs = oar_evs + [
            {"kind": "tool", "text": "read pending"},
            {"kind": "tool", "text": "completed"},
        ]
        summary = pulse.summarize_events(evs)
        self.assertEqual(summary["window_edit_tools"], 0)
        self.assertEqual(summary["tools"]["read_file"], 1)
        self.assertEqual(summary["tools"]["read"], 1)
        self.assertEqual(summary["tools"]["swarm"], 1)
        self.assertEqual(summary["tools"]["read_board"], 1)

    def test_case5_concurrent_unkeyed_tools_and_unsettled_tracking(self):
        base = 1_800_000_000.0

        with self.subTest(case="mixed_open_with_failure_lifo_attribution_identity_unknown"):
            # LIFO 归因，具体身份不可知：栈顶 edit 被 failed 弹出，另 1 条 edit 被 completed 弹出 -> window_edit_tools == 1。
            evs = [
                {"kind": "tool", "text": "read pending", "ts": base + 1.0},
                {"kind": "tool", "text": "read pending", "ts": base + 2.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 3.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 4.0},
                {"kind": "tool", "text": "failed", "ts": base + 5.0},
                {"kind": "tool", "text": "completed", "ts": base + 6.0},
                {"kind": "tool", "text": "completed", "ts": base + 7.0},
                {"kind": "tool", "text": "completed", "ts": base + 8.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 1)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)
            self.assertEqual(summary.get("window_unattributed_failures"), 0)

        with self.subTest(case="mixed_open_all_completed"):
            evs = [
                {"kind": "tool", "text": "read pending", "ts": base + 1.0},
                {"kind": "tool", "text": "read pending", "ts": base + 2.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 3.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 4.0},
                {"kind": "tool", "text": "completed", "ts": base + 5.0},
                {"kind": "tool", "text": "completed", "ts": base + 6.0},
                {"kind": "tool", "text": "completed", "ts": base + 7.0},
                {"kind": "tool", "text": "completed", "ts": base + 8.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 2)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)

        with self.subTest(case="homogeneous_edits_one_failed_one_completed"):
            evs = [
                {"kind": "tool", "text": "edit edit pending", "ts": base + 1.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 2.0},
                {"kind": "tool", "text": "failed", "ts": base + 3.0},
                {"kind": "tool", "text": "completed", "ts": base + 4.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 1)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)

        with self.subTest(case="homogeneous_four_edits_two_failed_two_completed"):
            evs = [
                {"kind": "tool", "text": "edit edit pending", "ts": base + 1.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 2.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 3.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 4.0},
                {"kind": "tool", "text": "failed", "ts": base + 5.0},
                {"kind": "tool", "text": "failed", "ts": base + 6.0},
                {"kind": "tool", "text": "completed", "ts": base + 7.0},
                {"kind": "tool", "text": "completed", "ts": base + 8.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 2)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)

        with self.subTest(case="two_edits_all_failed"):
            evs = [
                {"kind": "tool", "text": "edit edit pending", "ts": base + 1.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 2.0},
                {"kind": "tool", "text": "failed", "ts": base + 3.0},
                {"kind": "tool", "text": "failed", "ts": base + 4.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 0)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)

        with self.subTest(case="omp_read_read_failed_edit_completed_completed"):
            evs = [
                {"kind": "tool", "text": "read pending", "ts": base + 1.0},
                {"kind": "tool", "text": "read pending", "ts": base + 2.0},
                {"kind": "tool", "text": "failed", "ts": base + 3.0},
                {"kind": "tool", "text": "edit edit pending", "ts": base + 4.0},
                {"kind": "tool", "text": "completed", "ts": base + 5.0},
                {"kind": "tool", "text": "completed", "ts": base + 6.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 1)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)
            self.assertEqual(summary.get("window_unattributed_failures"), 0)

        with self.subTest(case="unterminated_edit_remains_counted_and_unsettled"):
            evs = [
                {"kind": "tool", "text": "edit edit pending", "ts": base + 1.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 1)
            self.assertEqual(summary.get("window_unsettled_tools"), 1)

        with self.subTest(case="orphan_failed_on_empty_stack_tracked"):
            evs = [
                {"kind": "tool", "text": "edit edit pending", "ts": base + 1.0},
                {"kind": "tool", "text": "completed", "ts": base + 2.0},
                {"kind": "tool", "text": "failed", "ts": base + 3.0},
                {"kind": "tool", "text": "failed", "ts": base + 10.0},
            ]
            summary = pulse.summarize_events(evs, window=900, now=base + 20.0)
            self.assertEqual(summary["window_edit_tools"], 1)
            self.assertEqual(summary.get("window_unsettled_tools"), 0)
            self.assertEqual(summary.get("window_unattributed_failures"), 2)
            self.assertEqual(summary.get("window_unattributed_failure_span_s"), 7.0)

    def test_case6_unkeyed_lifo_stack_fuzz_property(self):
        rng = random.Random(20261206)
        base = 1_800_000_000.0
        now = base + 100.0
        cutoff = now - 900
        tool_kinds = ("edit", "delete", "move", "read", "execute", "search")

        def _start_text(kind):
            if kind == "edit":
                return rng.choice(("edit edit pending", "edit pending"))
            return f"{kind} pending"

        def _manual_lifo_sim(evs_list):
            stack = []
            recs = []
            unattr_fail = 0
            unattr_pts = []
            n_terms = 0
            n_completed = 0
            for ev in evs_list:
                ts = ev.get("ts")
                in_w = (ts >= cutoff) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else True
                txt = ev["text"]
                if txt == "in_progress":
                    if stack:
                        top = stack[-1]
                        top["in_window"] = top["in_window"] or in_w
                        if top["status"] == "pending":
                            top["status"] = "in_progress"
                elif txt == "completed":
                    n_terms += 1
                    n_completed += 1
                    if stack:
                        top = stack.pop()
                        top["in_window"] = top["in_window"] or in_w
                        top["status"] = "completed"
                elif txt == "failed":
                    n_terms += 1
                    if stack:
                        top = stack.pop()
                        top["in_window"] = top["in_window"] or in_w
                        top["status"] = "failed"
                    else:
                        if in_w:
                            unattr_fail += 1
                            if isinstance(ts, (int, float)) and not isinstance(ts, bool):
                                unattr_pts.append(ts)
                else:
                    parts = txt.split()
                    rec = {"kind": parts[-2], "status": parts[-1], "in_window": in_w}
                    recs.append(rec)
                    stack.append(rec)
            ref_unsettled = sum(1 for r in stack if r["in_window"])
            ref_edit = sum(
                1 for r in recs
                if r["in_window"] and r["kind"] in events.EDIT_TOOL_KINDS and r["status"] != "failed"
            )
            ref_span = round(max(unattr_pts) - min(unattr_pts), 3) if unattr_fail > 0 and unattr_pts else None
            return ref_edit, ref_unsettled, unattr_fail, ref_span, n_terms, n_completed

        all_failed_terminated_positive_edits = 0
        all_failed_checked = 0

        for idx in range(2000):
            mode = idx % 4
            k = rng.randint(1, 4)
            starts = [rng.choice(tool_kinds) for _ in range(k)]

            if mode == 0:
                # (a) Terminated batch-first (n_ends == n_starts, including explicit all-failed cases).
                force_all_failed = (idx % 20 == 0)
                if force_all_failed and not any(s in events.EDIT_TOOL_KINDS for s in starts):
                    starts[rng.randrange(k)] = rng.choice(("edit", "delete", "move"))
                end_statuses = (
                    ["failed"] * k
                    if force_all_failed
                    else [rng.choice(("completed", "failed")) for _ in range(k)]
                )
                raw_texts = []
                for kind in starts:
                    raw_texts.append(_start_text(kind))
                    if rng.random() < 0.25:
                        raw_texts.append("in_progress")
                raw_texts.extend(end_statuses)

            elif mode == 1:
                # (b) Valid interleaved terminated (n_ends == n_starts, prefix ends <= starts, including explicit all-failed).
                force_all_failed = (idx % 20 == 1)
                if force_all_failed and not any(s in events.EDIT_TOOL_KINDS for s in starts):
                    starts[rng.randrange(k)] = rng.choice(("edit", "delete", "move"))
                end_statuses = (
                    ["failed"] * k
                    if force_all_failed
                    else [rng.choice(("completed", "failed")) for _ in range(k)]
                )
                raw_texts = []
                next_start = 0
                end_idx = 0
                while next_start < k or end_idx < k:
                    open_count = next_start - end_idx
                    choices = []
                    if next_start < k:
                        choices.append("start")
                    if open_count > 0:
                        choices.append("end")
                        if rng.random() < 0.25:
                            choices.append("in_progress")
                    action = rng.choice(choices)
                    if action == "start":
                        raw_texts.append(_start_text(starts[next_start]))
                        next_start += 1
                    elif action == "in_progress":
                        raw_texts.append("in_progress")
                    else:
                        raw_texts.append(end_statuses[end_idx])
                        end_idx += 1

            elif mode == 2:
                # (c) Partial / unterminated (n_ends < n_starts).
                n_ends = rng.randint(0, k - 1)
                end_statuses = [rng.choice(("completed", "failed")) for _ in range(n_ends)]
                raw_texts = []
                next_start = 0
                end_idx = 0
                while next_start < k or end_idx < n_ends:
                    open_count = next_start - end_idx
                    choices = []
                    if next_start < k:
                        choices.append("start")
                    if open_count > 0 and end_idx < n_ends:
                        choices.append("end")
                    if open_count > 0 and rng.random() < 0.25:
                        choices.append("in_progress")
                    action = rng.choice(choices)
                    if action == "start":
                        raw_texts.append(_start_text(starts[next_start]))
                        next_start += 1
                    elif action == "in_progress":
                        raw_texts.append("in_progress")
                    else:
                        raw_texts.append(end_statuses[end_idx])
                        end_idx += 1

            else:
                # (d) ends > starts (including orphan failed on empty stack).
                n_ends = rng.randint(k + 1, k + 4)
                items = [_start_text(kind) for kind in starts] + [
                    rng.choice(("completed", "failed")) for _ in range(n_ends)
                ]
                if idx % 16 == 3 and "failed" not in items:
                    items[-1] = "failed"
                for _ in range(rng.randint(0, 2)):
                    items.append("in_progress")
                rng.shuffle(items)
                if idx % 16 == 3:
                    # Force at least one orphan failed on empty stack at position 0.
                    items.insert(0, "failed")
                raw_texts = items

            out_prefix = rng.randint(0, max(0, len(raw_texts) // 2)) if rng.random() < 0.2 else 0
            evs = []
            for j, txt in enumerate(raw_texts):
                ts = (base - 2000.0 + j) if j < out_prefix else (base + 1.0 + j)
                evs.append({"kind": "tool", "text": txt, "ts": ts})

            ref_edit, ref_unsettled, ref_unattr_fail, ref_span, n_terms, n_completed = _manual_lifo_sim(evs)
            summary = pulse.summarize_events(evs, window=900, now=now)

            self.assertEqual(
                (
                    summary["window_edit_tools"],
                    summary["window_unsettled_tools"],
                    summary["window_unattributed_failures"],
                    summary["window_unattributed_failure_span_s"],
                ),
                (ref_edit, ref_unsettled, ref_unattr_fail, ref_span),
                f"LIFO mismatch at idx={idx}, mode={mode}, raw_texts={raw_texts}",
            )
            if ref_unsettled == 0 and n_terms > 0 and n_completed == 0:
                all_failed_checked += 1
                if summary["window_edit_tools"] > 0:
                    all_failed_terminated_positive_edits += 1

        self.assertGreater(all_failed_checked, 0)
        self.assertEqual(all_failed_terminated_positive_edits, 0)


if __name__ == "__main__":
    unittest.main()
