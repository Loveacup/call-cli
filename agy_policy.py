"""AGY approval policy, prompt guidance and settlement wording.

Pure functions over task fields and decoder attributes. They depend only on the
wire-text leaf, so every AGY module can share them without importing another one.
"""
try:
    from .agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                            fatal_error, is_standalone_incomplete_diagnostic)
except ImportError:
    from agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                           fatal_error, is_standalone_incomplete_diagnostic)


AGY_APPROVALS = {'skip-permissions', 'approve-all', 'approve-reads'}
def is_skip_permissions(task):
    return task.get('execution_policy') == 'native-skip' or task.get('agy_approval') == 'skip-permissions'
def permission_mode(task):
    # Missing persisted fields are legacy tasks, not permission to widen access.
    value = task.get('agy_approval')
    if value is not None:
        if value not in AGY_APPROVALS:
            raise ValueError('agy_approval must be skip-permissions, approve-all, or approve-reads')
        return 'approve-all' if value == 'skip-permissions' else value
    if task.get('execution_policy') == 'native-skip':
        return 'approve-all'
    return 'approve-all' if task['write'] else 'approve-reads'
def prompt_guidance(task):
    mode = permission_mode(task)
    if is_skip_permissions(task):
        return ('Prefer native read/search tools for reading and searching. '
                'Tool approval policy: skip-permissions (native CLI permission, sandbox, and directory prompts skipped; parent fallback approve-all). '
                'Shell execution is approved within the stated task scope. '
                'This policy does not expand business task authorization, task identity, or writer lock.\n\n')
    return ('Prefer native read/search tools for reading and searching. '
            'Tool approval policy: '+mode+'. '
            + ('Shell execution is approved within the stated task scope. '
               if mode == 'approve-all' else
               'Read/search requests are approved; shell/write requests are denied non-interactively. ')
            + 'This approval policy is not a filesystem sandbox and does not expand task authorization.\n\n')
def outcome_note(decoder, exit_code, state):
    reason = None
    standalone_diag = (
        is_standalone_incomplete_diagnostic(decoder.final_answer)
        if state == 'completed' and decoder.stop_reason == 'end_turn'
        else None
    )
    if fatal_error(decoder.text):
        reason = 'AGY reported a fatal execution error (final line "'+AGY_FATAL_LINE+'")'
    elif decoder.final_answer.strip() == AGY_INVALID_OUTPUT_LINE or standalone_diag == 'invalid_output':
        # Observed error-only response, not arbitrary prose mentioning an error.
        return ('AGY reported "'+AGY_INVALID_OUTPUT_LINE+'"; no usable final answer '
                'although the protocol ended '+str(decoder.stop_reason)+' with exit '+str(exit_code)
                +'; turn not completed, outcome unknown, no automatic replay.')
    elif standalone_diag == 'interrupted':
        return ('AGY reported stream interruption ("'+AGY_INTERRUPTED_LINE+'"); no usable final answer '
                'although the protocol ended '+str(decoder.stop_reason)+' with exit '+str(exit_code)
                +'; turn not completed, outcome unknown, no automatic replay.')
    elif standalone_diag == 'provider_error':
        return ('AGY reported a provider API error diagnostic without a usable final answer '
                'although the protocol ended '+str(decoder.stop_reason)+' with exit '+str(exit_code)
                +'; turn not completed, outcome unknown, no automatic replay.')
    elif (exit_code == 0 and not decoder.failed and decoder.stop_reason == 'end_turn'
          and state == 'completed' and decoder.tool_failed and not decoder.final_answer.strip()):
        reason = 'AGY tool failed without a final answer'
    if reason:
        return (reason+' although the protocol ended '+str(decoder.stop_reason)+' with exit '
                +str(exit_code)+'; turn not completed, outcome unknown, no automatic replay. '
                'Tool failure cause unknown; permission decisions are not observable in the public Shared Runtime events.')
    return None
