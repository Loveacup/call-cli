import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PULSE = Path(__file__).with_name("pulse.py")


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


if __name__ == "__main__":
    unittest.main()
