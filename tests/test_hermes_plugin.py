"""Offline regression tests for the Hermes call-cli v2 thin-shell plugin (P2-4)."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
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
            shim_name = "call-cli-v2.cmd" if os.name == "nt" else "call-cli-v2"
            shim = fake_home / ".local" / "bin" / shim_name
            shim.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                py = str(sys.executable)
                shim.write_text(
                    "@echo off\r\n"
                    "echo plain text error on stdout\r\n"
                    f"\"{py}\" -c \"import sys; sys.stderr.write('STDERR_DIAG:' + 'E' * 1200)\"\r\n"
                    "exit /b 7\r\n",
                    encoding="utf-8",
                )
            else:
                shim.write_text(
                    "#!/bin/sh\n"
                    "echo 'plain text error on stdout'\n"
                    "printf 'STDERR_DIAG:' >&2\n"
                    f"{json.dumps(sys.executable)} -c \"import sys; sys.stderr.write('E' * 1200)\"\n"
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

    def test_register_binds_ctx_and_start_auto_dispatches_async_watch_without_heartbeat(self):
        registered = {}

        class FakeCtx:
            def __init__(self):
                self.calls = []

            def get_config(self, key, default=False):
                return True if key == "enabled" else default

            def register_tool(self, **kwargs):
                registered.update(kwargs)

            def dispatch_tool(self, name, params):
                self.calls.append((name, params))
                return {"pid": 4321}

        ctx = FakeCtx()
        self.plugin.register(ctx)
        self.assertEqual(registered["name"], "call_cli")
        self.assertTrue(registered["check_fn"]())

        fake_completed = subprocess.CompletedProcess(
            args=["call-cli-v2", "start", "--json"],
            returncode=0,
            stdout=json.dumps({"task_id": "cc_0123456789abcdef", "status": "queued"}),
            stderr="",
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            raw = registered["handler"]({
                "action": "start",
                "scene": "work",
                "cwd": "/tmp/repo",
                "prompt": "Fix bug",
                "resume": "cc_fedcba9876543210",
                "timeout": 1200,
                "allow_nested": True,
            })
        parsed = json.loads(raw)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["watcher"]["started"])
        self.assertEqual(parsed["watcher"]["dispatch"], {"pid": 4321})
        self.assertEqual(len(ctx.calls), 1)
        tool_name, params = ctx.calls[0]
        self.assertEqual(tool_name, "terminal")
        self.assertEqual(params["workdir"], "/tmp/repo")
        self.assertTrue(params["background"])
        self.assertTrue(params["notify"])
        self.assertNotIn("heartbeat", params)
        self.assertIn("cc_0123456789abcdef", params["command"])
        self.assertIn("--until question,churn,done", params["command"])
        self.assertIn("--timeout 3600", params["command"])

    def test_start_async_watch_false_and_fail_safe_dispatch_failures(self):
        fake_completed = subprocess.CompletedProcess(
            args=["call-cli-v2", "start", "--json"],
            returncode=0,
            stdout=json.dumps({"task_id": "cc_0123456789abcdef", "status": "queued"}),
            stderr="",
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            skipped = json.loads(self.plugin.handle({
                "action": "start", "scene": "ask", "cwd": "/tmp", "prompt": "Hi", "async_watch": False,
            }))
        self.assertTrue(skipped["ok"])
        self.assertEqual(skipped["watcher"], {"started": False, "skipped": True})

        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            no_ctx = json.loads(self.plugin.handle({
                "action": "start", "scene": "ask", "cwd": "/tmp", "prompt": "Hi",
            }))
        self.assertTrue(no_ctx["ok"])
        self.assertFalse(no_ctx["watcher"]["started"])

        class FailingCtx:
            def dispatch_tool(self, _name, _params):
                raise RuntimeError("terminal offline")

        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            errored = json.loads(self.plugin.handle({
                "action": "start", "scene": "ask", "cwd": "/tmp", "prompt": "Hi",
            }, ctx=FailingCtx()))
        self.assertTrue(errored["ok"])
        self.assertFalse(errored["watcher"]["started"])
        self.assertIn("RuntimeError: terminal offline", errored["watcher"]["error"])

        class PlainTextCtx:
            def dispatch_tool(self, _name, _params):
                return "started-non-json-token"

        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_completed):
            plain = json.loads(self.plugin.handle({
                "action": "start", "scene": "ask", "cwd": "/tmp", "prompt": "Hi",
            }, ctx=PlainTextCtx()))
        self.assertTrue(plain["ok"])
        self.assertTrue(plain["watcher"]["started"])
        self.assertEqual(plain["watcher"]["dispatch"], "started-non-json-token")

    def test_watch_async_default_and_sync_timeout_clamp(self):
        class CaptureCtx:
            def __init__(self):
                self.calls = []

            def dispatch_tool(self, name, params):
                self.calls.append((name, params))
                return json.dumps({"session": "bg_1"})

        ctx = CaptureCtx()
        async_res = json.loads(self.plugin.handle({
            "action": "watch", "task_id": "cc_0123456789abcdef", "cwd": "/tmp/w",
        }, ctx=ctx))
        self.assertTrue(async_res["ok"])
        self.assertTrue(async_res["async"])
        self.assertEqual(ctx.calls[0][0], "terminal")
        self.assertTrue(ctx.calls[0][1]["background"])
        self.assertTrue(ctx.calls[0][1]["notify"])
        self.assertNotIn("heartbeat", ctx.calls[0][1])
        self.assertIn("--timeout=3600", ctx.calls[0][1]["command"])

        fake_watch = subprocess.CompletedProcess(
            args=["call-cli-v2", "watch"],
            returncode=0,
            stdout=json.dumps({"signal": "done"}),
            stderr="",
        )
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_watch) as mock_run:
            sync_res = json.loads(self.plugin.handle({
                "action": "watch", "task_id": "cc_0123456789abcdef", "sync": True, "timeout": 3600,
            }, ctx=ctx))
        self.assertTrue(sync_res["ok"])
        called_cmd = mock_run.call_args.args[0]
        self.assertIn("--timeout=180", called_cmd)
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 195.0)

        bad_timeout = json.loads(self.plugin.handle({
            "action": "watch", "task_id": "cc_0123456789abcdef", "sync": True, "timeout": -5,
        }))
        self.assertFalse(bad_timeout["ok"])

    def test_new_actions_and_filter_options(self):
        fake_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps({"ok": True}), stderr="")
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_ok) as mock_run:
            for args in [
                {"action": "list", "all": True, "limit": 25},
                {"action": "show", "task_id": "cc_0123456789abcdef"},
                {"action": "events", "task_id": "cc_0123456789abcdef", "after": 10, "limit": 50},
                {"action": "models", "member": "omp", "query": "claude", "limit": 20, "all": False},
                {"action": "guide", "all": True},
            ]:
                parsed = json.loads(self.plugin.handle(args))
                self.assertTrue(parsed["ok"])
            cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn("list", cmds[0])
        self.assertIn("--limit=25", cmds[0])
        self.assertIn("--all", cmds[0])
        self.assertIn("show", cmds[1])
        self.assertIn("events", cmds[2])
        self.assertIn("--after=10", cmds[2])
        self.assertIn("--limit=50", cmds[2])
        self.assertIn("models", cmds[3])
        self.assertIn("--query=claude", cmds[3])
        self.assertIn("--limit=20", cmds[3])
        self.assertIn("--all", cmds[4])

        enum_actions = self.plugin.SCHEMA["parameters"]["properties"]["action"]["enum"]
        for action in ("list", "show", "events"):
            self.assertIn(action, enum_actions)

    def test_agy_mode_option_forwarding_and_validation(self):
        props = self.plugin.SCHEMA["parameters"]["properties"]
        self.assertEqual(props["agy_mode"], {"type": "string", "enum": ["single", "swarm"]})

        fake_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps({"task_id": "cc_0123456789abcdef"}), stderr="")
        with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_ok) as mock_run:
            cast_res = json.loads(self.plugin.handle({
                "action": "cast", "scene": "ask", "cwd": "/tmp", "prompt": "hi", "to": "agy", "agy_mode": "single",
            }))
            start_res = json.loads(self.plugin.handle({
                "action": "start", "scene": "ask", "cwd": "/tmp", "prompt": "hi", "to": "agy",
                "model": "gemini-pro-orchestrator-neon", "agy_mode": "swarm", "async_watch": False,
            }))
        self.assertTrue(cast_res["ok"])
        self.assertTrue(start_res["ok"])
        cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn("--agy-mode=single", cmds[0])
        self.assertIn("--agy-mode=swarm", cmds[1])

        unsupported = json.loads(self.plugin.handle({"action": "pulse", "agy_mode": "swarm"}))
        self.assertFalse(unsupported["ok"])

    def test_windows_nt_command_quoting_uses_double_quotes_for_spaced_paths(self):
        class CaptureCtx:
            def __init__(self):
                self.calls = []

            def dispatch_tool(self, name, params):
                self.calls.append((name, params))
                return {"pid": 99}

        ctx = CaptureCtx()
        spaced_home = Path("/tmp/Test User")
        fake_start = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps({"task_id": "cc_0123456789abcdef"}), stderr=""
        )
        with mock.patch.object(self.plugin.os, "name", "nt"), mock.patch.object(
            self.plugin.Path, "home", return_value=spaced_home
        ):
            watch_res = json.loads(
                self.plugin.handle({"action": "watch", "task_id": "cc_0123456789abcdef", "cwd": "/tmp/Work Dir"}, ctx=ctx)
            )
            with mock.patch.object(self.plugin.subprocess, "run", return_value=fake_start):
                start_res = json.loads(
                    self.plugin.handle(
                        {"action": "start", "scene": "ask", "cwd": "/tmp/Work Dir", "prompt": "hi"},
                        ctx=ctx,
                    )
                )

        self.assertTrue(watch_res["ok"])
        self.assertTrue(start_res["ok"])
        self.assertEqual(len(ctx.calls), 2)
        expected_shim = f'"{spaced_home / ".local/bin" / "call-cli-v2.cmd"}"'
        for _, params in ctx.calls:
            cmd = params["command"]
            self.assertNotIn("'", cmd)
            self.assertTrue(cmd.startswith(expected_shim), cmd)


if __name__ == "__main__":
    unittest.main()
