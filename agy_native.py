"""AGY-only ACP owner. Observes native background work without driving it."""
try:
    from .agy_replay import (ProtocolError,
_DEGRADABLE_HISTORY_REASONS,
_TOOL_STATUS_RANK,
_agent_chunks,
_attribute_attempt_updates,
_check_degraded_drained_tools,
_coalesce_message_slots,
_coalesce_user_chunks,
_collect_reconcile_tools,
_entry_text,
_extract_post_dialogue_entries,
_has_attributed_load_fatal,
_has_completed_fatal_line,
_history_diagnostic,
_iter_retry_streams,
_iter_salvage_slices,
_prior_turn_tool_ids,
_reconcile_drained,
_reconcile_drained_tools,
_reconcile_non_tail_slots,
_reconcile_retry_messages,
_retry_pipe_tool_ids,
_safe_slot_type,
_safe_tool_status,
_salvage_wire_signals,
_slice_after_prompt_boundary,
_text_len,
_tool_history_conflict,
_updates_have_fatal,
additions,
dialogue_body,
first_replay,
history_sections,
pending_question,
snapshot,
snapshot_tolerant)
except ImportError:
    from agy_replay import (ProtocolError,
_DEGRADABLE_HISTORY_REASONS,
_TOOL_STATUS_RANK,
_agent_chunks,
_attribute_attempt_updates,
_check_degraded_drained_tools,
_coalesce_message_slots,
_coalesce_user_chunks,
_collect_reconcile_tools,
_entry_text,
_extract_post_dialogue_entries,
_has_attributed_load_fatal,
_has_completed_fatal_line,
_history_diagnostic,
_iter_retry_streams,
_iter_salvage_slices,
_prior_turn_tool_ids,
_reconcile_drained,
_reconcile_drained_tools,
_reconcile_non_tail_slots,
_reconcile_retry_messages,
_retry_pipe_tool_ids,
_safe_slot_type,
_safe_tool_status,
_salvage_wire_signals,
_slice_after_prompt_boundary,
_text_len,
_tool_history_conflict,
_updates_have_fatal,
additions,
dialogue_body,
first_replay,
history_sections,
pending_question,
snapshot,
snapshot_tolerant)
import json
import math
import re
import os
import selectors
import subprocess
import time
import hashlib
import unicodedata

try:
    from .events import (EventDecoder, SESSION_UPDATE_KINDS, SUBSTANTIVE_EVENT_KINDS,
                         TOOL_STATUSES, safe_tool_id, safe_tool_kind, safe_tool_name)
    from .transport import command, protocol_prompt
    from .skills import stage, guidance
    from .updates import device_lock
except ImportError:
    from events import (EventDecoder, SESSION_UPDATE_KINDS, SUBSTANTIVE_EVENT_KINDS,
                        TOOL_STATUSES, safe_tool_id, safe_tool_kind, safe_tool_name)
    from transport import command, protocol_prompt
    from skills import stage, guidance
    from updates import device_lock


COMMAND_ADVERTISE_COLD_TIMEOUT = 2.0
COMMAND_ADVERTISE_SETTLE_TIMEOUT = 0.5
# A turn that shows no visible progress for this many consecutive review windows is
# declared stalled rather than poked forever; see review() below.
MAX_QUIET_REVIEWS = 3


def _parse_handoff_grace(raw, default=120.0):
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) and val >= 0 else default


def _read_handoff_window(env_name, fallback):
    raw = os.environ.get(env_name)
    if raw is not None and raw.strip():
        return _parse_handoff_grace(raw, float(fallback))
    return float(fallback)


HANDOFF_GRACE = _parse_handoff_grace(os.environ.get('CALL_CLI_HANDOFF_GRACE'), 120.0)
HANDOFF_CEILING = _parse_handoff_grace(os.environ.get('CALL_CLI_HANDOFF_CEILING'), 600.0)


def _handoff_grace():
    return _read_handoff_window('CALL_CLI_HANDOFF_GRACE', HANDOFF_GRACE)


def _handoff_ceiling():
    return _read_handoff_window('CALL_CLI_HANDOFF_CEILING', HANDOFF_CEILING)




class NativeOwner:
    """One stdio connection, one outstanding request, no concurrent attachment."""
    def __init__(self, task):
        self.task = task
        self.session_id = None
        self.model_config_value = None
        self.created_session = False
        self.prompt_returned = False
        self.request_cancel_sent = False
        self.serial = 0
        self.buffer = b''
        self.permission_decisions = []
        self.review = None
        self.review_blocked = False
        self.available_commands = set()
        self.commands_advertised_count = 0
        self.permission_handler = None
        self.workflow_identity = {}
        self.approval_wait_seconds = 0.0
        self.pending_drained = []
        self.drain_workflow_calls = set()
        self.drained_public_text = ''
        self.drained_line_pending = ''
        self.last_load_drained = 0
        self.last_load_retried = False
        self.pending_retry_state = None
        self.fatal_observed = False
        self.history_degraded = False
        self.last_history_diagnostic = None
        self.resumed_prompt_boundary = None
        self.last_rpc_phase = 'setup'
        skip = (task.get('execution_policy') == 'native-skip'
                or task.get('agy_approval') == 'skip-permissions')
        argv = ['agy', 'acp', '--disable-telemetry']
        if skip:
            argv.append('--dangerously-skip-permissions')
        self.proc = subprocess.Popen(command(task['device'], task.get('shell', 'posix'),
            argv), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
            cwd=task['cwd'] if task['device'] == 'local' else None)
        self.poller = selectors.DefaultSelector()
        self.poller.register(self.proc.stdout, selectors.EVENT_READ)

    def send(self, value):
        self.proc.stdin.write((json.dumps(dict(jsonrpc='2.0', **value))+'\n').encode())
        self.proc.stdin.flush()

    def notify_cancel(self):
        if getattr(self, 'request_cancel_sent', False):
            return
        # A failed send has unknown effects; never replay it on this owner.
        self.request_cancel_sent = True
        self.last_rpc_phase = 'session/cancel'
        self.send(dict(method='session/cancel', params=dict(sessionId=self.session_id)))

    def request(self, method, params, *, timeout=60, check_cancel=None, on_update=None):
        drain_mode = (method is None and params is None)
        stop_on_advertise = bool(params.get('stop_on_advertise')) if (method is None and isinstance(params, dict)) else False
        initial_adv_count = params.get('initial_advertised_count', 0) if (method is None and isinstance(params, dict)) else 0
        self.last_rpc_phase = method or ('drain' if drain_mode else 'capability_observation')
        ident = None
        if method is not None:
            self.serial += 1
            ident = self.serial
            self.send(dict(id=ident, method=method, params=params))
        updates = []
        checked_updates = []
        workflow_calls = getattr(self, 'drain_workflow_calls', set()) if drain_mode else set()
        try:
            from .agy_lines import AGY_FATAL_LINE, fatal_error
        except ImportError:
            from agy_lines import AGY_FATAL_LINE, fatal_error
        public_text = ''
        line_pending = ''
        load_boundary = getattr(self, 'resumed_prompt_boundary', None) if method == 'session/load' else None
        load_after_boundary = (load_boundary is None)
        load_fatal = False
        load_user_buf = None
        prev_review_blocked = getattr(self, 'review_blocked', False)
        def _flush_load_user():
            nonlocal load_user_buf, load_after_boundary, load_fatal, workflow_calls, public_text, line_pending, checked_updates
            if load_boundary is None or load_user_buf is None:
                return
            utext = load_user_buf
            load_user_buf = None
            if utext == load_boundary or utext.endswith(load_boundary):
                load_after_boundary = True
                load_fatal = False
                workflow_calls = set()
                public_text = ''
                line_pending = ''
                checked_updates = []
            elif utext and not utext.startswith('CALLCLI_DIALOGUE '):
                load_after_boundary = False
                load_fatal = False
                workflow_calls = set()
                public_text = ''
                line_pending = ''
                checked_updates = []
        def review():
            if not cancel_sent and not getattr(self, 'review_blocked', False) and self.review is not None:
                self.review()
        deadline = None if drain_mode else (time.monotonic()+timeout if timeout is not None else None)
        cancel_sent = False
        while True:
            if drain_mode and len(updates) >= 4096:
                return {}, updates
            if method is None and isinstance(params, dict):
                if params.get('command') in self.available_commands:
                    return {}, updates
                if stop_on_advertise and getattr(self, 'commands_advertised_count', 0) > initial_adv_count:
                    return {}, updates
            if check_cancel and check_cancel() and not cancel_sent:
                self.notify_cancel()
                cancel_sent = True
                if drain_mode:
                    return {}, updates
                deadline = time.monotonic()+25
            if deadline is not None and time.monotonic() >= deadline:
                if method is None:
                    return {}, updates
                raise ProtocolError('Native ACP control did not settle; effects unknown')
            if b'\n' not in self.buffer:
                if not self.poller.select(0 if drain_mode else .1):
                    if drain_mode:
                        return {}, updates
                    review()
                    continue
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    raise ProtocolError('Native ACP disconnected; effects unknown')
                self.buffer += chunk
                continue
            line, self.buffer = self.buffer.split(b'\n', 1)
            try:
                frame = json.loads(line)
            except (ValueError, UnicodeError):
                raise ProtocolError('Invalid native ACP frame') from None
            if frame.get('method') and 'id' in frame:
                if method is None and not drain_mode:
                    self.send(dict(id=frame['id'],result=dict(outcome=dict(outcome='cancelled'))))
                    raise ProtocolError('Unexpected callback during capability observation; no prompt')
                waited = getattr(self,'approval_wait_seconds',0.0)
                self._callback(frame)
                if deadline is not None:
                    deadline += getattr(self,'approval_wait_seconds',0.0)-waited
            elif frame.get('method') == 'session/update':
                if self.session_id and frame.get('params', {}).get('sessionId') != self.session_id:
                    raise ProtocolError('Native update session mismatch')
                raw = frame.get('params', {}).get('update', {})
                if (self.task.get('agy_mode')=='dynamic' and getattr(self,'close_attempted',False)
                        and raw.get('sessionUpdate')!='available_commands_update'):
                    raise ProtocolError('Dynamic activity during unload; retain HOLD')
                if raw.get('sessionUpdate') == 'available_commands_update':
                    self.commands_advertised_count = getattr(self, 'commands_advertised_count', 0) + 1
                    self.available_commands = {entry['name'] for entry in raw.get('availableCommands', [])
                        if isinstance(entry, dict) and isinstance(entry.get('name'), str)}
                raw_kind = raw.get('sessionUpdate')
                if load_boundary is not None:
                    if raw_kind == 'user_message_chunk':
                        if load_user_buf is None:
                            if load_after_boundary and line_pending.strip() == AGY_FATAL_LINE:
                                self.review_blocked = True
                                load_fatal = True
                            line_pending = ''
                            load_user_buf = ''
                        raw_content = raw.get('content')
                        utext = raw_content.get('text', '') if isinstance(raw_content, dict) else ''
                        if isinstance(utext, str):
                            load_user_buf += utext
                    elif raw_kind in {'tool_call', 'tool_call_update', 'agent_message_chunk'}:
                        _flush_load_user()
                if self.task.get('agy_mode')=='dynamic' and load_after_boundary:
                    self.validate_workflow_update(raw, workflow_calls)
                update = normalize(frame.get('params', {}).get('update', {}))
                if update is not None:
                    updates.append(update)
                    if load_after_boundary and not (load_boundary is not None and update['sessionUpdate'] == 'user_message_chunk'):
                        checked_updates.append(update)
                        if update['sessionUpdate'] == 'agent_message_chunk':
                            chunk = update['content']['text']
                            public_text = (public_text+chunk)[-64000:]
                            if fatal_error(public_text):
                                # Suppress ordinary reminders without publishing unverified load history.
                                self.review_blocked = True
                            parts = (line_pending + chunk).split('\n')
                            for seg in parts[:-1]:
                                if seg.strip() == AGY_FATAL_LINE:
                                    self.review_blocked = True
                                    if method == 'session/load' and load_boundary is not None:
                                        load_fatal = True
                                    elif method in {'session/prompt', 'session/load'}:
                                        self.fatal_observed = True
                            line_pending = parts[-1][-64000:]
                        elif update['sessionUpdate'] in {'tool_call', 'user_message_chunk'}:
                            if line_pending.strip() == AGY_FATAL_LINE:
                                self.review_blocked = True
                                if method == 'session/load' and load_boundary is not None:
                                    load_fatal = True
                                elif method in {'session/prompt', 'session/load'}:
                                    self.fatal_observed = True
                            line_pending = ''
                    if on_update is not None:
                        on_update(update)
            elif 'id' in frame and not frame.get('method'):
                if method is None:
                    raise ProtocolError('Unexpected native ACP response')
                if frame.get('id') == ident:
                    if 'error' in frame:
                        error = frame['error']
                        self.last_rpc_error = error
                        # Exact structured not-found is used only as close readback.
                        # AGY 1.5.23 answers a closed session with -32002, older builds with -32602.
                        if (error.get('code') in {-32602, -32002} and error.get('message') in
                                {'Session not found', 'Session not found: '+str(self.session_id)}):
                            raise ProtocolError('session_not_found')
                        raise ProtocolError('Native ACP request rejected: '+method)
                    if not isinstance(frame.get('result'), dict):
                        raise ProtocolError('Native ACP omitted structured result')
                    if method == 'session/prompt':
                        self.prompt_returned = True
                    if load_boundary is not None:
                        _flush_load_user()
                        # Keep resumed session/load fatal evidence provisional until shared chronology/ID attribution runs.
                        self.review_blocked = prev_review_blocked or getattr(self, 'fatal_observed', False)
                    elif method in {'session/prompt', 'session/load'} and load_after_boundary and (
                        load_fatal
                        or line_pending.strip() == AGY_FATAL_LINE
                        or fatal_error(public_text)
                        or _has_completed_fatal_line(checked_updates, require_terminated=False)
                    ):
                        self.review_blocked = True
                        self.fatal_observed = True
                    return frame['result'], updates
            if not drain_mode:
                review()

    def drain_pending(self, *, check_cancel=None):
        try:
            from .agy_lines import AGY_FATAL_LINE, fatal_error
        except ImportError:
            from agy_lines import AGY_FATAL_LINE, fatal_error
        _, updates = self.request(None, None, timeout=0, check_cancel=check_cancel)
        line_pending = getattr(self, 'drained_line_pending', '')
        for update in updates:
            self.pending_drained.append(update)
            if update['sessionUpdate'] == 'agent_message_chunk':
                chunk = update['content']['text']
                self.drained_public_text = (self.drained_public_text + chunk)[-64000:]
                if fatal_error(self.drained_public_text):
                    self.review_blocked = True
                parts = (line_pending + chunk).split('\n')
                for seg in parts[:-1]:
                    if seg.strip() == AGY_FATAL_LINE:
                        self.review_blocked = True
                        self.fatal_observed = True
                line_pending = parts[-1][-64000:]
                if line_pending.strip() == AGY_FATAL_LINE:
                    self.review_blocked = True
            elif update['sessionUpdate'] in {'tool_call', 'user_message_chunk'}:
                if line_pending.strip() == AGY_FATAL_LINE:
                    self.review_blocked = True
                    self.fatal_observed = True
                line_pending = ''
        self.drained_line_pending = line_pending
        return updates

    def ensure_command_advertised(self, native_command, *, cold_timeout=None, settle_timeout=None):
        if native_command in self.available_commands:
            return True
        cold = COMMAND_ADVERTISE_COLD_TIMEOUT if cold_timeout is None else cold_timeout
        settle = COMMAND_ADVERTISE_SETTLE_TIMEOUT if settle_timeout is None else settle_timeout
        if getattr(self, 'commands_advertised_count', 0) == 0:
            if cold > 0:
                self.request(
                    None,
                    dict(command=native_command, stop_on_advertise=True, initial_advertised_count=0),
                    timeout=cold,
                )
            if native_command in self.available_commands:
                return True
        if getattr(self, 'commands_advertised_count', 0) > 0:
            if settle > 0:
                self.request(None, dict(command=native_command), timeout=settle)
            return native_command in self.available_commands
        return False

    def validate_workflow_update(self, raw, calls):
        if raw.get('sessionUpdate') not in {'tool_call','tool_call_update'}:
            return
        ident = safe_tool_id(raw.get('toolCallId'))
        title = raw.get('name') or raw.get('title')
        known = self.workflow_identity.get(ident)
        if title!='run_workflow' and known is None:
            return
        if not ident or (title is not None and title!='run_workflow'):
            raise ProtocolError('Dynamic workflow identity conflict; retain HOLD')
        if raw['sessionUpdate']=='tool_call':
            if ident in calls:
                raise ProtocolError('Dynamic repeated workflow creation; retain HOLD')
            calls.add(ident)
        hashes = []
        for key in ('args','rawInput'):
            if key not in raw:
                continue
            value = raw[key]
            if not isinstance(value,dict):
                raise ProtocolError('Dynamic argument evidence type unsupported; script identity unverified, retain HOLD')
            if 'ScriptPath' in value:
                raise ProtocolError('Dynamic ScriptPath workflow unsupported; script identity unverified, retain HOLD')
            if 'Script' in value:
                if not isinstance(value['Script'], str):
                    raise ProtocolError('Dynamic Script type conflict; retain HOLD')
                encoded = value['Script'].encode('utf-8')
                if not encoded or len(encoded) > 128000:
                    raise ProtocolError('Dynamic Script size bounds conflict; retain HOLD')
                hashes.append(hashlib.sha256(encoded).hexdigest())
        if raw['sessionUpdate'] == 'tool_call_update' and known is None:
            raise ProtocolError('Dynamic workflow update precedes observed Script identity; retain HOLD')
        if raw['sessionUpdate'] == 'tool_call' and not hashes and known is None and raw.get('status') in {'completed', 'failed'}:
            raise ProtocolError('Dynamic terminal workflow lacks observed Script identity; retain HOLD')
        if len(set(hashes))>1 or (known is not None and hashes and known!=hashes[0]):
            raise ProtocolError('Dynamic raw Script changed or conflicted; retain HOLD')
        if hashes:
            self.workflow_identity[ident] = hashes[0]

    def _callback(self, frame):
        if frame['method'] != 'session/request_permission':
            self.send(dict(id=frame['id'], error=dict(code=-32601, message='Client operation unavailable')))
            return
        params = frame.get('params', {})
        root = params.get('sessionId') == self.session_id
        tool = params.get('toolCall', {})
        if self.task.get('agy_mode')=='dynamic' and getattr(self,'close_attempted',False):
            self.send(dict(id=frame['id'],result=dict(outcome=dict(outcome='cancelled'))))
            raise ProtocolError('Dynamic permission during unload rejected; retain HOLD')
        if (root and self.task.get('agy_mode') == 'dynamic' and self.permission_handler is not None
                and (tool.get('name') or tool.get('title'))=='run_workflow'):
            self.permission_handler(frame)
            return
        native_skip = (self.task.get('execution_policy') == 'native-skip'
                       or self.task.get('agy_approval') == 'skip-permissions')
        allow = root and (native_skip or self.task.get('agy_approval') == 'approve-all' or tool.get('kind') in {'read', 'search'})
        wanted = 'allow_once' if allow else 'reject_once'
        kinds = {'allow_once','allow_always','reject_once','reject_always'}
        option_kinds = sorted({o.get('kind') for o in params.get('options', []) if o.get('kind') in kinds})
        option = next((o.get('optionId') for o in params.get('options', []) if o.get('kind') == wanted), None) if root else None
        if root and native_skip and option is None:
            option = next((o.get('optionId') for o in params.get('options', []) if o.get('kind') == 'allow_always'), None)
            if option is not None:
                wanted = 'allow_always'
        outcome = dict(outcome='selected', optionId=option) if option else dict(outcome='cancelled')
        diagnostic = dict(rpc_id=frame['id'] if type(frame.get('id')) is int else None,
            scope='root' if root else 'foreign', tool=safe_tool_id(tool.get('toolCallId')),
            kind=safe_tool_kind(tool.get('kind')), option_kinds=option_kinds, allowed=allow and bool(option),
            choice=wanted if option else 'cancelled', reason=('foreign_session' if not root else
                'selected' if option else wanted+'_unavailable'), response_sent_at=None)
        self.permission_decisions.append(diagnostic)
        try:
            self.send(dict(id=frame['id'], result=dict(outcome=outcome)))
            diagnostic['response_sent_at']=time.time()
        except (OSError, ValueError):
            diagnostic['send_error']='permission_response_failed'
            raise ProtocolError('Permission response send failed; effects unknown') from None
        if not root:
            raise ProtocolError('Permission session mismatch')

    def initialize(self):
        info, _ = self.request('initialize', dict(protocolVersion=1,
            clientCapabilities=dict(fs=dict(readTextFile=False, writeTextFile=False), terminal=False),
            clientInfo=dict(name='call-cli-native-owner', version='1')))
        caps = info.get('agentCapabilities', {})
        session_caps = caps.get('sessionCapabilities', {})
        if not caps.get('loadSession') or 'close' not in session_caps:
            raise ProtocolError('Native ACP load/close capability required')
        self.session_capabilities = dict(session_caps)
        self.resume_supported = ('resume' in self.session_capabilities)
        return info

    def resume(self):
        if not getattr(self, 'resume_supported', False):
            raise ProtocolError('Native ACP resume capability required')
        result, _ = self.request('session/resume', dict(sessionId=self.session_id, **self.workspace()))
        if result.get('sessionId') != self.session_id:
            raise ProtocolError('Native resume identity mismatch')
        self.model_config_value = next(
            (o.get('currentValue') for o in result.get('configOptions', []) if o['id'] == 'model'),
            self.model_config_value,
        )
        return result

    def new(self):
        result, _ = self.request('session/new', self.workspace())
        sid = result.get('sessionId')
        if not isinstance(sid, str) or not sid:
            raise ProtocolError('Native ACP session identity missing')
        self.session_id = sid
        self.created_session = True
        self.model_config_value = next((o.get('currentValue') for o in result.get('configOptions', []) if o['id'] == 'model'), None)
        return result

    def workspace(self):
        return dict(cwd=self.task['cwd'], mcpServers=[])

    def load(self, *, reconcile_stream=False, check_cancel=None):
        if not reconcile_stream:
            result, updates = self.request('session/load', dict(sessionId=self.session_id, **self.workspace()))
            self.last_load_updates = updates
            if result.get('sessionId') != self.session_id:
                raise ProtocolError('Native load identity mismatch')
            return result, snapshot(updates)
        self.last_load_retried = False
        pre_drained = self.drain_pending(check_cancel=check_cancel)
        self.last_load_drained = len(self.pending_drained)
        if check_cancel and check_cancel():
            return {}, []
        result, updates = self.request(
            'session/load', dict(sessionId=self.session_id, **self.workspace()), check_cancel=check_cancel
        )
        if result.get('sessionId') != self.session_id:
            raise ProtocolError('Native load identity mismatch')
        if check_cancel and check_cancel():
            return result, []
        prior_retry = getattr(self, 'pending_retry_state', None)
        orphan, dup = _inverted_tool_counts(updates)
        if orphan or dup:
            self.last_load_retried = True
            d1_updates = list(pre_drained) if prior_retry is not None else list(self.pending_drained)
            d2_updates = self.drain_pending(check_cancel=check_cancel)
            self.last_load_drained += len(d2_updates)
            if prior_retry is not None:
                if pre_drained:
                    prior_retry['d2_updates'] = list(prior_retry['d2_updates']) + list(pre_drained)
                self.pending_retry_state = dict(
                    d1_updates=[], attempt_updates=updates, d2_updates=d2_updates, prior=prior_retry,
                )
            else:
                self.pending_retry_state = dict(
                    d1_updates=d1_updates, attempt_updates=updates, d2_updates=d2_updates,
                )
            if check_cancel and check_cancel():
                return {}, []
            result, updates = self.request(
                'session/load', dict(sessionId=self.session_id, **self.workspace()), check_cancel=check_cancel
            )
            if result.get('sessionId') != self.session_id:
                raise ProtocolError('Native load identity mismatch')
            if check_cancel and check_cancel():
                return result, []
            orphan, dup = _inverted_tool_counts(updates)
            if orphan or dup:
                err_snap = snapshot_tolerant(updates)
                self.history_degraded = True
                self.last_history_diagnostic = _history_diagnostic(
                    'inverted_tool_replay', (), err_snap,
                    call_site='load', interaction_seq=None,
                    orphan_tool_updates=orphan, duplicate_tool_creates=dup,
                    load_retried=True, drained_before_load=self.last_load_drained,
                )
                if hasattr(self, 'drain_workflow_calls'):
                    self.drain_workflow_calls.clear()
                self.last_load_updates = updates
                return result, err_snap
        elif prior_retry is not None and pre_drained:
            prior_retry['d2_updates'] = list(prior_retry['d2_updates']) + list(pre_drained)
        if hasattr(self, 'drain_workflow_calls'):
            self.drain_workflow_calls.clear()
        self.last_load_updates = updates
        return result, snapshot(updates)

    def select(self, metadata, *, allow_load=True):
        config = {o['id']: o for o in metadata.get('configOptions', [])}
        catalog = {o.get('modelId') for o in metadata.get('models', {}).get('availableModels', [])}
        families = {o.get('value') for o in config.get('model', {}).get('options', [])}
        efforts = {o.get('value') for o in config.get('thought_level', {}).get('options', [])}
        current_effort = config.get('thought_level', {}).get('currentValue')
        def resolve(requested, intent, effort=None):
            if requested in catalog:
                if requested in families:
                    if effort is not None:
                        raise ProtocolError('Standalone advertised model has no effort mapping; no prompt')
                    return requested, requested, None
                pairs = [(family, level) for family in families for level in efforts
                         if family+'-'+level == requested]
                if len(pairs) != 1:
                    raise ProtocolError('Exact model has no unambiguous advertised config mapping')
                family, level = pairs[0]
                if effort is not None and level != effort:
                    raise ProtocolError('Explicit model and effort disagree')
                return requested, family, level
            family = requested if requested is not None else intent
            level = effort if effort is not None else current_effort
            if family not in families or level not in efforts:
                raise ProtocolError('Model family or effort is not advertised; no fallback or prompt')
            matches = [exact for exact in catalog if exact == family+'-'+str(level)]
            if len(matches) != 1:
                raise ProtocolError('Model family cannot resolve uniquely in advertised catalog')
            exact = matches[0]
            pairs = [(candidate, effort_value) for candidate in families for effort_value in efforts
                     if candidate+'-'+effort_value == exact]
            if pairs != [(family, level)]:
                raise ProtocolError('Exact model has no unambiguous advertised config mapping')
            return exact, family, level
        requested = {key:self.task.get(key) for key in ('model', 'effort', 'agy_worker_model')}
        coordinator = self.task.get('model')
        mutated_config = False
        coordinator_family = None
        coordinator_metadata = metadata
        resume_current_model = None
        if not allow_load:
            models_meta = metadata.get('models')
            resume_current_model = models_meta.get('currentModelId') if isinstance(models_meta, dict) else None
            if not isinstance(resume_current_model, str) or not resume_current_model:
                raise ProtocolError('Native exact coordinator selection readback mismatch')
        if not efforts and not (coordinator in catalog and coordinator in families):
            if coordinator in catalog:
                candidates = [candidate for candidate in families if coordinator.startswith(candidate+'-')]
                if len(candidates) != 1:
                    raise ProtocolError('Coordinator exact model has ambiguous advertised config family; no prompt')
                coordinator_family = candidates[0]
            else:
                coordinator_family = coordinator if coordinator is not None else 'gemini-4-carbon'
            if coordinator_family not in families:
                raise ProtocolError('Coordinator family is not advertised; no fallback or prompt')
            mutated_config = True
            self.model_config_value = coordinator_family
            cfg_res, _ = self.request('session/set_config_option', dict(sessionId=self.session_id, configId='model', value=coordinator_family))
            coordinator_metadata = self.load()[0] if allow_load else cfg_res
            coordinator_config = {option['id']: option for option in coordinator_metadata.get('configOptions', []) if isinstance(option, dict) and 'id' in option}
            if coordinator_config.get('model', {}).get('currentValue') != coordinator_family:
                raise ProtocolError('Coordinator catalog configuration readback mismatch; no prompt')
            efforts = {option.get('value') for option in coordinator_config.get('thought_level', {}).get('options', [])}
            current_effort = coordinator_config.get('thought_level', {}).get('currentValue')
        model, family, effort = resolve(self.task.get('model'), 'gemini-4-carbon', self.task.get('effort'))
        self.model_config_value = family
        if not allow_load:
            actual = {o['id']: o for o in metadata.get('configOptions', []) if isinstance(o, dict) and 'id' in o}
            resume_matches = (
                not mutated_config
                and resume_current_model == model
                and actual.get('model', {}).get('currentValue') == family
                and (
                    (effort is None and actual.get('thought_level', {}).get('currentValue') is None)
                    or (effort is not None and actual.get('thought_level', {}).get('currentValue') == effort)
                )
            )
            if not resume_matches:
                # Re-apply coordinator selection on resumed connection without pre-prompt session/load.
                if mutated_config and family == coordinator_family:
                    readback = coordinator_metadata
                else:
                    readback, _ = self.request('session/set_config_option', dict(sessionId=self.session_id, configId='model', value=family))
                if effort is not None:
                    readback, _ = self.request('session/set_config_option', dict(sessionId=self.session_id, configId='thought_level', value=effort))
                actual = {o['id']: o for o in readback.get('configOptions', []) if isinstance(o, dict) and 'id' in o}
                rb_models = readback.get('models')
                rb_families = {o.get('value') for o in actual.get('model', {}).get('options', []) if isinstance(o, dict)} or families
                rb_efforts = {o.get('value') for o in actual.get('thought_level', {}).get('options', []) if isinstance(o, dict)} or efforts
                if (
                    (rb_models is not None and (not isinstance(rb_models, dict) or rb_models.get('currentModelId') != model))
                    or actual.get('model', {}).get('currentValue') != family
                    or family not in rb_families
                    or (effort is None and actual.get('thought_level', {}).get('currentValue') is not None)
                    or (effort is not None and (
                        actual.get('thought_level', {}).get('currentValue') != effort
                        or effort not in rb_efforts
                        or [(c, e) for c in rb_families for e in rb_efforts if c+'-'+e == model] != [(family, effort)]
                    ))
                ):
                    raise ProtocolError('Native exact coordinator selection readback mismatch')
        else:
            self.request('session/set_config_option', dict(sessionId=self.session_id, configId='model', value=family))
            if effort is not None:
                self.request('session/set_config_option', dict(sessionId=self.session_id, configId='thought_level', value=effort))
            readback, _ = self.load()
            actual = {o['id']: o for o in readback.get('configOptions', [])}
            if (readback.get('models', {}).get('currentModelId') != model
                    or actual.get('model', {}).get('currentValue') != family
                    or (effort is not None and actual.get('thought_level', {}).get('currentValue') != effort)):
                raise ProtocolError('Native exact coordinator selection readback mismatch')
        self.task.update(model=model, effort=effort)
        return dict(model=model, effort=effort,
                    native_selection=dict(requested=requested,
                        resolved=dict(model=model, effort=effort), readback_verified=True))

    def close_session(self):
        if getattr(self,'close_attempted',False):
            raise ProtocolError('Native unload already attempted; reconcile existing evidence, no close replay')
        self.close_attempted=True
        self.request('session/close', dict(sessionId=self.session_id))
        try:
            self.request('session/set_config_option', dict(sessionId=self.session_id, configId='model', value=self.model_config_value))
        except ProtocolError as exc:
            if str(exc) == 'session_not_found':
                return True
            raise
        raise ProtocolError('Native session unload not independently confirmed')

    def stop(self, *, force=True, wait_timeout=2):
        try:
            self.poller.close()
        except OSError:
            pass
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        kind = 'natural'
        try:
            self.proc.wait(timeout=wait_timeout)
        except subprocess.TimeoutExpired:
            if not force:
                try:
                    self.proc.stdout.close()
                except OSError:
                    pass
                return dict(kind='stdio-closed-exit-unverified',returncode=self.proc.returncode,
                    pid=self.proc.pid,forced=False,recovery='unsupported-exit-unproven-no-owner',worker_fate='unknown')
            kind = 'terminate-fallback'
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                kind = 'kill-fallback'
                self.proc.kill()
                self.proc.wait(timeout=2)
        try:
            self.proc.stdout.close()
        except OSError:
            pass
        if not force:
            return dict(kind=kind,returncode=self.proc.returncode,pid=self.proc.pid,
                forced=False,recovery='unsupported-owner-exited',worker_fate='unknown')
        return dict(kind=kind, returncode=self.proc.returncode)


_TEAMWORK_HANDOFF_NAMES = frozenset({'invoke_subagent', 'send_message', 'ask_question'})
_SWARM_COORDINATION_TOOLS = frozenset({'swarm', 'read_board', 'post_message', 'swarm_wait'})
_SWARM_PENDING_WORKER_STATES = frozenset({'working', 'running', 'pending', 'in_progress'})
_SWARM_TERMINAL_WORKER_STATES = frozenset({'completed', 'killed', 'failed'})
_SWARM_CHANNEL_NAME_RE = re.compile(r'^[a-z][a-z0-9-]{0,23}$')
_SWARM_RESERVED_CHANNELS = frozenset({'main', 'all', 'here'})


def _is_swarm_name_rune(ch):
    if ch in {'_', '-'}:
        return True
    cat = unicodedata.category(ch)
    return cat[0] == 'L' or cat == 'Nd'


def _has_swarm_wake_mention(text):
    """Match installed swarm_board/channels.mjs @name / @#channel wake addressing."""
    if not isinstance(text, str) or '@' not in text:
        return False
    lower = text.lower()
    n = len(lower)
    idx = lower.find('@')
    while idx >= 0:
        if idx == 0 or not _is_swarm_name_rune(lower[idx - 1]):
            if idx + 1 < n and lower[idx + 1] == '#':
                j = idx + 2
                while j < n and _is_swarm_name_rune(lower[j]):
                    j += 1
                channel = lower[idx + 2:j]
                if _SWARM_CHANNEL_NAME_RE.fullmatch(channel) and channel not in _SWARM_RESERVED_CHANNELS:
                    return True
            else:
                j = idx + 1
                while j < n and _is_swarm_name_rune(lower[j]):
                    j += 1
                name = lower[idx + 1:j]
                if name and name != 'coordinator' and any(ch not in {'_', '-'} for ch in name):
                    return True
        idx = lower.find('@', idx + 1)
    return False


def _classify_swarm_status_pending(output):
    if not isinstance(output, dict) or not isinstance(output.get('workers'), list):
        return None
    workers = output['workers']
    if not workers:
        return None
    states = [
        row['status'] if isinstance(row, dict) and isinstance(row.get('status'), str) else None
        for row in workers
    ]
    if any(state in _SWARM_PENDING_WORKER_STATES for state in states):
        return True
    if all(state in _SWARM_TERMINAL_WORKER_STATES for state in states):
        return False
    return None


def _is_dispatch_handoff_tool(entry, mode, *, wake_post_tool_ids=()):
    if not isinstance(entry, dict) or entry.get('sessionUpdate') != 'tool_call':
        return False
    title = entry.get('title')
    if mode == 'teamwork':
        return title in _TEAMWORK_HANDOFF_NAMES
    if mode != 'swarm' or entry.get('status') != 'completed':
        return False
    if title == 'swarm':
        swarm = entry.get('swarm') or {}
        action = swarm.get('action')
        if action == 'add':
            return True
        if action == 'model':
            return swarm.get('name') not in (None, '', 'coordinator')
        return False
    if title == 'post_message':
        return bool(entry.get('swarm_wake_handoff') or (entry.get('toolCallId') in wake_post_tool_ids))
    return False


def _is_handoff_tool(entry, mode, *, wake_post_tool_ids=()):
    if _is_dispatch_handoff_tool(entry, mode, wake_post_tool_ids=wake_post_tool_ids):
        return True
    return (
        isinstance(entry, dict)
        and entry.get('sessionUpdate') == 'tool_call'
        and mode == 'swarm'
        and entry.get('status') == 'completed'
        and entry.get('title') == 'swarm_wait'
    )


def _is_completed_swarm_status(entry):
    return (
        isinstance(entry, dict)
        and entry.get('sessionUpdate') == 'tool_call'
        and entry.get('status') == 'completed'
        and entry.get('title') == 'swarm'
        and (entry.get('swarm') or {}).get('action') == 'status'
    )


def _is_positive_terminal_swarm_status(entry):
    return _is_completed_swarm_status(entry) and entry.get('native_work_pending') is False


def normalize(update):
    kind = update.get('sessionUpdate')
    if kind in {'user_message_chunk', 'agent_message_chunk'}:
        content = update.get('content', {})
        if content.get('type') != 'text':
            raise ProtocolError('Non-text history requires reconciliation')
        return dict(sessionUpdate=kind, content=dict(type='text', text=content.get('text', '')))
    if kind not in {'tool_call', 'tool_call_update'}:
        return None
    value = dict(sessionUpdate='tool_call', toolCallId=safe_tool_id(update.get('toolCallId')))
    value['tool_event'] = kind
    if 'name' in update or 'title' in update:
        value['title'] = safe_tool_name(update.get('name') or update.get('title'))
    for key in ('kind', 'status'):
        if key in update:
            value[key] = update[key]
    args = update.get('args', update.get('rawInput', {}))
    has_raw_output = 'rawOutput' in update
    if value.get('title') == 'run_workflow':
        for source in (update.get('args'), update.get('rawInput')):
            if isinstance(source, dict) and 'ScriptPath' not in source and isinstance(source.get('Script'), str):
                encoded = source['Script'].encode('utf-8')
                if 0 < len(encoded) <= 128000:
                    value['workflow_script_sha256'] = hashlib.sha256(encoded).hexdigest()
                    break
    if value.get('title') == 'swarm' and isinstance(args, dict):
        value['swarm'] = {k: args[k] for k in ('action', 'name', 'model') if isinstance(args.get(k), str)}
        if has_raw_output:
            pending = _classify_swarm_status_pending(update.get('rawOutput'))
            if args.get('action') == 'status':
                value['status_output_pending'] = pending
                if pending is not None:
                    value['native_work_pending'] = pending
            elif kind == 'tool_call_update':
                value['status_output_pending'] = pending
    elif value.get('title') == 'post_message' and isinstance(args, dict) and isinstance(args.get('text'), str):
        value['swarm_wake_handoff'] = _has_swarm_wake_mention(args['text'])
    elif kind == 'tool_call_update':
        if isinstance(args, dict):
            value['swarm_update'] = {k: args[k] for k in ('action', 'name', 'model') if isinstance(args.get(k), str)}
            if isinstance(args.get('text'), str):
                value['post_message_wake_handoff'] = _has_swarm_wake_mention(args['text'])
        if has_raw_output:
            # Resolve sparse output against this ID's metadata in snapshot, never guess a new ID.
            value['status_output_pending'] = _classify_swarm_status_pending(update.get('rawOutput'))
    return value



















def _format_history_diagnostic(diag):
    fields = (
        ('site', 'call_site'),
        ('seq', 'interaction_seq'),
        ('reason', 'reason_code'),
        ('idx', 'index'),
        ('tail', 'is_tail'),
        ('prev', 'previous_len'),
        ('curr', 'current_len'),
        ('old', 'old_type'),
        ('new', 'new_type'),
        ('old_len', 'old_len'),
        ('new_len', 'new_len'),
        ('eq', 'text_equal'),
        ('prefix', 'is_prefix'),
        ('tool_id', 'same_tool_id'),
        ('agent_prefix', 'concat_agent_is_prefix'),
        ('tool_prefix', 'same_tool_id_prefix'),
        ('user_prefix', 'same_user_prefix'),
    )
    parts = [f'{short}={diag[key]}' for short, key in fields if diag.get(key) is not None]
    return '[' + ' '.join(parts) + ']' if parts else ''








def _inverted_tool_counts(updates):
    created = set()
    orphan_updates = 0
    duplicate_creates = 0
    for entry in updates:
        if entry.get('sessionUpdate') != 'tool_call':
            continue
        tid = entry.get('toolCallId')
        if not tid:
            continue
        event = entry.get('tool_event')
        if event == 'tool_call':
            if tid in created:
                duplicate_creates += 1
            created.add(tid)
        elif event == 'tool_call_update' and tid not in created:
            orphan_updates += 1
    return orphan_updates, duplicate_creates





























def _harvest_post_message_wake_ids(wire_entries, validated_entries, wake_post_tool_ids):
    """Fold validated ID-local post_message wake markers from wire frames before drain clear."""
    persisted_by_id = {
        e['toolCallId']: e for e in (validated_entries or ())
        if isinstance(e, dict) and e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')
    }
    wire_wake = {}
    for e in (wire_entries or ()):
        if not isinstance(e, dict) or e.get('sessionUpdate') != 'tool_call':
            continue
        tid = e.get('toolCallId')
        if not tid:
            continue
        persisted = persisted_by_id.get(tid)
        if persisted is None or persisted.get('title') != 'post_message':
            continue
        if 'swarm_wake_handoff' in e:
            wire_wake[tid] = bool(e['swarm_wake_handoff'])
        elif 'post_message_wake_handoff' in e:
            wire_wake[tid] = bool(e['post_message_wake_handoff'])
    for tid, persisted in persisted_by_id.items():
        if persisted.get('title') != 'post_message':
            continue
        if 'swarm_wake_handoff' in persisted:
            if persisted['swarm_wake_handoff']:
                wake_post_tool_ids.add(tid)
            else:
                wake_post_tool_ids.discard(tid)
        elif tid in wire_wake:
            if wire_wake[tid]:
                wake_post_tool_ids.add(tid)
            else:
                wake_post_tool_ids.discard(tid)








def brief(task, policy):
    preference = ('Requested worker model preference: '+task['agy_worker_model']+'.\n'
                  if task.get('agy_worker_model') else '')
    mode = task.get('agy_mode', 'swarm')
    if mode == 'teamwork':
        bridge = ('Native delegation acknowledgements (invoke_subagent/send_message/ask_question) are progress, not final results. '
                  'Use CALLCLI_STAGE for delegation or ongoing work and CALLCLI_QUESTION Q<n> for questions needed from the original source. '
                  'Return the actual final public result only when ready; do not return a delegation acknowledgement as the final answer.\n')
    elif mode == 'swarm':
        bridge = ('Native swarm launch or board status notices (swarm add/status, Run /swarm board) are progress, not final results. '
                  'Use CALLCLI_STAGE for launch or ongoing board work and CALLCLI_QUESTION Q<n> for questions needed from the original source. '
                  'Return the actual final public result only when ready; do not return a launch or waiting acknowledgement as the final answer.\n')
    else:
        bridge = ''
    return '/'+mode+'\n'+protocol_prompt(policy+guidance(task)+bridge+preference+task['prompt'])





try:
    from .agy_lines import (
        AGY_FATAL_LINE as _AGY_FATAL_CONST,
        BOARD_HINT_RE as _BOARD_HINT_RE,
        is_standalone_incomplete_diagnostic as _is_standalone_incomplete_diagnostic,
    )
except ImportError:
    from agy_lines import (
        AGY_FATAL_LINE as _AGY_FATAL_CONST,
        BOARD_HINT_RE as _BOARD_HINT_RE,
        is_standalone_incomplete_diagnostic as _is_standalone_incomplete_diagnostic,
    )


_SWARM_CLAUSE_SPLIT_RE = re.compile(r'[\r\n;!?！？。]+|\.(?:\s+|$)')
_SWARM_WAITING_PROGRESS_RE = re.compile(
    r'\b(?:'
    r'waiting\s+(?:on|for)|'
    r'(?:will|continu(?:e|es|ed|ing)\s+to)\s+wait\s+(?:on|for)|'
    r'awaiting(?:\s+(?:its|their|his|her|the|a|an|worker|workers|swarm|board|confirmation|deliverable|deliverables|result|results|output|outputs|reply|replies|response|responses|completion|finish|patch|report|verification|follow[- ]up))?|'
    r'still\s+(?:working|running|pending|in\s+progress|processing|awaiting|waiting)|'
    r'remains?\s+(?:working|running|pending|in\s+progress)|'
    r'(?:work|worker|workers|right|left|verifier|task|swarm)\s+(?:is|are)\s+(?:still\s+)?(?:working|running|pending|in\s+progress)|'
    r'not\s+(?:yet\s+)?(?:ready|done|finished|completed)|'
    r'will\s+(?:report|update|reply|finish|proceed|write|combine)\s+(?:once|when|after)'
    r')\b'
    r'|(?:'
    r'等待.{0,24}(?:完成|结果|交付|回复|确认|更新|返回|就绪)|'
    r'等待(?:中|完成|结果|交付|回复|确认)|'
    r'仍在(?:运行|处理|工作|等待|执行)|'
    r'尚未(?:完成|就绪|结束)|'
    r'暂未(?:完成|就绪)|'
    r'正在(?:等待|处理|执行)'
    r')',
    re.IGNORECASE,
)
_SWARM_NEGATED_WAIT_RE = re.compile(
    r'\b(?:'
    r'no\s+longer\s+(?:waiting|awaiting|working|running|pending)|'
    r'not\s+(?:waiting|awaiting)|'
    r'without\s+waiting|'
    r'finished\s+waiting|'
    r'done\s+waiting|'
    r'no\s+workers?\s+(?:are|is)\s+(?:still\s+)?(?:working|running|pending)'
    r')\b'
    r'|(?:不再等待|无需等待|不需要等待|没有.{0,8}仍在运行)',
    re.IGNORECASE,
)
_SWARM_LAUNCH_ACK_RE = re.compile(
    r'\b(?:'
    r'(?:launched|spawned|dispatched|started|added|assigned|delegated|messaged|notified|pinged|nudged|re-dispatched|re-assigned|switched|reassigned|redispatched)\b|'
    r'(?:sent|posted)\s+(?:a\s+|the\s+)?(?:follow[- ]up|brief|task|message|instructions|update|ping|nudge|prompt|request)\b'
    r')'
    r'|(?:已启动|已派发|已分配|已创建|已添加|已通知|已发送|已指派|已拉起|已切换)',
    re.IGNORECASE,
)
_SWARM_EXPLICIT_DISPATCH_ACK_RE = re.compile(
    r'\b(?:'
    r'(?:launched|spawned|dispatched|delegated|messaged|notified|pinged|nudged|re-dispatched|re-assigned|reassigned|redispatched)\b|'
    r'(?:sent|posted)\s+(?:a\s+|the\s+)?(?:follow[- ]up|brief|task|message|instructions|update|ping|nudge|prompt|request)\b'
    r')'
    r'|(?:已派发|已分配|已指派|已拉起|已通知|已发送)',
    re.IGNORECASE,
)
_SWARM_TARGET_CONTEXT_RE = re.compile(
    r'\b(?:worker|workers|swarm|board|subagent|subagents|agent|agents|member|members|roster|slice|slices|task|tasks|brief|briefs)\b'
    r'|@[a-z0-9][a-z0-9_-]*'
    r'|(?:worker|成员|看板|任务|并行|分工|子任务|代理)',
    re.IGNORECASE,
)
_SWARM_FINAL_DELIVERABLE_RE = re.compile(
    r'\b(?:'
    r'verified|'
    r'final\s+(?:result|results|answer|output|report|deliverable|summary)|'
    r'(?:all\s+|\d+(?:/\d+)?\s+)(?:tests?|checks?)\s+passed|'
    r'ran\s+\d+\s+tests?\s+in|'
    r'swarm\s+complete|'
    r'dialogue\s+(?:terminal\s+)?resolved|'
    r'requested\s+analysis\s+is\s+complete'
    r')\b'
    r'|^(?:#{1,6}\s*|\*\*)?(?:actual\s+results?|verification|test\s+results?|remaining\s+issues?|final\s+(?:result|results|answer|output|report|deliverable|summary))(?:\*\*)?\s*(?:[:：]|$)'
    r'|^(?:#{1,6}\s*|\*\*)?(?:实际结果|验证|验证结果|测试结果|剩余问题|最终结果|最终报告|最终交付|结论)(?:\*\*)?\s*(?:[:：]|$)'
    r'|(?:全部|\d+(?:/\d+)?\s*(?:项|个)?)(?:测试|检查|用例)(?:均已|已)?通过'
    r'|(?<![尚未暂未未])已完成(?:全部|所有)?(?:修复|实现|改造|改动|任务|交付|汇总|校验|验收)'
    r'|(?:已完成并验证|最终结果|已验证)',
    re.IGNORECASE | re.MULTILINE,
)


def _is_swarm_waiting_progress_text(body):
    for clause in _SWARM_CLAUSE_SPLIT_RE.split(body or ''):
        clause = clause.strip()
        if not clause:
            continue
        if _SWARM_WAITING_PROGRESS_RE.search(clause) and not _SWARM_NEGATED_WAIT_RE.search(clause):
            return True
    return False


def _is_swarm_launch_ack_text(body, *, strict=False):
    stripped = (body or '').strip()
    if not stripped:
        return False
    if _SWARM_FINAL_DELIVERABLE_RE.search(stripped):
        return False
    if not strict and len(stripped) <= 1200:
        return bool(_SWARM_LAUNCH_ACK_RE.search(stripped))
    window = (stripped[:1200] + '\n' + stripped[-400:]) if len(stripped) > 1200 else stripped
    has_window_context = bool(_SWARM_TARGET_CONTEXT_RE.search(window))
    for clause in _SWARM_CLAUSE_SPLIT_RE.split(window):
        clause = clause.strip()
        if not clause:
            continue
        if _SWARM_EXPLICIT_DISPATCH_ACK_RE.search(clause) and (len(stripped) <= 1200 or has_window_context):
            return True
        if _SWARM_LAUNCH_ACK_RE.search(clause) and _SWARM_TARGET_CONTEXT_RE.search(clause):
            return True
    return False


def _classify_swarm_slice(entries, text, *, wake_post_tool_ids=(), after_prior_handoff=False,
                          exclude_handoff_ids=None, exclude_status_ids=None, allow_empty_handoff_hold=False):
    """Classify one Swarm public slice without blocking non-waiting finals."""
    items = list(entries or ())
    last_handoff_idx = max(
        (
            i for i, e in enumerate(items)
            if _is_handoff_tool(e, 'swarm', wake_post_tool_ids=wake_post_tool_ids)
            and (exclude_handoff_ids is None or e.get('toolCallId') not in exclude_handoff_ids)
        ),
        default=-1,
    )
    last_dispatch_idx = max(
        (
            i for i, e in enumerate(items)
            if _is_dispatch_handoff_tool(e, 'swarm', wake_post_tool_ids=wake_post_tool_ids)
            and (exclude_handoff_ids is None or e.get('toolCallId') not in exclude_handoff_ids)
        ),
        default=-1,
    )
    has_terminal_after_handoff = (
        last_handoff_idx >= 0
        and any(
            _is_positive_terminal_swarm_status(e)
            and (exclude_status_ids is None or e.get('toolCallId') not in exclude_status_ids)
            for e in items[last_handoff_idx + 1:]
        )
    )
    has_unresolved_handoff = (last_handoff_idx >= 0) and (not has_terminal_after_handoff)
    has_terminal_after_dispatch = (
        last_dispatch_idx >= 0
        and any(
            _is_positive_terminal_swarm_status(e)
            and (exclude_status_ids is None or e.get('toolCallId') not in exclude_status_ids)
            for e in items[last_dispatch_idx + 1:]
        )
    )
    has_unresolved_dispatch = (last_dispatch_idx >= 0) and (not has_terminal_after_dispatch)
    after_wait = has_unresolved_handoff and (last_handoff_idx > last_dispatch_idx)
    has_non_swarm_work_after_handoff = (
        last_handoff_idx >= 0
        and any(
            isinstance(e, dict)
            and e.get('sessionUpdate') == 'tool_call'
            and e.get('status') == 'completed'
            and e.get('title') not in _SWARM_COORDINATION_TOOLS
            for e in items[last_handoff_idx + 1:]
        )
    )
    latest_status_idx = -1
    latest_status_pending = None
    for idx, entry in enumerate(items):
        if (
            _is_completed_swarm_status(entry)
            and (exclude_status_ids is None or entry.get('toolCallId') not in exclude_status_ids)
        ):
            latest_status_idx = idx
            latest_status_pending = entry.get('native_work_pending')
    has_fresh_working_status = (latest_status_idx >= 0 and latest_status_pending is True)
    has_fresh_terminal_status = (
        latest_status_idx >= 0
        and latest_status_pending is False
        and latest_status_idx > last_handoff_idx
    )

    if _is_standalone_incomplete_diagnostic(text) is not None:
        interim = False
    else:
        raw_lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
        body = '\n'.join(line for line in raw_lines if not _BOARD_HINT_RE.fullmatch(line)).strip()
        if not raw_lines:
            interim = bool(allow_empty_handoff_hold and has_unresolved_handoff)
        elif not body:
            interim = bool(has_unresolved_handoff)
        else:
            swarm_work_context = (
                (after_prior_handoff and not has_fresh_terminal_status)
                or has_unresolved_handoff
                or has_fresh_working_status
            )
            if not swarm_work_context:
                interim = False
            elif _is_swarm_waiting_progress_text(body):
                interim = True
            elif has_unresolved_dispatch and not has_non_swarm_work_after_handoff and _is_swarm_launch_ack_text(body, strict=after_wait):
                interim = True
            else:
                interim = False
    return dict(
        interim=interim,
        has_unresolved_handoff=has_unresolved_handoff,
        has_fresh_working_status=has_fresh_working_status,
        has_fresh_terminal_status=has_fresh_terminal_status,
    )














def _reconcile_resumed_live_tools(deg_sections, history, *, call_site='resumed_live_tool_reconcile'):
    """Cross-check live resumed-turn tools against session/load history without borrowing prior-turn tools."""
    by_id = {}
    for item in (history or ()):
        if item.get('sessionUpdate') == 'tool_call' and item.get('toolCallId'):
            by_id.setdefault(item['toolCallId'], []).append(item)
    for seq, sec in sorted(deg_sections.items()):
        for entry in sec:
            if entry.get('sessionUpdate') != 'tool_call':
                continue
            tid = entry.get('toolCallId')
            if not tid or tid not in by_id:
                continue
            matches = by_id[tid]
            l_status = _safe_tool_status(entry)
            for persisted in matches:
                title_conflict = (
                    bool(entry.get('title')) and bool(persisted.get('title'))
                    and entry.get('title') != persisted.get('title')
                )
                if title_conflict or _tool_history_conflict(entry, persisted):
                    raise ProtocolError(
                        'Native tool history changed; reconciliation required',
                        history_diagnostic=_history_diagnostic(
                            'resumed_live_tool_conflict', [entry], [persisted], index=0,
                            background_growth=True, call_site=call_site, interaction_seq=seq,
                        ),
                    )
            if len(matches) == 1:
                persisted = matches[0]
                h_status = _safe_tool_status(persisted)
                if l_status is not None and (
                    h_status is None
                    or _TOOL_STATUS_RANK[h_status] < _TOOL_STATUS_RANK[l_status]
                    or (l_status in {'completed', 'failed'} and h_status != l_status)
                ):
                    raise ProtocolError(
                        'Native tool history changed; reconciliation required',
                        history_diagnostic=_history_diagnostic(
                            'resumed_live_tool_regressed', [entry], [persisted], index=0,
                            background_growth=True, call_site=call_site, interaction_seq=seq,
                        ),
                    )
                if h_status in {'completed', 'failed'} and l_status in {'pending', 'in_progress'}:
                    entry.update({k: v for k, v in persisted.items() if k != 'sessionUpdate'})








def run_native(store, task, emit, policy):
    try:
        from .backend_contract import TurnResult
    except ImportError:
        from backend_contract import TurnResult
    try:
        from .updates import ensure_current
    except ImportError:
        from updates import ensure_current
    try:
        from .agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                                fatal_error, is_board_navigation_only,
                                is_standalone_incomplete_diagnostic, is_usable_answer_line)
        from .agy_policy import outcome_note
    except ImportError:
        from agy_lines import (AGY_FATAL_LINE, AGY_INTERRUPTED_LINE, AGY_INVALID_OUTPUT_LINE,
                               fatal_error, is_board_navigation_only,
                               is_standalone_incomplete_diagnostic, is_usable_answer_line)
        from agy_policy import outcome_note
    if 'version_check' not in task:
        checked = ensure_current(store, task)
        emit('version', json.dumps(checked))
    owner = None
    submitted = False
    cleanup_token = None
    baseline = None
    cancellation_unverified = False
    abnormal_exit = False
    settled_result = None
    decoder = None
    try:
        with device_lock(task):
            # -- Guard and identity: refuse a cancelled turn, then take ownership. `owner` and
            #    `binding` come into existence here and everything below depends on them.
            if store.get(task['id'])['state'] == 'cancelling':
                if task.get('native_session_id') and not task.get('native_cleanup', {}).get('session_unloaded'):
                    raise ProtocolError('Cancelled before resumed native session was unloaded; retain HOLD')
                settled_result = TurnResult('cancelled', 0, 'cancelled', 'Cancelled before native owner launch')
                return settled_result
            owner = NativeOwner(task)
            binding = (task['id'], task['turn'], task['launch_id'], task.get('control_epoch', 1))
            cleanup_token = store.native_cleanup_owner(*binding)
            # -- Teardown machinery: defined up front, before anything that can fail, so every
            #    exit path below -- normal, cancelled or raised -- has exactly one way out.
            def unload(context, *, fence_pending_intervention=False):
                if getattr(owner,'close_attempted',False):
                    raise ProtocolError('Native unload already attempted; retain existing observation, no replay')
                observation=dict(task=task['id'],session_id=owner.session_id,turn=task['turn'],
                    launch_id=task['launch_id'],epoch=task.get('control_epoch',1),context=context,
                    attempted=True,verified=False,reason_code='unload_in_progress')
                begin_state = store.native_begin_unload(
                    *binding, observation, fence_pending_intervention=fence_pending_intervention
                )
                if begin_state == 'stale':
                    raise ProtocolError('Native unload owner identity stale; retain HOLD')
                if begin_state == 'pending_intervention':
                    return 'pending_intervention'
                try:
                    verified=owner.close_session()
                except ProtocolError:
                    observation['reason_code']='unload_unverified'
                    store.native_owner_diagnostics(*binding,native_unload_observation=observation)
                    raise
                observation.update(verified=verified is True,reason_code='unload_verified' if verified is True else 'unload_unverified')
                store.native_owner_diagnostics(*binding,native_unload_observation=observation)
                return verified
            def check_cancel():
                if store.get(task['id'])['state']=='cancelling':
                    store.native_cancel_seal(*binding)
                    return True
                return False
            def flush_before_cancel(target_dec=None):
                dec_to_flush = target_dec if target_dec is not None else decoder
                if dec_to_flush is None:
                    return
                if pending_question(dec_to_flush):
                    dec_to_flush.pending = ''
                    dec_to_flush.pending_overflow = False
                else:
                    for kind, text in dec_to_flush.finish():
                        emit(kind, text)
            def cancel_cleanup(known, notify=True, first=False, *, stop_reason=None, flush_decoder=None):
                nonlocal cancellation_unverified, owner, settled_result
                flush_before_cancel(flush_decoder)
                cancellation_unverified = True
                store.native_cancel_seal(*binding)
                if notify:
                    owner.notify_cancel()
                foreground = stop_reason if stop_reason else 'cancel_requested'
                dispatch_tools = {'swarm', 'invoke_subagent', 'send_message', 'run_workflow'}
                delegated = bool(
                    not first
                    or store.get(task['id']).get('native_phase') in {'background_pending', 'dynamic_pending'}
                    or any(e.get('sessionUpdate') == 'tool_call' and e.get('title') in dispatch_tools
                           for e in (known or ()))
                )
                workers_obs = 'delegated_observed' if delegated else 'none_observed'
                if (submitted and not getattr(owner, 'close_attempted', False)
                        and stop_reason in {'cancelled', 'end_turn'}):
                    def preserve_for_resume():
                        nonlocal cancellation_unverified, owner, settled_result
                        if not getattr(owner, 'resume_supported', False):
                            store.native_owner_diagnostics(*binding, native_cancel=dict(
                                foreground=stop_reason, stop_reason=stop_reason,
                                session_unloaded=False, resumable=False,
                                workers='unknown', delegated_workers_observed=delegated,
                                all_descendants_proven_stopped=False,
                                write_lock_retained=bool(task.get('write'))))
                            raise ProtocolError('Native session resume unsupported; retain HOLD')
                        saved_sid = owner.session_id
                        saved_perms = owner.permission_decisions
                        exit_receipt = owner.stop(force=False, wait_timeout=5)
                        owner = None
                        store.native_owner_diagnostics(*binding, native_owner_exit=exit_receipt,
                            native_permission_decisions=saved_perms)
                        if exit_receipt.get('kind') == 'natural' and exit_receipt.get('returncode') == 0:
                            cancellation_unverified = False
                            store.native_owner_diagnostics(*binding,
                                native_resume_session_id=saved_sid,
                                native_phase='cancelled',
                                native_workers=workers_obs,
                                native_cancel=dict(
                                    foreground=stop_reason, stop_reason=stop_reason,
                                    session_unloaded=False, resumable=True,
                                    resume_session_id=saved_sid, workers=workers_obs,
                                    delegated_workers_observed=delegated,
                                    all_descendants_proven_stopped=False,
                                    write_lock_retained=bool(task.get('write'))))
                            settled_result = TurnResult('cancelled', 0, 'cancelled',
                                'Foreground cancelled; exact session preserved for resume')
                            return settled_result
                        store.native_owner_diagnostics(*binding, native_cancel=dict(
                            foreground=stop_reason, stop_reason=stop_reason,
                            session_unloaded=False, resumable=False,
                            workers='unknown', delegated_workers_observed=delegated,
                            all_descendants_proven_stopped=False,
                            write_lock_retained=bool(task.get('write'))))
                        raise ProtocolError('Native owner exit unverified after cancel; retain HOLD')
                    pending_iv = (store.get(task['id']).get('intervention', {}).get('status') == 'pending')
                    if pending_iv:
                        return preserve_for_resume()
                    unloaded = unload('cancelled', fence_pending_intervention=True)
                    if unloaded == 'pending_intervention':
                        return preserve_for_resume()
                    if unloaded is True:
                        cancellation_unverified = False
                        cancel_id = store.get(task['id']).get('native_cancel_id')
                        store.native_owner_diagnostics(*binding, native_cancel=dict(
                            foreground=stop_reason, stop_reason=stop_reason,
                            session_unloaded=True, resumable=False,
                            workers=workers_obs, delegated_workers_observed=delegated,
                            all_descendants_proven_stopped=False,
                            write_lock_retained=False))
                        store.native_cleanup_commit(*binding, cleanup_token, dict(
                            kind='verified-cancellation', task=task['id'], session_id=owner.session_id,
                            turn=task['turn'], launch_id=task['launch_id'],
                            epoch=task.get('control_epoch', 1), cancel_id=cancel_id,
                            session_unloaded=True, workers=workers_obs,
                            all_descendants_proven_stopped=False))
                        settled_result = TurnResult('cancelled', 0, 'cancelled',
                            'Cancellation cleanup verified; business result not claimed')
                        return settled_result
                store.native_owner_diagnostics(*binding, native_cancel=dict(
                    foreground=foreground, stop_reason=stop_reason,
                    session_unloaded=False, resumable=False,
                    workers='unknown', delegated_workers_observed=delegated,
                    all_descendants_proven_stopped=False,
                    write_lock_retained=bool(task.get('write'))))
                raise ProtocolError('Native cancel forwarded; internal stop unverified, retain HOLD; no automatic replay')
            # -- Session bootstrap: bring the native session up, choose the mode, and bind this
            #    turn to it. The task record carries the session id once this returns.
            info = owner.initialize()
            store.update(task['id'], native_agent=info.get('agentInfo', {}), native_phase='initializing',
                native_capabilities=dict(load_session=True, close_supported=True,
                    resume_supported=owner.resume_supported))
            resumed = False
            if task.get('native_session_id'):
                owner.session_id = task['native_session_id']
                caps = task.get('native_capabilities', {})
                if caps.get('session_id') == owner.session_id:
                    owner.available_commands.update(caps.get('advertised_commands', []))
                if task.get('native_resume_session_id') == owner.session_id:
                    resumed = True
                    metadata = owner.resume()
                    baseline = []
                    store.update(task['id'], native_resume_session_id='')
                else:
                    metadata, baseline = owner.load()
            else:
                store.update(task['id'], session_creation_attempted=True)
                metadata = owner.new()
                store.update(task['id'], native_session_id=owner.session_id, needs_session=False)
                _, baseline = owner.load()
            mode = task.get('agy_mode', 'swarm')
            native_command = 'run-workflow' if mode == 'dynamic' else mode
            selected = owner.select(metadata, allow_load=not resumed)
            task = store.update(task['id'], **selected)
            if owner.created_session:
                _, baseline = owner.load()
            advertised = owner.ensure_command_advertised(native_command)
            adv_count = getattr(owner, 'commands_advertised_count', 0)
            store.update(task['id'], native_capabilities=dict(load_session=True, close_supported=True,
                resume_supported=owner.resume_supported, session_id=owner.session_id,
                advertised_commands=sorted(owner.available_commands),
                commands_advertised_count=adv_count))
            if not advertised and (mode in {'dynamic', 'teamwork'} or owner.created_session or owner.available_commands or adv_count > 0):
                obs = dict(store.get(task['id']).get('native_observation') or {})
                obs.update(
                    turn=task['turn'],
                    commands_advertised_count=adv_count,
                    observed_commands_count=len(owner.available_commands),
                    command_advertisement_state=('advertised_missing' if adv_count > 0 else 'not_received_timeout'),
                )
                store.native_owner_diagnostics(*binding, native_observation=obs)
                raise ProtocolError('Native '+native_command+' command not advertised; no prompt or fallback')
            emit('model', json.dumps(selected))
            try:
                task = stage(store, task, emit)
            except RuntimeError as exc:
                raise ProtocolError(str(exc)) from exc
            binding = (task['id'], task['turn'], task['launch_id'], task.get('control_epoch', 1))
            store.native_input_open(*binding)
            # -- Event emission: the counters the emit wrapper closes over, then the wrapper
            #    itself. Everything the operator ever sees passes through it.
            current_interaction = 0
            public_emit = emit
            emitted_events_by_seq = {}
            emitted_tool_summaries_by_seq = {}
            emitted_tool_summary_by_id = {}
            emitted_questions_turn = set()
            interruption_notified_seqs = set()
            def emit(kind, text, **extra):
                interaction = extra.pop('interaction_seq', current_interaction)
                dedupe_only = extra.pop('_degraded_dedupe', False)
                suppress_resurrected_q = extra.pop('_suppress_prior_question', False)
                historical_prior_seq = extra.pop('_historical_prior_seq', False)
                if kind == 'tool':
                    tid = text.split(' ', 1)[0] if text else ''
                    if tid and emitted_tool_summary_by_id.get(tid) == text:
                        return
                    seen_tools = emitted_tool_summaries_by_seq.setdefault(interaction, {})
                    if dedupe_only and tid and seen_tools.get(tid) == text:
                        return
                    if tid:
                        seen_tools[tid] = text
                        emitted_tool_summary_by_id[tid] = text
                elif kind in SUBSTANTIVE_EVENT_KINDS:
                    if kind == 'question' and (suppress_resurrected_q or historical_prior_seq) and text in emitted_questions_turn:
                        return
                    if historical_prior_seq and kind in {'stage', 'skill', 'answer'}:
                        if any((kind, text) in emitted_events_by_seq.get(p_seq, ()) for p_seq in range(current_interaction)):
                            return
                    seen_ev = emitted_events_by_seq.setdefault(interaction, set())
                    if dedupe_only and (kind, text) in seen_ev:
                        return
                    seen_ev.add((kind, text))
                    if kind == 'question':
                        emitted_questions_turn.add(text)
                public_emit(kind, text, interaction_seq=interaction, **extra)
                if (kind == 'answer' and text.strip() == AGY_INTERRUPTED_LINE
                        and interaction not in interruption_notified_seqs):
                    interruption_notified_seqs.add(interaction)
                    public_emit(
                        'diagnostic',
                        'AGY reported stream interruption; native owner remains attached. '
                        'Inspect task state and send explicit dialogue to continue from existing progress without replaying completed work.',
                        interaction_seq=interaction,
                        diagnostic_code='agy_stream_interrupted',
                        attention_required=True,
                        notification_scope='originating-session',
                        next_action='Send explicit same-owner dialogue once foreground settles to continue from existing artifacts; do not replay the original prompt.',
                    )
            # -- Prompt gate: assert this turn may still begin. A dynamic-mode turn branches
            #    off to run_dynamic here rather than running the native loop below.
            if not store.native_prompt_begin(*binding):
                store.native_cancel_seal(*binding)
                unload('preprompt-cancellation')
                if not owner.created_session or baseline != []:
                    raise ProtocolError('Preprompt cancellation prior roster unverified; retain HOLD')
                store.native_cleanup_commit(*binding,cleanup_token,dict(kind='fresh-no-prompt',task=task['id'],
                    session_id=owner.session_id,turn=task['turn'],launch_id=task['launch_id'],epoch=task.get('control_epoch',1),
                    fresh=True,baseline_empty=True,no_prompt=True,workers=[],session_unloaded=True,
                    all_descendants_proven_stopped=False))
                settled_result = TurnResult('cancelled',0,'cancelled')
                return settled_result
            if task.get('agy_mode') == 'dynamic':
                try:
                    from .agy_dynamic import run_dynamic
                except ImportError:
                    from agy_dynamic import run_dynamic
                submitted = True
                settled_result = run_dynamic(
                    store, task, owner, emit, policy, binding, cleanup_token,
                    baseline, unload, check_cancel,
                    cancel_cleanup=cancel_cleanup, resumed=resumed,
                )
                return settled_result
            #   Decoder state and live helpers: what has arrived this turn, what has already
            #   been reported, and what is still believed to be running.
            decoder = EventDecoder()
            live_updates = []
            tool_last_status = {}
            usable_answer_count_by_seq = {}
            failed_tools_by_seq = {}
            unrecovered_live_tool_failure = False
            failure_hwm = None
            live_interaction_answers = {}
            live_wire_answers_by_seq = {}
            def _record_live_wire_answer(seq, line_text, *, deduped_already_seen=False):
                stripped = (line_text or '').strip()
                if not stripped or deduped_already_seen:
                    return
                live_wire_answers_by_seq.setdefault(seq, []).append(stripped)
            def _note_tool_status(tid, status, seq, *, usable_count_override=None):
                nonlocal unrecovered_live_tool_failure, failure_hwm
                if status not in TOOL_STATUSES:
                    return
                key = tid or f'_anon_{len(tool_last_status)}'
                prev = tool_last_status.get(key)
                if prev is not None and _TOOL_STATUS_RANK[status] < _TOOL_STATUS_RANK[prev]:
                    return
                tool_last_status[key] = status
                if status == 'failed' and prev != 'failed':
                    unrecovered_live_tool_failure = True
                    base_cnt = usable_answer_count_by_seq.get(seq, 0) if usable_count_override is None else usable_count_override
                    failure_hwm = (seq, base_cnt)
                    failed_tools_by_seq.setdefault(seq, set()).add(key)
                    live_interaction_answers[seq] = ''
                    live_wire_answers_by_seq[seq] = []
            def _note_usable_answer(seq, line_text):
                nonlocal unrecovered_live_tool_failure
                if not is_usable_answer_line(line_text):
                    return
                cnt = usable_answer_count_by_seq.get(seq, 0) + 1
                usable_answer_count_by_seq[seq] = cnt
                if unrecovered_live_tool_failure and failure_hwm is not None:
                    f_seq, f_cnt = failure_hwm
                    if seq > f_seq or (seq == f_seq and cnt > f_cnt):
                        unrecovered_live_tool_failure = False
                        failed_tools_by_seq.clear()
            def publish_update(entry):
                nonlocal last_visible, quiet_reviews
                live_updates.append(entry)
                if entry.get('sessionUpdate') != 'user_message_chunk':
                    last_visible = time.monotonic()
                    quiet_reviews = 0
                for kind, text in decoder.feed(dict(params=dict(update=entry))):
                    if kind == 'answer':
                        _record_live_wire_answer(0, text)
                        _note_usable_answer(0, text)
                    emit(kind, text)
                if entry.get('sessionUpdate') == 'tool_call':
                    if entry.get('tool_event') == 'tool_call':
                        live_wire_answers_by_seq[0] = []
                    _note_tool_status(entry.get('toolCallId'), _safe_tool_status(entry), 0)
            started_at = last_notice = last_visible = time.monotonic()
            quiet_reviews = 0
            handoff_announced = False
            handoff_first_seen = None
            last_progress_at = None
            def _note_handoff_progress():
                """Anchor initial handoff timestamp once and advance semantic progress."""
                nonlocal handoff_first_seen, last_progress_at
                now_m = time.monotonic()
                if handoff_first_seen is None:
                    handoff_first_seen = now_m
                last_progress_at = now_m
            def review():
                nonlocal last_notice, quiet_reviews
                now = time.monotonic()
                if (not owner.review_blocked and now-last_notice >= 600
                        and store.get(task['id'])['state'] == 'running'):
                    notice_kind = 'quiet' if now - last_visible >= 600 else 'checkpoint'
                    if notice_kind == 'quiet':
                        # Repeating the same notice forever is not supervision: after this many
                        # windows with no visible progress, stop poking and settle as stalled.
                        if quiet_reviews >= MAX_QUIET_REVIEWS:
                            owner.review_blocked = True
                            raise ProtocolError(
                                f'Native work stalled without visible progress after '
                                f'{MAX_QUIET_REVIEWS} quiet review windows; retain HOLD')
                        quiet_reviews += 1
                    else:
                        quiet_reviews = 0
                    emit('stage', 'Coordinator review requested: native work pending; no cancellation or prompt sent.',
                         quiet_notice=True, notice_kind=notice_kind, elapsed=int(now - started_at))
                    last_notice = now
            # One cooldown across foreground, dialogue and passive observation requests.
            owner.review = review
            submitted = True
            # -- Prompt dispatch: send the brief and read the first response. The foreground
            #    answer, the stop reason and the first dialogue slice all derive from this.
            prompt_text = brief(task, policy)
            if resumed:
                owner.resumed_prompt_boundary = prompt_text
            response, _ = owner.request('session/prompt', dict(sessionId=owner.session_id,
                prompt=[dict(type='text', text=prompt_text)]), timeout=None,
                check_cancel=check_cancel, on_update=publish_update)
            if check_cancel():
                return cancel_cleanup(snapshot(live_updates), notify=not owner.request_cancel_sent,
                    first=True, stop_reason=response.get('stopReason'))
            if response.get('stopReason') != 'end_turn':
                for kind, text in decoder.finish():
                    emit(kind, text)
                unloaded = unload('foreground-abnormal')
                store.update(task['id'], native_cancel=dict(foreground=response.get('stopReason'),
                             session_unloaded=unloaded, workers='unknown'))
                raise ProtocolError('Native foreground settled '+str(response.get('stopReason'))+'; internal work fate unknown')
            store.update(task['id'], native_phase='background_pending', native_foreground_stop='end_turn')
            for kind, text in decoder.finish():
                if kind == 'answer':
                    _record_live_wire_answer(0, text)
                    _note_usable_answer(0, text)
                emit(kind, text)
            if getattr(owner, 'fatal_observed', False) or fatal_error(decoder.text):
                raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
            fg_ans = decoder.final_answer.strip()
            pre_dialogue_history = []
            previous_public = snapshot([e for e in live_updates if e['sessionUpdate'] != 'user_message_chunk'])
            wake_post_tool_ids = set()
            _harvest_post_message_wake_ids(live_updates, previous_public, wake_post_tool_ids)
            applied_handoff_ids = set()
            applied_status_ids = set()
            grace_refreshed_status_ids = set()
            swarm_handoff_observed = False
            workers_fresh = False
            # A completed handoff RPC and its foreground acknowledgement are not
            # the delegated result. Only later public output can supply that result.
            handoff_names = _TEAMWORK_HANDOFF_NAMES
            fg_diag = is_standalone_incomplete_diagnostic(fg_ans)
            if mode == 'teamwork':
                response_floor = previous_public if any(
                    _is_handoff_tool(e, 'teamwork') for e in previous_public) else []
            elif mode == 'swarm':
                if not unrecovered_live_tool_failure:
                    fg_slice = _classify_swarm_slice(
                        previous_public, fg_ans,
                        wake_post_tool_ids=wake_post_tool_ids,
                        after_prior_handoff=False,
                        allow_empty_handoff_hold=True,
                    )
                    if fg_slice['has_unresolved_handoff']:
                        swarm_handoff_observed = True
                    elif fg_slice['has_fresh_terminal_status']:
                        swarm_handoff_observed = False
                    workers_fresh = fg_slice['has_fresh_working_status']
                    if workers_fresh:
                        _note_handoff_progress()
                    response_floor = previous_public if fg_slice['interim'] else []
                else:
                    workers_fresh = False
                    response_floor = []
                for e in previous_public:
                    tid = e.get('toolCallId')
                    if not tid:
                        continue
                    if _is_handoff_tool(e, 'swarm', wake_post_tool_ids=wake_post_tool_ids):
                        applied_handoff_ids.add(tid)
                    elif _is_completed_swarm_status(e):
                        applied_status_ids.add(tid)
                        grace_refreshed_status_ids.add(tid)
            else:
                response_floor = []
            if response_floor:
                live_wire_answers_by_seq[0] = []
            live_interaction_answers[0] = (
                '' if (response_floor or is_board_navigation_only(fg_ans) or fg_diag is not None) else fg_ans
            )
            previous = None
            last_semantic_change = None
            dialogue_public = None
            deferred_questions = []
            interaction_body = None
            resumed_boundary_confirmed = not resumed
            predecessor_tool_ids = _prior_turn_tool_ids(store, task, baseline=baseline) if (resumed or baseline) else set()
            live_turn_updates_by_seq = {
                0: [e for e in live_updates if e.get('sessionUpdate') != 'user_message_chunk']
            }
            def _current_dialogue_texts(cmds=None):
                src = cmds if cmds is not None else store.get(task['id']).get('commands', {})
                return {
                    dialogue_body(task, c) for c in (src or {}).values()
                    if c.get('kind') == 'dialogue' and c.get('turn') == task['turn'] and c.get('status') == 'returned'
                }
            def _known_current_tool_ids(confirmed_turn_history=None):
                ids = {
                    e['toolCallId']
                    for entries in live_turn_updates_by_seq.values()
                    for e in entries
                    if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')
                }
                for src in (live_updates, previous_public, dialogue_public, confirmed_turn_history):
                    for e in (src or ()):
                        if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId'):
                            ids.add(e['toolCallId'])
                for key in tool_last_status:
                    if key and not key.startswith('_anon_'):
                        ids.add(key)
                ids.update(_retry_pipe_tool_ids(getattr(owner, 'pending_retry_state', None), owner.pending_drained))
                return ids

            blocker_notice = None
            # -- Turn loop: each pass reloads the history, reconciles it against the view built
            #    so far, and decides whether the turn has reached an outcome. It exits only via
            #    settlement or cancellation; a failed pass leaves the observation record behind
            #    so a later runner can resume from it.
            while True:
                #   Per-pass guard and history reload.
                if check_cancel():
                    return cancel_cleanup(previous if previous is not None else snapshot(live_updates),
                                          notify=not getattr(owner, 'request_cancel_sent', False),
                                          first=previous is None, stop_reason='end_turn')
                _, history = owner.load(reconcile_stream=True, check_cancel=check_cancel)
                if check_cancel():
                    return cancel_cleanup(previous if previous is not None else snapshot(live_updates),
                                          notify=not getattr(owner, 'request_cancel_sent', False),
                                          first=previous is None, stop_reason='end_turn')
                if getattr(owner, 'fatal_observed', False):
                    raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                if getattr(owner, 'last_history_diagnostic', None) is not None:
                    owner.last_history_diagnostic.setdefault('turn', task['turn'])
                    if owner.last_history_diagnostic.get('interaction_seq') is None:
                        owner.last_history_diagnostic['interaction_seq'] = current_interaction
                comparison = previous
                recovered = []
                if previous is not None and deferred_questions:
                    comparison = list(previous)
                    for deferred in list(deferred_questions):
                        index = deferred['index']
                        if (index >= len(history) or history[index]['sessionUpdate'] != 'agent_message_chunk'
                                or not history[index]['content']['text'].startswith(deferred['text'])):
                            raise ProtocolError('Deferred question history ambiguous; retain HOLD and inspect originating interaction '+str(deferred['interaction_seq']))
                        value = history[index]['content']['text']
                        suffix = value[len(deferred['text']):]
                        recovered.append((deferred, suffix, bool(suffix) and index+1 < len(history)
                            and history[index+1]['sessionUpdate'] in {'tool_call', 'user_message_chunk'}))
                        comparison[index] = history[index]
                #   Reconcile: fold the reloaded history into the incremental view this turn has
                #   built, and track live tool state as it lands. Reads most of the turn's working
                #   set and mutates the owner's drain buffers.
                try:
                    commands = store.get(task['id']).get('commands', {})
                    cur_dialogues = _current_dialogue_texts(commands)
                    if not resumed_boundary_confirmed:
                        sliced = (
                            _slice_after_prompt_boundary(
                                history, prompt_text,
                                dialogue_texts=cur_dialogues,
                                predecessor_ids=predecessor_tool_ids,
                                current_ids=_known_current_tool_ids(),
                            )
                            if previous is None else None
                        )
                        if sliced is None:
                            raise ProtocolError(
                                'Native resumed turn boundary missing; reconciliation required',
                                history_diagnostic=_history_diagnostic(
                                    'resumed_boundary_missing',
                                    previous if previous is not None else previous_public,
                                    history,
                                    call_site='resumed_boundary',
                                    interaction_seq=current_interaction,
                                ),
                            )
                        baseline, _ = sliced
                        for p_entry in baseline:
                            if p_entry.get('sessionUpdate') == 'tool_call' and p_entry.get('toolCallId'):
                                predecessor_tool_ids.add(p_entry['toolCallId'])
                        resumed_boundary_confirmed = True
                    turn_history = additions(baseline, history, background_growth=True,
                        call_site='baseline', interaction_seq=0)
                    if _has_attributed_load_fatal(
                        owner, turn_history,
                        fatal_fn=fatal_error,
                        resumed=resumed,
                        baseline=baseline,
                        prompt_text=prompt_text,
                        known_current_ids=_known_current_tool_ids(turn_history),
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=True,
                    ):
                        owner.fatal_observed = True
                        owner.review_blocked = True
                        raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                    public_history = turn_history
                    if previous is None:
                        fresh_sections = {0: first_replay(previous_public, public_history,
                            call_site='initial_replay', interaction_seq=0)}
                    else:
                        old_sections = history_sections(comparison, task, commands)
                        new_sections = history_sections(history, task, commands)
                        if not old_sections.keys() <= new_sections.keys():
                            raise ProtocolError('Native dialogue history missing; reconciliation required',
                                history_diagnostic=_history_diagnostic('dialogue_missing', comparison, history,
                                    background_growth=True, call_site='section', interaction_seq=current_interaction))
                        fresh_sections = {seq: additions(old_sections.get(seq, []), section, background_growth=True,
                            call_site='section', interaction_seq=seq)
                            for seq, section in new_sections.items()}
                    pre_load_dialogue = dialogue_public
                    if dialogue_public is not None:
                        if current_interaction not in fresh_sections:
                            raise ProtocolError('Native dialogue replay boundary missing; reconciliation required',
                                history_diagnostic=_history_diagnostic('dialogue_boundary_missing',
                                    comparison if comparison is not None else baseline, history,
                                    call_site='dialogue_replay', interaction_seq=current_interaction))
                        fresh_sections[current_interaction] = first_replay(dialogue_public, fresh_sections[current_interaction],
                            call_site='dialogue_replay', interaction_seq=current_interaction)
                        dialogue_public = None
                    fresh = [e for section in fresh_sections.values() for e in section]
                    prior_base = previous if previous is not None else (list(baseline) + list(previous_public))
                    prior_messages = _agent_chunks(prior_base) + _agent_chunks(pre_load_dialogue if previous is not None else ())
                    persisted_prior_slots = _agent_chunks(previous if previous is not None else baseline)
                    _reconcile_drained(
                        owner.pending_drained, history, fresh, recovered,
                        retry_state=getattr(owner, 'pending_retry_state', None),
                        prior_messages=prior_messages,
                        persisted_prior_slots=persisted_prior_slots,
                        call_site='drain_reconcile', interaction_seq=current_interaction,
                        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                        known_current_ids=_known_current_tool_ids(turn_history),
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=True,
                    )
                    reconciled_wire_tools = _collect_reconcile_tools(
                        owner.pending_drained,
                        getattr(owner, 'pending_retry_state', None),
                        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                        known_current_ids=_known_current_tool_ids(turn_history),
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=True,
                    )
                    _harvest_post_message_wake_ids(reconciled_wire_tools, turn_history, wake_post_tool_ids)
                    owner.pending_drained.clear()
                    owner.pending_retry_state = None
                    owner.drained_public_text = ''
                    owner.drained_line_pending = ''
                    for deferred, suffix, boundary in recovered:
                        update = dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=suffix))
                        for kind, text in deferred['decoder'].feed(dict(params=dict(update=update))):
                            emit(kind, text, interaction_seq=deferred['interaction_seq'])
                        if boundary:
                            for kind, text in deferred['decoder'].finish():
                                emit(kind, text, interaction_seq=deferred['interaction_seq'])
                        deferred['text'] = history[deferred['index']]['content']['text']
                        if not deferred['decoder'].pending:
                            deferred_questions.remove(deferred)
                    appended = history[len(previous if previous is not None else baseline):]
                    for seq, section in fresh_sections.items():
                        # A completed older response must not enter the current decoder.
                        target = decoder if seq == current_interaction else EventDecoder()
                        hist_dedupe = getattr(owner, 'history_degraded', False) and seq < current_interaction
                        for entry in section:
                            is_appended = entry in appended
                            for kind, text in target.feed(dict(params=dict(update=entry)), text_boundary=is_appended):
                                if kind == 'answer':
                                    already_seen = (
                                        ('answer', text) in emitted_events_by_seq.get(seq, set())
                                        or (hist_dedupe and any(('answer', text) in emitted_events_by_seq.get(p_seq, ()) for p_seq in range(current_interaction)))
                                    )
                                    _record_live_wire_answer(seq, text, deduped_already_seen=already_seen)
                                    if not (hist_dedupe and already_seen):
                                        _note_usable_answer(seq, text)
                                emit(kind, text, interaction_seq=seq, _degraded_dedupe=hist_dedupe,
                                     _historical_prior_seq=hist_dedupe)
                            if entry.get('sessionUpdate') == 'tool_call':
                                if is_appended:
                                    live_wire_answers_by_seq[seq] = []
                                _note_tool_status(entry.get('toolCallId'), _safe_tool_status(entry), seq)
                        if seq != current_interaction:
                            for kind, text in target.finish():
                                if kind == 'answer':
                                    already_seen = (
                                        ('answer', text) in emitted_events_by_seq.get(seq, set())
                                        or (hist_dedupe and any(('answer', text) in emitted_events_by_seq.get(p_seq, ()) for p_seq in range(current_interaction)))
                                    )
                                    _record_live_wire_answer(seq, text, deduped_already_seen=already_seen)
                                    if not (hist_dedupe and already_seen):
                                        _note_usable_answer(seq, text)
                                emit(kind, text, interaction_seq=seq, _degraded_dedupe=hist_dedupe,
                                     _historical_prior_seq=hist_dedupe)
                except ProtocolError as hist_exc:
                    h_diag = getattr(hist_exc, 'history_diagnostic', None)
                    reason = h_diag.get('reason_code') if isinstance(h_diag, dict) else None
                    unresumed_reused_baseline = (
                        reason in {'prefix_changed', 'history_shrank'}
                        and h_diag.get('call_site') == 'baseline'
                        and not owner.created_session
                        and not resumed
                    )
                    if reason not in _DEGRADABLE_HISTORY_REASONS or unresumed_reused_baseline:
                        raise
                    commands = store.get(task['id']).get('commands', {})
                    cur_dialogues = _current_dialogue_texts(commands)
                    confirmed_turn_h = None
                    if resumed_boundary_confirmed:
                        if resumed or baseline:
                            sliced_h = _slice_after_prompt_boundary(
                                history, prompt_text,
                                dialogue_texts=cur_dialogues,
                                predecessor_ids=predecessor_tool_ids,
                                current_ids=_known_current_tool_ids(),
                            )
                            if sliced_h is not None:
                                for p_entry in sliced_h[0]:
                                    if p_entry.get('sessionUpdate') == 'tool_call' and p_entry.get('toolCallId'):
                                        predecessor_tool_ids.add(p_entry['toolCallId'])
                                confirmed_turn_h = sliced_h[1]
                            att_boundary_confirmed = (confirmed_turn_h is not None)
                        else:
                            confirmed_turn_h = history
                            att_boundary_confirmed = True
                    else:
                        att_boundary_confirmed = False
                    cur_ids = _known_current_tool_ids(confirmed_turn_h)
                    salvage_slices = list(_iter_salvage_slices(
                        getattr(owner, 'pending_retry_state', None),
                        owner.pending_drained,
                        current_interaction=current_interaction,
                        baseline=baseline,
                        prompt_text=prompt_text,
                        task=task,
                        commands=commands,
                        pre_dialogue_history=pre_dialogue_history,
                        resumed=resumed,
                        known_current_ids=cur_ids,
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=att_boundary_confirmed,
                    ))
                    if resumed_boundary_confirmed:
                        history_for_fatal = confirmed_turn_h if confirmed_turn_h is not None else ([] if resumed else history)
                        if _has_attributed_load_fatal(
                            owner, history_for_fatal,
                            fatal_fn=fatal_error,
                            resumed=resumed,
                            baseline=baseline,
                            prompt_text=prompt_text,
                            known_current_ids=cur_ids,
                            known_predecessor_ids=predecessor_tool_ids,
                            dialogue_texts=cur_dialogues,
                            boundary_confirmed=att_boundary_confirmed,
                        ):
                            owner.fatal_observed = True
                            owner.review_blocked = True
                            raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                    else:
                        if (
                            _has_attributed_load_fatal(
                                owner, None,
                                fatal_fn=fatal_error,
                                resumed=resumed,
                                baseline=baseline,
                                prompt_text=prompt_text,
                                known_current_ids=cur_ids,
                                known_predecessor_ids=predecessor_tool_ids,
                                dialogue_texts=cur_dialogues,
                                boundary_confirmed=False,
                                extra_streams=[s_stream for _, s_stream, _ in salvage_slices] + list(live_turn_updates_by_seq.values()),
                            )
                            or fatal_error(decoder.text)
                        ):
                            owner.fatal_observed = True
                            owner.review_blocked = True
                            raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                    _check_degraded_drained_tools(
                        owner.pending_drained, history,
                        call_site='drain_reconcile', interaction_seq=current_interaction,
                        retry_state=getattr(owner, 'pending_retry_state', None),
                        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                        known_current_ids=cur_ids,
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=att_boundary_confirmed,
                    )
                    diag = dict(h_diag, turn=task['turn'])
                    if diag.get('interaction_seq') is None:
                        diag['interaction_seq'] = current_interaction
                    diag.setdefault('drained_before_load', getattr(owner, 'last_load_drained', 0))
                    diag.setdefault('load_retried', getattr(owner, 'last_load_retried', False))
                    owner.history_degraded = True
                    owner.last_history_diagnostic = diag
                    for s_seq, s_stream, s_live in salvage_slices:
                        if s_live:
                            for e in s_stream:
                                if e.get('sessionUpdate') == 'user_message_chunk':
                                    continue
                                target_seq = s_seq
                                if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId'):
                                    tid = e['toolCallId']
                                    for existing_seq, existing_entries in live_turn_updates_by_seq.items():
                                        if any(x.get('sessionUpdate') == 'tool_call' and x.get('toolCallId') == tid for x in existing_entries):
                                            target_seq = existing_seq
                                            break
                                live_turn_updates_by_seq.setdefault(target_seq, []).append(e)
                        for s_entry in s_stream:
                            if s_entry.get('sessionUpdate') == 'tool_call' and (s_live or s_seq == current_interaction):
                                _note_tool_status(s_entry.get('toolCallId'), _safe_tool_status(s_entry), s_seq)
                        for sig_kind, sig_text in _salvage_wire_signals(s_stream):
                            prior_salvage_seen = (not s_live and s_seq < current_interaction)
                            already_emitted = (
                                (sig_kind, sig_text) in emitted_events_by_seq.get(s_seq, set())
                                or (prior_salvage_seen and any((sig_kind, sig_text) in emitted_events_by_seq.get(p_seq, ()) for p_seq in range(current_interaction)))
                            )
                            emit(sig_kind, sig_text, interaction_seq=s_seq, _degraded_dedupe=True,
                                 _historical_prior_seq=prior_salvage_seen)
                            if sig_kind == 'answer' and not already_emitted:
                                _record_live_wire_answer(s_seq, sig_text)
                                _note_usable_answer(s_seq, sig_text)
                    if not resumed_boundary_confirmed:
                        deg_sections = {
                            seq: snapshot_tolerant(entries)
                            for seq, entries in sorted(live_turn_updates_by_seq.items())
                            if entries
                        }
                        deg_sections.setdefault(current_interaction, [])
                        collapsed_boundary = False
                        _reconcile_resumed_live_tools(deg_sections, history)
                        turn_history = [e for _, sec in sorted(deg_sections.items()) for e in sec]
                    else:
                        if baseline:
                            turn_history = list(confirmed_turn_h) if confirmed_turn_h is not None else list(history)
                        else:
                            turn_history = list(history)
                        try:
                            deg_sections = history_sections(turn_history, task, commands)
                        except ProtocolError:
                            deg_sections = {current_interaction: list(turn_history)}
                        collapsed_boundary = False
                        if current_interaction > 0 and current_interaction not in deg_sections:
                            collapsed_boundary = True
                            max_seq = max(deg_sections)
                            pre_part, post_part = _extract_post_dialogue_entries(deg_sections[max_seq], pre_dialogue_history)
                            deg_sections[max_seq] = pre_part
                            deg_sections[current_interaction] = post_part
                    for seq, sec in sorted(deg_sections.items()):
                        sec_dec = EventDecoder()
                        suppress_q = collapsed_boundary and seq == current_interaction
                        active_in_sec = any(
                            e.get('sessionUpdate') == 'tool_call' and e.get('status') not in {'completed', 'failed'}
                            for e in sec
                        )
                        last_failed_idx = max(
                            (i for i, e in enumerate(sec)
                             if e.get('sessionUpdate') == 'tool_call' and _safe_tool_status(e) == 'failed'),
                            default=-1,
                        )
                        sec_failed_keys = {
                            e.get('toolCallId') for e in sec
                            if e.get('sessionUpdate') == 'tool_call'
                            and _safe_tool_status(e) == 'failed'
                            and e.get('toolCallId')
                        }
                        sec_usable_idx = 0
                        def _note_deg_answer(a_seq, a_text, after_failed):
                            nonlocal sec_usable_idx, unrecovered_live_tool_failure
                            if not is_usable_answer_line(a_text):
                                return
                            sec_usable_idx += 1
                            if not after_failed:
                                return
                            if unrecovered_live_tool_failure and failure_hwm is not None:
                                f_seq, f_cnt = failure_hwm
                                if a_seq > f_seq or (
                                    a_seq == f_seq
                                    and sec_usable_idx > f_cnt
                                    and failed_tools_by_seq.get(f_seq, set()) <= sec_failed_keys
                                ):
                                    usable_answer_count_by_seq[a_seq] = max(usable_answer_count_by_seq.get(a_seq, 0), sec_usable_idx)
                                    unrecovered_live_tool_failure = False
                                    failed_tools_by_seq.clear()
                            else:
                                usable_answer_count_by_seq[a_seq] = max(usable_answer_count_by_seq.get(a_seq, 0), sec_usable_idx)
                        for idx, entry in enumerate(sec):
                            for kind, text in sec_dec.feed(
                                dict(params=dict(update=entry)),
                                text_boundary=(idx < len(sec) - 1 or (not resumed_boundary_confirmed and not active_in_sec)),
                            ):
                                if kind == 'answer':
                                    _note_deg_answer(seq, text, idx > last_failed_idx)
                                emit(kind, text, interaction_seq=seq, _degraded_dedupe=True,
                                     _suppress_prior_question=suppress_q,
                                     _historical_prior_seq=(seq < current_interaction))
                            if entry.get('sessionUpdate') == 'tool_call':
                                _note_tool_status(entry.get('toolCallId'), _safe_tool_status(entry), seq,
                                                  usable_count_override=sec_usable_idx)
                        if seq == current_interaction:
                            if pending_question(sec_dec) and (resumed_boundary_confirmed or active_in_sec):
                                decoder.pending = sec_dec.pending
                                decoder.pending_overflow = sec_dec.pending_overflow
                            else:
                                decoder.pending = ''
                                decoder.pending_overflow = False
                                for kind, text in sec_dec.finish():
                                    if kind == 'answer':
                                        _note_deg_answer(seq, text, len(sec) > last_failed_idx)
                                    emit(kind, text, interaction_seq=seq, _degraded_dedupe=True,
                                         _suppress_prior_question=suppress_q)
                        elif not pending_question(sec_dec):
                            for kind, text in sec_dec.finish():
                                if kind == 'answer':
                                    _note_deg_answer(seq, text, len(sec) > last_failed_idx)
                                emit(kind, text, interaction_seq=seq, _degraded_dedupe=True,
                                     _historical_prior_seq=(seq < current_interaction))
                    dialogue_public = None
                    deg_wire_tools = _collect_reconcile_tools(
                        owner.pending_drained,
                        getattr(owner, 'pending_retry_state', None),
                        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                        known_current_ids=cur_ids,
                        known_predecessor_ids=predecessor_tool_ids,
                        dialogue_texts=cur_dialogues,
                        boundary_confirmed=att_boundary_confirmed,
                    )
                    for _, s_stream, _ in salvage_slices:
                        for s_entry in s_stream:
                            if s_entry.get('sessionUpdate') == 'tool_call':
                                deg_wire_tools.append(s_entry)
                    _harvest_post_message_wake_ids(deg_wire_tools, turn_history, wake_post_tool_ids)
                    owner.pending_drained.clear()
                    owner.pending_retry_state = None
                    owner.drained_public_text = ''
                    owner.drained_line_pending = ''
                    fresh = [e for sec in deg_sections.values() for e in sec]
                    recovered = []
                effective_history = turn_history if not resumed_boundary_confirmed else history
                previous = effective_history
                now = time.time()
                has_recovery = any(suffix or boundary for _, suffix, boundary in recovered)
                if fresh or has_recovery or last_semantic_change is None:
                    last_semantic_change = now
                if any(e.get('sessionUpdate') != 'user_message_chunk' for e in fresh) or has_recovery:
                    last_visible = time.monotonic()
                    quiet_reviews = 0
                effective_tool_ids = {
                    e.get('toolCallId') for e in effective_history
                    if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')
                }
                missing_live_active = {}
                for entries in live_turn_updates_by_seq.values():
                    for e in snapshot_tolerant(entries):
                        if e.get('sessionUpdate') != 'tool_call':
                            continue
                        tid = e.get('toolCallId')
                        if (tid and tid not in effective_tool_ids
                                and tool_last_status.get(tid) in {'pending', 'in_progress'}):
                            missing_live_active[tid] = dict(e, status=tool_last_status[tid])
                prior_obs = store.get(task['id']).get('native_observation') or {}
                #   Observation: persist what this pass saw, so an interrupted runner can resume
                #   from the record instead of from memory.
                obs_payload = dict(turn=task['turn'], last_success_at=now,
                    last_semantic_change_at=last_semantic_change,
                    pending_tools=[dict(id=safe_tool_id(e['toolCallId']), name=safe_tool_name(e.get('title')), kind=safe_tool_kind(e.get('kind')),
                        status=e['status']) for e in list(effective_history) + list(missing_live_active.values()) if e['sessionUpdate']=='tool_call'
                        and e.get('status') in {'pending', 'in_progress'}],
                    question_ids=store.get(task['id']).get('questions', []), input_available=True,
                    question_blockers=[dict(interaction_seq=d['interaction_seq'], reason='incomplete_question',
                        available_actions=['observe', 'dialogue', 'cancel'], blocks_completion=True)
                        for d in deferred_questions]+([dict(interaction_seq=current_interaction,
                            reason='incomplete_question', available_actions=['observe', 'dialogue', 'cancel'],
                            blocks_completion=True)] if pending_question(decoder) else []))
                if getattr(owner, 'history_degraded', False) or prior_obs.get('history_degraded'):
                    obs_payload['history_degraded'] = True
                hist_diag_val = getattr(owner, 'last_history_diagnostic', None) or prior_obs.get('history_diagnostic')
                if hist_diag_val is not None:
                    obs_payload['history_diagnostic'] = hist_diag_val
                obs_persisted = False
                def _persist_observation():
                    nonlocal obs_persisted
                    if obs_persisted:
                        return
                    obs_persisted = True
                    # Persist only reconciled successful loads, never partial RPC updates.
                    store.update(
                        task['id'],
                        native_snapshot=[e for e in effective_history if e['sessionUpdate'] != 'user_message_chunk'],
                        native_permission_decisions=owner.permission_decisions,
                        native_observation=obs_payload,
                    )
                current_text = '\n'.join(e['content']['text'] for e in turn_history if e['sessionUpdate'] == 'agent_message_chunk')
                if getattr(owner, 'fatal_observed', False) or _has_completed_fatal_line(turn_history) or fatal_error(current_text):
                    _persist_observation()
                    raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                owner.drain_pending(check_cancel=check_cancel)
                if owner.pending_drained:
                    # Keep the reconciled checkpoint: the next round may exit before a successful load.
                    _persist_observation()
                    continue
                blockers = obs_payload['question_blockers']
                signature = tuple(b['interaction_seq'] for b in blockers)
                if signature and signature != blocker_notice:
                    # Persist first: the notice is only actionable once the blocker is readable (bridge dialogue admission).
                    _persist_observation()
                    public_emit('stage', 'Native question fragment incomplete; observe this owner for a complete boundary, '
                        'or explicitly dialogue/cancel after review. Completion remains blocked; no partial question published.',
                        interaction_seq=signature[0], notice_kind='incomplete_question', question_blockers=blockers)
                blocker_notice = signature
                #   Dialogue claim: apply any pending operator intervention against the live turn.
                entry = store.native_dialogue_claim(*binding)
                if entry is not None:
                    if pending_question(decoder):
                        # An explicit input is not evidence that a background tail finished.
                        index = len(history)-1
                        if index < 0 or history[index]['sessionUpdate'] != 'agent_message_chunk':
                            _persist_observation()
                            raise ProtocolError('Deferred question location ambiguous; retain HOLD and inspect current interaction')
                        deferred = EventDecoder()
                        deferred.pending, deferred.pending_overflow = decoder.pending, decoder.pending_overflow
                        deferred_questions.append(dict(interaction_seq=current_interaction, index=index,
                            text=history[index]['content']['text'], decoder=deferred))
                        decoder.pending = ''
                        decoder.pending_overflow = False
                    else:
                        for kind, text in decoder.finish():
                            emit(kind, text)
                    pre_dialogue_history = list(history)
                    prev_interaction = current_interaction
                    current_interaction = entry['interaction_seq']
                    handoff_announced = False
                    handoff_first_seen = None
                    last_progress_at = None
                    workers_fresh = False
                    _persist_observation()
                    dialogue_live = []
                    def publish_dialogue(update):
                        nonlocal last_visible, quiet_reviews
                        dialogue_live.append(update)
                        if update.get('sessionUpdate') != 'user_message_chunk':
                            last_visible = time.monotonic()
                            quiet_reviews = 0
                        for kind, text in decoder.feed(dict(params=dict(update=update))):
                            if kind == 'answer':
                                _record_live_wire_answer(current_interaction, text)
                                _note_usable_answer(current_interaction, text)
                            emit(kind, text)
                        if update.get('sessionUpdate') == 'tool_call':
                            if update.get('tool_event') == 'tool_call':
                                live_wire_answers_by_seq[current_interaction] = []
                            _note_tool_status(update.get('toolCallId'), _safe_tool_status(update), current_interaction)
                    emit('stage', 'Dialogue '+entry['command_id']+' claimed; not yet sent.')
                    interaction_body = dialogue_body(task, entry)
                    target_blocker_seq = entry.get('blocker_interaction_seq')
                    if (type(target_blocker_seq) is int
                            and entry.get('question_id') is None
                            and not entry.get('question_ids')):
                        for deferred in deferred_questions:
                            if deferred['interaction_seq'] == target_blocker_seq:
                                deferred.update(
                                    replacement_command=entry['command_id'],
                                    replacement_body=interaction_body,
                                    replacement_slot_text=deferred['text'],
                                )
                                break
                    store.native_dialogue_state(*binding, entry['command_id'], 'send_started')
                    decoder.final_answer = ''
                    response, _ = owner.request('session/prompt', dict(sessionId=owner.session_id,
                        prompt=[dict(type='text', text=interaction_body)]), timeout=None,
                        check_cancel=check_cancel, on_update=publish_dialogue)
                    if check_cancel():
                        if response.get('stopReason')=='cancelled':
                            store.native_dialogue_state(*binding,entry['command_id'],'cancelled')
                        return cancel_cleanup(effective_history, notify=not owner.request_cancel_sent,
                            stop_reason=response.get('stopReason'))
                    if response.get('stopReason') != 'end_turn':
                        raise ProtocolError('Native dialogue did not return end_turn; effects unknown')
                    for kind, text in decoder.finish():
                        if kind == 'answer':
                            _record_live_wire_answer(current_interaction, text)
                            _note_usable_answer(current_interaction, text)
                        emit(kind, text)
                    d_ans = decoder.final_answer.strip()
                    dialogue_public = snapshot([e for e in dialogue_live if e['sessionUpdate']!='user_message_chunk'])
                    _harvest_post_message_wake_ids(dialogue_live, dialogue_public, wake_post_tool_ids)
                    live_turn_updates_by_seq[current_interaction] = [
                        e for e in dialogue_live if e.get('sessionUpdate') != 'user_message_chunk'
                    ]
                    store.native_dialogue_state(*binding, entry['command_id'], 'returned')
                    if getattr(owner, 'fatal_observed', False) or fatal_error(decoder.text):
                        raise ProtocolError('AGY reported a fatal execution error; outcome unknown, no automatic replay')
                    emit('stage', 'Dialogue '+entry['command_id']+' returned; verify the requested result independently.')
                    d_diag = is_standalone_incomplete_diagnostic(d_ans)
                    if mode == 'teamwork':
                        response_floor = dialogue_public if any(
                            _is_handoff_tool(e, 'teamwork') for e in dialogue_public) else []
                    elif mode == 'swarm':
                        if not unrecovered_live_tool_failure:
                            d_slice = _classify_swarm_slice(
                                dialogue_public, d_ans,
                                wake_post_tool_ids=wake_post_tool_ids,
                                after_prior_handoff=swarm_handoff_observed,
                                exclude_handoff_ids=applied_handoff_ids,
                                exclude_status_ids=applied_status_ids,
                                allow_empty_handoff_hold=True,
                            )
                            if d_slice['has_unresolved_handoff']:
                                swarm_handoff_observed = True
                            elif d_slice['has_fresh_terminal_status']:
                                swarm_handoff_observed = False
                            workers_fresh = d_slice['has_fresh_working_status']
                            if workers_fresh:
                                _note_handoff_progress()
                            response_floor = dialogue_public if d_slice['interim'] else []
                        else:
                            workers_fresh = False
                            response_floor = []
                        for e in dialogue_public:
                            tid = e.get('toolCallId')
                            if not tid:
                                continue
                            if _is_handoff_tool(e, 'swarm', wake_post_tool_ids=wake_post_tool_ids):
                                applied_handoff_ids.add(tid)
                            elif _is_completed_swarm_status(e):
                                applied_status_ids.add(tid)
                                grace_refreshed_status_ids.add(tid)
                    else:
                        response_floor = []
                    if response_floor:
                        live_wire_answers_by_seq[current_interaction] = []
                    live_interaction_answers[current_interaction] = (
                        '' if (response_floor or is_board_navigation_only(d_ans) or d_diag is not None) else d_ans
                    )
                    continue
                #   Outcome classification: compute whether the turn is still active, then slice the
                #   response history down to what the foreground turn actually answered.
                current = store.get(task['id'])
                active = (
                    any(e.get('status') not in {'completed','failed'} for e in turn_history
                        if e['sessionUpdate']=='tool_call')
                    or bool(missing_live_active)
                )

                response_history = turn_history
                if not resumed_boundary_confirmed:
                    response_history = list(deg_sections.get(current_interaction, []))
                elif interaction_body is not None:
                    boundary = next((index for index,e in enumerate(turn_history)
                        if e['sessionUpdate']=='user_message_chunk' and interaction_body in e['content']['text']), None)
                    if boundary is not None:
                        response_history = turn_history[boundary+1:]
                    elif getattr(owner, 'history_degraded', False):
                        response_history = _extract_post_dialogue_entries(turn_history, pre_dialogue_history)[1]
                    else:
                        response_history = []
                if mode == 'teamwork' and any(_is_handoff_tool(e, 'teamwork') for e in fresh):
                    response_floor = response_history
                    _note_handoff_progress()
                full_response_history = response_history
                if response_floor:
                    try:
                        response_history = first_replay(response_floor, response_history,
                            call_site='response_floor_replay', interaction_seq=current_interaction)
                    except ProtocolError:
                        if not getattr(owner, 'history_degraded', False):
                            _persist_observation()
                            raise
                        last_handoff = max(
                            (i for i, e in enumerate(response_history)
                             if _is_handoff_tool(e, mode, wake_post_tool_ids=wake_post_tool_ids)),
                            default=-1,
                        )
                        if last_handoff >= 0:
                            response_history = response_history[last_handoff + 1:]
                if (mode == 'swarm' and not active and not unrecovered_live_tool_failure
                        and not current.get('questions') and not pending_question(decoder)
                        and response_history):
                    slice_dec = EventDecoder()
                    for item in response_history:
                        slice_dec.feed(dict(params=dict(update=item)))
                    slice_dec.finish()
                    slice_ans = slice_dec.final_answer.strip()
                    if slice_ans and not pending_question(slice_dec):
                        load_slice = _classify_swarm_slice(
                            response_history, slice_ans,
                            wake_post_tool_ids=wake_post_tool_ids,
                            after_prior_handoff=swarm_handoff_observed,
                            exclude_handoff_ids=applied_handoff_ids,
                            exclude_status_ids=applied_status_ids,
                            allow_empty_handoff_hold=False,
                        )
                        if load_slice['has_unresolved_handoff']:
                            swarm_handoff_observed = True
                        elif load_slice['has_fresh_terminal_status']:
                            swarm_handoff_observed = False
                        workers_fresh = load_slice['has_fresh_working_status']
                        if (workers_fresh
                                or load_slice['has_fresh_terminal_status']
                                or load_slice['has_unresolved_handoff']
                                or (load_slice['interim'] and not is_board_navigation_only(slice_ans))):
                            _note_handoff_progress()
                        for e in response_history:
                            tid = e.get('toolCallId')
                            if not tid:
                                continue
                            if _is_handoff_tool(e, 'swarm', wake_post_tool_ids=wake_post_tool_ids):
                                applied_handoff_ids.add(tid)
                            elif _is_completed_swarm_status(e):
                                applied_status_ids.add(tid)
                                grace_refreshed_status_ids.add(tid)
                        if load_slice['interim']:
                            response_floor = [
                                e for e in full_response_history if e.get('sessionUpdate') != 'user_message_chunk'
                            ]
                            live_interaction_answers[current_interaction] = ''
                            live_wire_answers_by_seq[current_interaction] = []
                            response_history = []
                    elif not pending_question(slice_dec):
                        status_only = _classify_swarm_slice(
                            response_history, '',
                            wake_post_tool_ids=wake_post_tool_ids,
                            after_prior_handoff=swarm_handoff_observed,
                            exclude_handoff_ids=applied_handoff_ids,
                            exclude_status_ids=applied_status_ids,
                            allow_empty_handoff_hold=False,
                        )
                        status_predicate = None
                        if status_only['has_fresh_working_status']:
                            workers_fresh = True
                            status_predicate = (
                                lambda e: _is_completed_swarm_status(e)
                                and e.get('native_work_pending') is True
                            )
                        elif status_only['has_fresh_terminal_status']:
                            workers_fresh = False
                            status_predicate = _is_positive_terminal_swarm_status
                        if status_predicate is not None:
                            base_idx = len(full_response_history) - len(response_history)
                            fresh_keys = {
                                e.get('toolCallId') or ('_pos', current_interaction, base_idx + idx)
                                for idx, e in enumerate(response_history)
                                if status_predicate(e) and e.get('toolCallId') not in applied_status_ids
                            }
                            if fresh_keys - grace_refreshed_status_ids:
                                grace_refreshed_status_ids.update(fresh_keys)
                                _note_handoff_progress()
                #   Settlement: build the result decoder, decide whether the turn is finished, and
                #   extract the answer. Branches that find the turn still blocked loop round again.
                result_decoder = EventDecoder()
                for item in response_history:
                    result_decoder.feed(dict(params=dict(update=item)))
                if not turn_history and not decoder.final_answer.strip() and not live_interaction_answers.get(current_interaction, '').strip():
                    _persist_observation()
                    raise ProtocolError('Native response has no final answer; outcome unknown')
                if (not active and not getattr(owner, 'fatal_observed', False)
                        and not pending_question(decoder) and not pending_question(result_decoder)
                        and not current.get('questions')):
                    result_decoder.finish()
                    if (getattr(owner, 'history_degraded', False)
                            and not result_decoder.tool_failed
                            and not unrecovered_live_tool_failure):
                        live_lines = live_wire_answers_by_seq.get(current_interaction, [])
                        usable_live = [ln for ln in live_lines if is_usable_answer_line(ln)]
                        hist_lines = [ln.strip() for ln in result_decoder.final_answer.splitlines() if ln.strip()]
                        if usable_live and (
                            not hist_lines
                            or is_board_navigation_only(result_decoder.final_answer)
                            or any(ln not in hist_lines for ln in usable_live)
                        ):
                            result_decoder.final_answer = '\n'.join(live_lines) + '\n'
                        elif not hist_lines or is_board_navigation_only(result_decoder.final_answer):
                            fallback_ans = live_interaction_answers.get(current_interaction, '').strip()
                            if fallback_ans and not is_board_navigation_only(fallback_ans):
                                result_decoder.final_answer = fallback_ans + '\n'
                    if unrecovered_live_tool_failure and not result_decoder.final_answer.strip():
                        result_decoder.tool_failed = True
                    # This native response is navigation/progress, not the requested result.
                    board_hint = is_board_navigation_only(result_decoder.final_answer)
                    handoff_only = bool(response_floor) and not result_decoder.final_answer.strip()
                    has_delegation = any(
                        e.get('sessionUpdate') == 'tool_call' and e.get('title') in ({'swarm'} | handoff_names)
                        for e in turn_history
                    )
                    if not resumed_boundary_confirmed:
                        result_decoder.stop_reason = 'end_turn'
                        diag_note = outcome_note(result_decoder, 0, 'completed')
                        if (
                            unrecovered_live_tool_failure
                            or diag_note
                            or (not has_delegation and (board_hint or handoff_only or not result_decoder.final_answer.strip()))
                        ):
                            _persist_observation()
                            raise ProtocolError(
                                diag_note or 'Native resumed turn boundary missing; reconciliation required',
                                history_diagnostic=owner.last_history_diagnostic,
                            )
                    if board_hint or handoff_only:
                        grace_now = time.monotonic()
                        if handoff_first_seen is None:
                            handoff_first_seen = grace_now
                        if last_progress_at is None:
                            last_progress_at = handoff_first_seen
                        pending_reason = ('board_navigation_only' if board_hint
                                          else 'native_handoff_only')
                        obs_payload['response_pending_reason'] = pending_reason
                        _persist_observation()
                        delegated = (
                            has_delegation
                            or workers_fresh
                            or any(
                                _is_handoff_tool(e, mode, wake_post_tool_ids=wake_post_tool_ids)
                                for e in (*full_response_history, *response_floor)
                            )
                        )
                        grace_expired = (grace_now - last_progress_at >= _handoff_grace())
                        ceiling_expired = (grace_now - handoff_first_seen >= _handoff_ceiling())
                        if not handoff_announced and (not delegated or grace_expired or ceiling_expired):
                            handoff_announced = True
                            if workers_fresh and ceiling_expired and not grace_expired:
                                elapsed_handoff = int(grace_now - handoff_first_seen)
                                notice_text = (
                                    f'Native turn has no final public answer yet ({elapsed_handoff}s since handoff), '
                                    'while delegated workers are still running. '
                                    'Inspect the task or wait for completion, send a dialogue prompt, or cancel. '
                                    'No timeout will close it.'
                                )
                            elif delegated and ceiling_expired and not grace_expired:
                                elapsed_handoff = int(grace_now - handoff_first_seen)
                                notice_text = (
                                    f'Native turn has no final public answer yet ({elapsed_handoff}s since handoff); '
                                    'prior delegation was observed, with no active worker currently confirmed running. '
                                    'Inspect the task, send a dialogue prompt for the final answer, or cancel. '
                                    'No timeout will close it.'
                                )
                            else:
                                # Nobody watches the event stream: a quiet notice stays invisible and the
                                # turn waits for days. Announce the required action once, loudly, then
                                # keep waiting without any timeout - the wait itself is legitimate.
                                notice_text = (
                                    'Native turn ended with no final public answer (handoff/navigation only). '
                                    'It is waiting for your input: send a dialogue prompt for the final answer, '
                                    'or cancel. No timeout will close it.'
                                )
                            emit('stage', notice_text,
                                 pending_reason=pending_reason, notice_kind='handoff_action',
                                 needs_coordinator_action=True)
                        review()
                        owner.drain_pending(check_cancel=check_cancel)
                        time.sleep(.1)
                        continue
                    if not result_decoder.final_answer.strip():
                        _persist_observation()
                        review()
                        owner.drain_pending(check_cancel=check_cancel)
                        time.sleep(.1)
                        continue
                    # Only an explicitly targeted blocker_interaction_seq dialogue can replace
                    # a non-growing incomplete fragment, and only after return, unchanged
                    # slot text, exact replay boundary, empty formal questions, and a final
                    # usable public response.
                    deferred_cleared = False
                    for deferred in list(deferred_questions):
                        command = current.get('commands', {}).get(deferred.get('replacement_command'), {})
                        d_index = deferred['index']
                        if (command.get('status') == 'returned' and command.get('question_id') is None
                                and not command.get('question_ids')
                                and type(command.get('blocker_interaction_seq')) is int
                                and command.get('blocker_interaction_seq') == deferred['interaction_seq']
                                and d_index < len(history)
                                and history[d_index].get('sessionUpdate') == 'agent_message_chunk'
                                and history[d_index]['content']['text'] == deferred['text']
                                and deferred.get('replacement_slot_text') == deferred['text']
                                and any(e.get('sessionUpdate') == 'user_message_chunk'
                                        and e.get('content', {}).get('text') == deferred.get('replacement_body')
                                        for e in history[d_index+1:])):
                            deferred_questions.remove(deferred)
                            deferred_cleared = True
                            emit('stage', 'Incomplete question superseded by returned dialogue '+command['command_id']+
                                ' and its final public response; not a token answer.',
                                interaction_seq=deferred['interaction_seq'])
                    if deferred_questions:
                        if deferred_cleared:
                            obs_payload['question_blockers'] = [
                                dict(interaction_seq=d['interaction_seq'], reason='incomplete_question',
                                     available_actions=['observe', 'dialogue', 'cancel'], blocks_completion=True)
                                for d in deferred_questions
                            ]
                        _persist_observation()
                        review()
                        owner.drain_pending(check_cancel=check_cancel)
                        time.sleep(.1)
                        continue
                    obs_payload['question_blockers'] = []
                    _persist_observation()
                    for kind,text in decoder.finish():
                        emit(kind,text)
                    if not store.native_input_seal(*binding, current_interaction):
                        continue
                    # Content failure does not erase the proven protocol settlement.
                    # Reuse single-mode policy only after the existing safe boundary.
                    result_decoder.stop_reason = 'end_turn'
                    note = outcome_note(result_decoder, 0, 'completed')
                    if not note and unrecovered_live_tool_failure:
                        note = ('AGY tool failed without a final answer although the protocol ended '
                                'end_turn with exit 0; turn not completed, outcome unknown, no automatic replay. '
                                'Tool failure cause unknown; permission decisions are not observable in the public Shared Runtime events.')
                    state = 'unknown' if note else 'completed'
                    if not note:
                        store.update(task['id'], native_result=dict(turn=task['turn'],interaction_seq=current_interaction,
                            result=result_decoder.final_answer.strip(), source='native-public-response'))
                    unloaded = unload('completion')
                    store.native_cleanup_commit(*binding,cleanup_token,dict(kind='native-mode-settled',mode=mode,
                        task=task['id'],turn=task['turn'],launch_id=task['launch_id'],epoch=task.get('control_epoch',1),
                        session_id=owner.session_id,session_unloaded=unloaded,outcome=state,
                        evidence='public-response-and-session-unload',all_descendants_proven_stopped=False))
                    store.update(task['id'],native_phase='settled',native_workers='unobserved')
                    settled_result = TurnResult(state, 0, 'end_turn', note)
                    return settled_result
                _persist_observation()
                #   Review and drain: hand the turn back, then let the owner flush what is queued.
                review()
                # Observation interval, never an execution deadline or generation prompt.
                for _ in range(20):
                    owner.drain_pending(check_cancel=check_cancel)
                    current = store.get(task['id'])
                    if (owner.pending_drained or current['state'] == 'cancelling'
                            or any(c.get('kind')=='dialogue' and c.get('status')=='accepted'
                                   for c in current.get('commands', {}).values())):
                        break
                    time.sleep(.1)
    except (ProtocolError, OSError) as exc:
        abnormal_exit = True
        if 'deferred_questions' in locals() and deferred_questions:
            observation = dict(store.get(task['id']).get('native_observation') or {})
            observation.pop('response_pending_reason', None)
            reason = ('history_ambiguous' if str(exc).startswith('Deferred question history ambiguous;')
                      else 'unresolved_question')
            observation['question_blockers'] = [dict(interaction_seq=d['interaction_seq'], reason=reason,
                available_actions=['inspect_origin', 'reconcile_hold'], blocks_completion=True) for d in deferred_questions]
            store.update(task['id'], native_observation=observation)
        if isinstance(exc, ProtocolError):
            note = str(exc)
        else:
            phase = getattr(owner, 'last_rpc_phase', None) or ('post_submit' if submitted else 'setup')
            note = (f'Native ACP transport I/O error during {phase} '
                    f'[reason=acp_transport_io_error phase={phase} submitted={bool(submitted)}]; '
                    'effects unknown, no automatic replay')
        if getattr(exc, 'history_diagnostic', None) is not None:
            diag = dict(exc.history_diagnostic, turn=task['turn'])
            if diag.get('interaction_seq') is None and 'current_interaction' in locals():
                diag['interaction_seq'] = current_interaction
            if owner is not None:
                diag.setdefault('drained_before_load', getattr(owner, 'last_load_drained', 0))
                diag.setdefault('load_retried', getattr(owner, 'last_load_retried', False))
            observation = dict(store.get(task['id']).get('native_observation') or {})
            observation.pop('response_pending_reason', None)
            observation.setdefault('turn', task['turn'])
            observation['history_diagnostic'] = diag
            if 'binding' in locals():
                store.native_owner_diagnostics(*binding, native_observation=observation)
            else:
                store.update(task['id'], native_observation=observation)
            formatted = _format_history_diagnostic(diag)
            if formatted:
                note = note + ' ' + formatted
        if owner is not None and owner.session_id and not submitted:
            try:
                unload('preprompt-failure')
                if owner.created_session and baseline == [] and cleanup_token:
                    store.native_cleanup_commit(*binding, cleanup_token, dict(kind='fresh-no-prompt', task=task['id'],
                        session_id=owner.session_id, turn=task['turn'], launch_id=task['launch_id'],
                        epoch=task.get('control_epoch',1), workers=[], no_prompt=True, fresh=True, baseline_empty=True,
                        session_unloaded=True, all_descendants_proven_stopped=False))
            except ProtocolError:
                pass  # Original failure remains authoritative; cleanup unproven.
        if owner is not None and getattr(owner, 'request_cancel_sent', False):
            cancellation_unverified = True
            if not store.get(task['id']).get('native_cancel'):
                nc = dict(foreground='unsettled', stop_reason=None,
                    session_unloaded=False, resumable=False, workers='unknown',
                    all_descendants_proven_stopped=False,
                    write_lock_retained=bool(task.get('write')))
                if 'binding' in locals():
                    store.native_owner_diagnostics(*binding, native_cancel=nc)
                else:
                    store.update(task['id'], native_cancel=nc)
        existing_obs = store.get(task['id']).get('native_observation')
        if isinstance(existing_obs, dict) and 'response_pending_reason' in existing_obs:
            cleaned_obs = dict(existing_obs)
            cleaned_obs.pop('response_pending_reason', None)
            if 'binding' in locals():
                store.native_owner_diagnostics(*binding, native_observation=cleaned_obs)
            else:
                store.update(task['id'], native_observation=cleaned_obs)
        store.update(task['id'], native_phase='unknown', native_workers='unknown' if submitted else 'not_submitted')
        return TurnResult('unknown', None, None, note)
    finally:
        if 'binding' in locals():
            try:
                store.native_input_end(*binding)
            except ValueError:
                pass  # A stale owner cannot mutate its successor or release fence.
        if owner is not None:
            no_force = bool(
                cancellation_unverified
                or abnormal_exit
                or settled_result is None
                or settled_result.state == 'unknown'
            )
            exit_receipt = owner.stop(force=False) if no_force else owner.stop()
            try:
                store.native_owner_diagnostics(*binding,native_owner_exit=exit_receipt,
                                               native_permission_decisions=owner.permission_decisions)
            except ValueError:
                pass  # Closed/replaced identity cannot be reopened by final diagnostics.
