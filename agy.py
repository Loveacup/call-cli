"""AGY-only approval, prompt guidance and business-outcome policy.

The coordinator, transport and task lifecycle remain shared with other agents.
"""
import json
import re
try:
    from .acpx_backend import AcpxBackend
except ImportError:
    from acpx_backend import AcpxBackend

try:
    from .agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                            BOARD_HINT_RE, fatal_error, is_board_navigation_only,
                            is_standalone_incomplete_diagnostic, is_usable_answer_line)
    from .agy_policy import (AGY_APPROVALS, is_skip_permissions, outcome_note, permission_mode,
                             prompt_guidance)
except ImportError:
    from agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                           BOARD_HINT_RE, fatal_error, is_board_navigation_only,
                           is_standalone_incomplete_diagnostic, is_usable_answer_line)
    from agy_policy import (AGY_APPROVALS, is_skip_permissions, outcome_note, permission_mode,
                            prompt_guidance)




















class AgyBackend(AcpxBackend):
    def validate_selection(self, model, effort):
        if model is None:
            raise ValueError('AGY requires an explicit discovered model selected by the initiating CLI')
        super().validate_selection(model, None)
        super().validate_selection(effort, None)

    def prepare_start(self, model, effort, approval):
        self.validate_selection(model, effort)
        approval = 'skip-permissions' if approval is None else approval
        if approval not in AGY_APPROVALS:
            raise ValueError('agy_approval must be skip-permissions, approve-all, or approve-reads')
        fields = dict(agy_approval=approval, **{k:v for k,v in dict(model=model, effort=effort).items() if v is not None})
        if approval == 'skip-permissions':
            fields['execution_policy'] = 'native-skip'
        return fields

    def agent_argv(self, task):
        if is_skip_permissions(task):
            return ['agy', 'acp', '--dangerously-skip-permissions']
        return ['agy', 'acp']

    def agent_args(self, task):
        return ['--agent', ' '.join(self.agent_argv(task))]

    def permission_mode(self, task):
        return permission_mode(task)

    def prompt_guidance(self, task):
        return prompt_guidance(task)

    def pre_prompt(self, store, task, emit):
        diagnostic = dict(approval=self.permission_mode(task), permission_decisions='unobservable',
                          reason='Public Shared Runtime events do not expose permission decisions')
        store.update(task['id'], permission_diagnostics=diagnostic)
        emit('permissions', json.dumps(diagnostic))

    def outcome_note(self, decoder, exit_code, state):
        return outcome_note(decoder, exit_code, state)

    def run(self, store, task, emit):
        if task.get('backend') == 'oar':
            try:
                from .backends import backend_for
            except ImportError:
                from backends import backend_for
            return backend_for(task).run(store, task, emit)
        if task.get('agy_swarm') != 'native':
            return super().run(store, task, emit)
        try:
            from .agy_native import run_native
        except ImportError:
            from agy_native import run_native
        return run_native(store, task, emit, self.prompt_guidance(task))

    def control(self, task, action, timeout=20):
        if task.get('backend') == 'oar':
            try:
                from .backends import backend_for
            except ImportError:
                from backends import backend_for
            return backend_for(task).control(task, action, timeout)
        if task.get('agy_swarm') == 'native':
            raise ValueError('Native ACP control belongs to the claimed single owner; no ACPX control permitted')
        return super().control(task, action, timeout)
