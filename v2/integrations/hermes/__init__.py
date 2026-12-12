"""Hermes registration for the installed call-cli v2 executable."""
import json
import subprocess
from pathlib import Path

POSITIONALS = {
    "guide": (), "doctor": (), "models": ("member",),
    "cast": ("scene", "cwd", "prompt"), "start": ("scene", "cwd", "prompt"),
    "watch": ("task_id",), "pulse": (), "close": ("task_id",),
    "steer": ("task_id", "instruction"), "intervene": ("task_id", "instruction"),
    "answer": ("task_id", "instruction"),
}
VALUES = {
    "guide": ("me",), "doctor": (), "models": (),
    "cast": ("to", "me", "model", "effort", "diff", "resume", "mode"),
    "start": ("to", "me", "model", "effort", "remote", "mode"),
    "watch": ("until", "timeout"), "pulse": (), "close": (),
    "steer": ("command_id",), "intervene": ("command_id",),
    "answer": ("question_id", "command_id"),
}
FLAGS = {"doctor": ("live",), "cast": ("force",), "start": ("allow_dirty", "force"),
         "close": ("abandon",)}
FIELDS = {key for group in (*POSITIONALS.values(), *VALUES.values()) for key in group} | {"task_id"}
DESCRIPTION = "Run call-cli v2. Use guide for supported scenes, runtime tiers and next steps."
SCHEMA = {"name": "call_cli", "description": DESCRIPTION, "parameters": {
    "type": "object", "required": ["action"], "additionalProperties": False, "properties": {
        "action": {"type": "string", "enum": list(POSITIONALS)},
        **{key: {"type": "string"} for key in sorted(FIELDS)},
        **{key: {"type": "boolean"} for group in FLAGS.values() for key in group},
    },
}}


STDERR_LIMIT = 800


def _stderr_summary(text):
    if not text:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    cleaned = text.strip()
    if len(cleaned) <= STDERR_LIMIT:
        return cleaned
    return cleaned[: STDERR_LIMIT - 3] + "..."


def handle(args, **_):
    try:
        action = args["action"]
        keys = POSITIONALS[action]
        if action == "pulse" and args.get("task_id"):
            keys = ("task_id",)
        values, flags = VALUES[action], FLAGS.get(action, ())
        if set(args) - {"action", *keys, *values, *flags}:
            raise ValueError("Unsupported argument for " + action)
        if action == "answer" and not args.get("question_id"):
            raise ValueError("answer requires question_id")
        positional = [args[key] for key in keys]
        if any(not isinstance(value, str) or not value for value in positional):
            raise ValueError("Expected nonempty string arguments")
        options = ["--" + key.replace("_", "-") + "=" + args[key] for key in values if key in args]
        options += ["--" + key.replace("_", "-") for key in flags if args.get(key) is True]
        shim = Path.home() / ".local/bin/call-cli-v2"
        result = subprocess.run(
            [str(shim), action, "--json", *options, "--", *positional],
            capture_output=True, text=True, timeout=3650, check=False,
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
    ctx.register_tool(name="call_cli", toolset="call_cli", schema=SCHEMA, handler=handle,
                      check_fn=lambda: ctx.get_config("enabled", False) is True,
                      description=DESCRIPTION)
