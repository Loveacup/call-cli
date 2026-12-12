"""Offline regression tests for the Hermes call-cli v2 thin-shell plugin (P2-4)."""
import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "integrations" / "hermes" / "__init__.py"


def load_plugin():
    spec = importlib.util.spec_from_file_location("call_cli_hermes_plugin", PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class HermesPluginTest(unittest.TestCase):
    def setUp(self):
        self.plugin = load_plugin()

    def test_nonzero_exit_non_json_preserves_returncode_and_truncated_stderr(self):
        long_stderr = "FATAL_MARKER: " + ("x" * 1500) + " TAIL_OVERFLOW"
        fake_completed = subprocess.CompletedProcess(
            args=["call-cli-v2", "guide", "--json"],
            returncode=2,
            stdout="not-valid-json",
            stderr=long_stderr,
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            raw = self.plugin.handle({"action": "guide"})
        parsed = json.loads(raw)
        self.assertFalse(parsed["ok"])
        self.assertEqual(parsed["returncode"], 2)
        self.assertEqual(parsed["exit_code"], 2)
        self.assertEqual(parsed["error_type"], "JSONDecodeError")
        self.assertIn("FATAL_MARKER:", parsed["stderr"])
        self.assertNotIn("TAIL_OVERFLOW", parsed["stderr"])
        self.assertLessEqual(len(parsed["stderr"]), 800)
        self.assertTrue(parsed["stderr"].endswith("..."))

    def test_nonzero_exit_valid_json_preserves_returncode_and_stderr(self):
        fake_completed = subprocess.CompletedProcess(
            args=["call-cli-v2", "pulse", "--json"],
            returncode=5,
            stdout=json.dumps({"error": "guard denied"}),
            stderr="permission detail on stderr",
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            raw = self.plugin.handle({"action": "pulse"})
        parsed = json.loads(raw)
        self.assertFalse(parsed["ok"])
        self.assertEqual(parsed["returncode"], 5)
        self.assertEqual(parsed["exit_code"], 5)
        self.assertEqual(parsed["result"], {"error": "guard denied"})
        self.assertEqual(parsed["stderr"], "permission detail on stderr")

    def test_real_subprocess_shim_nonzero_stderr_and_non_json(self):
        with tempfile.TemporaryDirectory(prefix="call-cli-hermes-test-") as tmp:
            fake_home = Path(tmp)
            shim = fake_home / ".local" / "bin" / "call-cli-v2"
            shim.parent.mkdir(parents=True, exist_ok=True)
            shim.write_text(
                "#!/bin/sh\n"
                "echo 'plain text error on stdout'\n"
                "printf 'STDERR_DIAG:' >&2\n"
                "python3 -c \"import sys; sys.stderr.write('E' * 1200)\"\n"
                "exit 7\n",
                encoding="utf-8",
            )
            os.chmod(shim, os.stat(shim).st_mode | stat.S_IXUSR)
            with mock.patch.object(self.plugin.Path, "home", return_value=fake_home):
                raw = self.plugin.handle({"action": "guide"})
        parsed = json.loads(raw)
        self.assertFalse(parsed["ok"])
        self.assertEqual(parsed["returncode"], 7)
        self.assertEqual(parsed["exit_code"], 7)
        self.assertEqual(parsed["error_type"], "JSONDecodeError")
        self.assertTrue(parsed["stderr"].startswith("STDERR_DIAG:"))
        self.assertLessEqual(len(parsed["stderr"]), 800)
        self.assertTrue(parsed["stderr"].endswith("..."))

    def test_zero_exit_valid_json_succeeds(self):
        fake_completed = subprocess.CompletedProcess(
            args=["call-cli-v2", "guide", "--json"],
            returncode=0,
            stdout=json.dumps({"commands": ["guide"]}),
            stderr="",
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            raw = self.plugin.handle({"action": "guide"})
        parsed = json.loads(raw)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["exit_code"], 0)
        self.assertEqual(parsed["result"], {"commands": ["guide"]})
        self.assertNotIn("stderr", parsed)


if __name__ == "__main__":
    unittest.main()
