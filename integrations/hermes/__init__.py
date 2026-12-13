"""Hermes registration for the installed call-cli v2 executable."""
import json
import math
import os
import shlex
import subprocess
from pathlib import Path

POSITIONALS = {
    "guide": (),
    "doctor": (),
    "models": ("member",),
    "cast": ("scene", "cwd", "prompt"),
    "start": ("scene", "cwd", "prompt"),
    "watch": ("task_id",),
    "pulse": (),
    "list": (),
    "show": ("task_id",),
    "events": ("task_id",),
    "close": ("task_id",),
    "steer": ("task_id", "instruction"),
    "intervene": ("task_id", "instruction"),
    "answer": ("task_id", "instruction"),
}
VALUES = {
    "guide": ("me",),
    "doctor": (),
    "models": ("mode", "query", "limit"),
    "cast": ("to", "me", "model", "effort", "diff", "resume", "mode", "agy_mode", "timeout"),
    "start": ("to", "me", "model", "effort", "remote", "mode", "agy_mode", "resume", "timeout"),
    "watch": ("until", "timeout"),
    "pulse": (),
    "list": ("limit", "remote"),
    "show": (),
    "events": ("after", "limit"),
    "close": (),
    "steer": ("command_id",),
    "intervene": ("command_id",),
    "answer": ("question_id", "command_id"),
}
FLAGS = {
    "guide": ("all",),
    "doctor": ("live",),
    "models": ("all",),
    "cast": ("force", "allow_nested"),
    "start": ("allow_dirty", "allow_nested", "force"),
    "list": ("all",),
    "close": ("abandon",),
}
PLUGIN_FIELDS = {
    "start": ("async_watch",),
    "watch": ("sync", "cwd"),
}
INT_FIELDS = {"limit", "after", "timeout"}
BOOL_FIELDS = {key for group in FLAGS.values() for key in group} | {"async_watch", "sync"}
STR_FIELDS = (
    {key for group in (*POSITIONALS.values(), *VALUES.values()) for key in group}
    | {"task_id", "cwd"}
) - INT_FIELDS

DESCRIPTION = "Run call-cli v2. Use guide for supported scenes, runtime tiers and next steps."
SCHEMA = {
    "name": "call_cli",
    "description": DESCRIPTION,
    "parameters": {
        "type": "object",
        "required": ["action"],
        "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": list(POSITIONALS)},
            **{key: {"type": "string", "enum": ["single", "swarm"]} if key == "agy_mode" else {"type": "string"}
               for key in sorted(STR_FIELDS)},
            **{key: {"type": "integer"} for key in sorted(INT_FIELDS)},
            **{key: {"type": "boolean"} for key in sorted(BOOL_FIELDS)},
        },
    },
}

STDERR_LIMIT = 800
SYNC_WATCH_MAX_SECONDS = 180


def _stderr_summary(text):
    if not text:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    cleaned = text.strip()
    if len(cleaned) <= STDERR_LIMIT:
        return cleaned
    return cleaned[: STDERR_LIMIT - 3] + "..."


def _option_text(key, val):
    if isinstance(val, bool):
        raise ValueError("Invalid value for " + key)
    if key in INT_FIELDS:
        if isinstance(val, int):
            if val < 0:
                raise ValueError("Invalid integer for " + key)
            return str(val)
        if isinstance(val, str) and val.strip():
            return val.strip()
        raise ValueError("Invalid value for " + key)
    if isinstance(val, str) and val:
        return val
    raise ValueError("Expected nonempty string for " + key)


def _parse_sync_watch_timeout(raw):
    if isinstance(raw, bool):
        raise ValueError("Invalid watch timeout")
    try:
        value = float(raw)
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid watch timeout") from error
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid watch timeout")
    return min(value, float(SYNC_WATCH_MAX_SECONDS))


def _join_command(argv):
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def _dispatch_async_watch(ctx, command_str, workdir):
    if ctx is None or not hasattr(ctx, "dispatch_tool"):
        return {"started": False, "error": "Hermes dispatch context unavailable"}
    try:
        dispatched = ctx.dispatch_tool(
            "terminal",
            {
                "command": command_str,
                "workdir": workdir,
                "background": True,
                "notify": True,
            },
        )
    except Exception as error:
        return {"started": False, "error": f"{type(error).__name__}: {error}"}
    info = {"started": True, "command": command_str, "workdir": workdir}
    if isinstance(dispatched, dict):
        info["dispatch"] = dispatched
    elif isinstance(dispatched, str):
        try:
            info["dispatch"] = json.loads(dispatched)
        except json.JSONDecodeError:
            info["dispatch"] = dispatched
    elif dispatched is not None:
        info["dispatch"] = dispatched
    return info


def handle(args, ctx=None, **_):
    try:
        action = args["action"]
        keys = POSITIONALS[action]
        if action == "pulse" and args.get("task_id"):
            keys = ("task_id",)
        values = VALUES[action]
        flags = FLAGS.get(action, ())
        plugin_only = PLUGIN_FIELDS.get(action, ())
        if set(args) - {"action", *keys, *values, *flags, *plugin_only}:
            raise ValueError("Unsupported argument for " + action)
        if action == "answer" and not args.get("question_id"):
            raise ValueError("answer requires question_id")
        for key in (*flags, *("async_watch", "sync")):
            if key in args and not isinstance(args[key], bool):
                raise ValueError("Expected boolean for " + key)
        if "cwd" in args and action == "watch" and (not isinstance(args["cwd"], str) or not args["cwd"]):
            raise ValueError("Expected nonempty string for cwd")

        positional = [args[key] for key in keys]
        if any(not isinstance(value, str) or not value for value in positional):
            raise ValueError("Expected nonempty string arguments")

        shim = Path.home() / ".local/bin" / ("call-cli-v2.cmd" if os.name == "nt" else "call-cli-v2")

        if action == "watch" and args.get("sync") is not True:
            watch_options = ["--" + key.replace("_", "-") + "=" + _option_text(key, args[key]) for key in values if key in args]
            if "timeout" not in args:
                watch_options.append("--timeout=3600")
            watch_cmd = _join_command([str(shim), "watch", "--json", *watch_options, "--", *positional])
            workdir = args.get("cwd") or os.getcwd()
            watcher = _dispatch_async_watch(ctx, watch_cmd, workdir)
            response = {
                "ok": bool(watcher.get("started")),
                "async": True,
                "task_id": positional[0],
                "watcher": watcher,
            }
            if not response["ok"]:
                response["error"] = watcher.get("error", "Async watch failed")
            return json.dumps(response, ensure_ascii=False)

        options = []
        sub_timeout = 3650
        if action == "watch":
            sync_timeout = _parse_sync_watch_timeout(args["timeout"]) if "timeout" in args else float(SYNC_WATCH_MAX_SECONDS)
            if "until" in args:
                options.append("--until=" + _option_text("until", args["until"]))
            timeout_str = str(int(sync_timeout)) if sync_timeout.is_integer() else str(sync_timeout)
            options.append("--timeout=" + timeout_str)
            sub_timeout = sync_timeout + 15
        else:
            options = ["--" + key.replace("_", "-") + "=" + _option_text(key, args[key]) for key in values if key in args]
            options += ["--" + key.replace("_", "-") for key in flags if args.get(key) is True]
            if action == "start":
                sub_timeout = 90

        result = subprocess.run(
            [str(shim), action, "--json", *options, "--", *positional],
            capture_output=True, text=True, timeout=sub_timeout, check=False,
        )
        stderr_summary = _stderr_summary(result.stderr)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            response = {
                "ok": False,
                "error": "call-cli v2 returned invalid JSON",
                "error_type": type(error).__name__,
                "exit_code": result.returncode,
                "returncode": result.returncode,
                "stderr": stderr_summary,
            }
            return json.dumps(response, ensure_ascii=False)
        response = {
            "ok": result.returncode == 0,
            "exit_code": result.returncode,
            "result": payload,
        }
        if result.returncode != 0:
            response["returncode"] = result.returncode
            if stderr_summary:
                response["stderr"] = stderr_summary
        elif action == "start" and isinstance(payload, dict) and payload.get("task_id"):
            if args.get("async_watch", True) is True:
                task_id = str(payload["task_id"])
                watch_cmd = _join_command([
                    str(shim), "watch", task_id,
                    "--until", "question,churn,done", "--timeout", "3600", "--json",
                ])
                response["watcher"] = _dispatch_async_watch(ctx, watch_cmd, args["cwd"])
            else:
                response["watcher"] = {"started": False, "skipped": True}
        return json.dumps(response, ensure_ascii=False)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        response = {
            "ok": False,
            "error": "call-cli v2 invocation failed",
            "error_type": type(error).__name__,
        }
        if isinstance(error, subprocess.TimeoutExpired) and error.stderr:
            response["stderr"] = _stderr_summary(error.stderr)
        return json.dumps(response, ensure_ascii=False)


def register(ctx):
    ctx.register_tool(
        name="call_cli",
        toolset="call_cli",
        schema=SCHEMA,
        handler=lambda args, **kwargs: handle(args, ctx=ctx, **kwargs),
        check_fn=lambda: ctx.get_config("enabled", False) is True,
        description=DESCRIPTION,
    )
