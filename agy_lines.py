"""AGY wire-text predicates and sentinels.

Pure text rules over AGY stream output: no backend, transport or store imports, so
every AGY module can depend on this leaf without creating a cycle.
"""
import re


AGY_FATAL_LINE = '\u26a0 Agent execution terminated due to error.'
AGY_INVALID_OUTPUT_LINE = '\u26a0 Model produced invalid output.'
AGY_INTERRUPTED_LINE = 'The stream was interrupted. Please continue the task you were working on.'
_GRPC_STATUS = (
    'CANCELLED|UNKNOWN|INVALID_ARGUMENT|DEADLINE_EXCEEDED|NOT_FOUND|ALREADY_EXISTS'
    '|PERMISSION_DENIED|RESOURCE_EXHAUSTED|FAILED_PRECONDITION|ABORTED|OUT_OF_RANGE'
    '|UNIMPLEMENTED|INTERNAL|UNAVAILABLE|DATA_LOSS|UNAUTHENTICATED'
)
_PROVIDER_ERROR_LINE_RE = re.compile(
    r'^(?:\u26a0\s*)?(?:API error\b[^\r\n]*'
    r'|(?:%s)\s*(?:\(code\s*\d{3}\))?:[^\r\n?]*)$' % _GRPC_STATUS, re.IGNORECASE)
BOARD_HINT_RE = re.compile(
    r'Run /swarm board(?: \(default shortcut [^()\r\n]+\))?'
    r'(?: to open the live board)?\.?'
)
def fatal_error(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines) and lines[-1] == AGY_FATAL_LINE
def is_board_navigation_only(text):
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    return bool(lines) and all(BOARD_HINT_RE.fullmatch(line) for line in lines)
def is_usable_answer_line(line_text):
    """True when a line carries answer content rather than board chrome or a diagnostic."""
    stripped = (line_text or '').strip()
    return (bool(stripped)
            and not is_board_navigation_only(stripped)
            and is_standalone_incomplete_diagnostic(stripped) is None
            and stripped != AGY_FATAL_LINE
            and stripped != AGY_INVALID_OUTPUT_LINE)
def is_standalone_incomplete_diagnostic(text):
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    non_nav = [line for line in lines if not BOARD_HINT_RE.fullmatch(line)]
    if not non_nav:
        return None
    has_interrupted = False
    has_provider_error = False
    has_invalid_output = False
    for line in non_nav:
        if line == AGY_INTERRUPTED_LINE:
            has_interrupted = True
        elif _PROVIDER_ERROR_LINE_RE.fullmatch(line):
            has_provider_error = True
        elif line == AGY_INVALID_OUTPUT_LINE:
            has_invalid_output = True
        else:
            return None
    if has_interrupted:
        return 'interrupted'
    if has_provider_error:
        return 'provider_error'
    if has_invalid_output:
        return 'invalid_output'
    return None
