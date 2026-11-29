"""AGY replay and observation over ACP update streams.

Pure functions over the update/dialogue payloads AGY emits: they read records and
strings and return normalised views. They depend only on the wire-text leaf and
the standard library, so both agy_native and agy_dynamic can share them without
importing each other.
"""
import json

try:
    from .agy_lines import AGY_FATAL_LINE as _AGY_FATAL_CONST
    from .events import (EventDecoder, SESSION_UPDATE_KINDS, SUBSTANTIVE_EVENT_KINDS,
                         TOOL_STATUSES, safe_tool_id)
except ImportError:
    from agy_lines import AGY_FATAL_LINE as _AGY_FATAL_CONST
    from events import (EventDecoder, SESSION_UPDATE_KINDS, SUBSTANTIVE_EVENT_KINDS,
                        TOOL_STATUSES, safe_tool_id)


class ProtocolError(RuntimeError):
    def __init__(self, message, *, history_diagnostic=None):
        super().__init__(message)
        self.history_diagnostic = history_diagnostic
def snapshot(updates):
    result, tools = [], {}
    skip_keys = {'tool_event', 'swarm_update', 'status_args_invalid', 'status_output_pending', 'post_message_wake_handoff', '_retry_create'}
    for value in updates:
        if value['sessionUpdate'] == 'tool_call':
            key = value['toolCallId']
            if not key:
                raise ProtocolError('Tool history omitted identity')
            if key in tools:
                old=tools[key]
                if 'kind' in value and 'kind' in old and value['kind']!=old['kind']:
                    raise ProtocolError('Native tool identity changed; reconciliation required')
                identity=value.get('swarm',value.get('swarm_update',{}) if 'swarm' in old else {})
                if any(k in old.get('swarm',{}) and v!=old['swarm'][k] for k,v in identity.items()):
                    raise ProtocolError('Native tool identity changed; reconciliation required')
                if identity:
                    old['swarm']=dict(old.get('swarm',{}),**identity)
                old.update({k:v for k,v in value.items() if k != 'swarm' and k not in skip_keys})
                if ('status_output_pending' in value and old.get('title') == 'swarm'
                        and old.get('swarm', {}).get('action') == 'status'):
                    if value['status_output_pending'] is None:
                        old.pop('native_work_pending', None)
                    else:
                        old['native_work_pending'] = value['status_output_pending']
                if 'post_message_wake_handoff' in value and old.get('title') == 'post_message':
                    old['swarm_wake_handoff'] = value['post_message_wake_handoff']
            else:
                tools[key] = {k:v for k,v in value.items() if k not in skip_keys}
                result.append(tools[key])
        elif result and result[-1]['sessionUpdate'] == value['sessionUpdate']:
            result[-1]['content']['text'] += value['content']['text']
        else:
            result.append(json.loads(json.dumps(value)))
    return result
def snapshot_tolerant(updates):
    result, tools = [], {}
    skip_keys = {'tool_event', 'swarm', 'swarm_update', 'status_args_invalid', 'status_output_pending', 'post_message_wake_handoff', '_retry_create'}
    for value in updates:
        if value['sessionUpdate'] == 'tool_call':
            key = value['toolCallId']
            if not key:
                raise ProtocolError('Tool history omitted identity')
            if key in tools:
                old = tools[key]
                if 'kind' in value and 'kind' in old and value['kind'] != old['kind']:
                    raise ProtocolError('Native tool identity changed; reconciliation required')
                identity = value.get('swarm', value.get('swarm_update', {}) if ('swarm' in old or old.get('title') == 'swarm' or value.get('title') == 'swarm') else {})
                if any(k in old.get('swarm', {}) and v != old['swarm'][k] for k, v in identity.items()):
                    raise ProtocolError('Native tool identity changed; reconciliation required')
                if identity:
                    old['swarm'] = dict(old.get('swarm', {}), **identity)
                old_s = _safe_tool_status(old)
                new_s = _safe_tool_status(value)
                if old_s in {'completed', 'failed'} and new_s in {'completed', 'failed'} and old_s != new_s:
                    raise ProtocolError('Native tool identity changed; reconciliation required')
                status_regressed = old_s is not None and new_s is not None and _TOOL_STATUS_RANK[new_s] < _TOOL_STATUS_RANK[old_s]
                for k, v in value.items():
                    if k in skip_keys:
                        continue
                    if k == 'status':
                        if status_regressed:
                            continue
                        old['status'] = v
                    elif k == 'native_work_pending' and status_regressed:
                        continue
                    elif k in {'title', 'kind'} and not v and old.get(k):
                        continue
                    else:
                        old[k] = v
                if (not status_regressed and 'status_output_pending' in value
                        and old.get('title') == 'swarm'
                        and old.get('swarm', {}).get('action') == 'status'):
                    if value['status_output_pending'] is None:
                        old.pop('native_work_pending', None)
                    else:
                        old['native_work_pending'] = value['status_output_pending']
                if 'post_message_wake_handoff' in value and old.get('title') == 'post_message':
                    old['swarm_wake_handoff'] = value['post_message_wake_handoff']
            else:
                entry = {k: v for k, v in value.items() if k not in {'tool_event', 'swarm_update', 'status_args_invalid', 'status_output_pending', 'post_message_wake_handoff', '_retry_create'}}
                if 'swarm' not in entry and value.get('swarm_update') and entry.get('title') == 'swarm':
                    entry['swarm'] = dict(value['swarm_update'])
                if ('status_output_pending' in value and entry.get('title') == 'swarm'
                        and entry.get('swarm', {}).get('action') == 'status'):
                    if value['status_output_pending'] is None:
                        entry.pop('native_work_pending', None)
                    else:
                        entry['native_work_pending'] = value['status_output_pending']
                if 'post_message_wake_handoff' in value and entry.get('title') == 'post_message':
                    entry['swarm_wake_handoff'] = value['post_message_wake_handoff']
                tools[key] = entry
                result.append(entry)
        elif result and result[-1]['sessionUpdate'] == value['sessionUpdate']:
            result[-1]['content']['text'] += value['content']['text']
        else:
            result.append(json.loads(json.dumps(value)))
    return result
def _safe_slot_type(entry):
    kind = entry.get('sessionUpdate') if isinstance(entry, dict) else None
    return kind if kind in SESSION_UPDATE_KINDS else None
def _safe_tool_status(entry):
    status = entry.get('status') if isinstance(entry, dict) else None
    return status if isinstance(status, str) and status in TOOL_STATUSES else None
def _entry_text(entry):
    if not isinstance(entry, dict):
        return None
    content = entry.get('content')
    return content.get('text') if isinstance(content, dict) and isinstance(content.get('text'), str) else None
def _tool_history_conflict(old, new):
    if old.get('kind') not in (None, '') and new.get('kind') != old['kind']:
        return True
    if 'swarm' in old:
        return (not isinstance(new.get('swarm'), dict)
                or any(new['swarm'].get(k) != v for k, v in old['swarm'].items()))
    if 'swarm' in new:
        return (not isinstance(new.get('swarm'), dict)
                or new.get('title') != 'swarm'
                or old.get('title') not in (None, '', 'swarm'))
    return False
def _history_diagnostic(reason_code, previous=(), current=(), *, index=None,
                        background_growth=False, call_site=None, interaction_seq=None, **extra):
    prev_agent = ''.join(_entry_text(e) or '' for e in previous if _safe_slot_type(e) == 'agent_message_chunk')
    curr_agent = ''.join(_entry_text(e) or '' for e in current if _safe_slot_type(e) == 'agent_message_chunk')
    prev_tools = [e.get('toolCallId') for e in previous if _safe_slot_type(e) == 'tool_call']
    curr_tools = [e.get('toolCallId') for e in current if _safe_slot_type(e) == 'tool_call']
    prev_users = [_entry_text(e) for e in previous if _safe_slot_type(e) == 'user_message_chunk']
    curr_users = [_entry_text(e) for e in current if _safe_slot_type(e) == 'user_message_chunk']
    diag = dict(
        reason_code=reason_code,
        call_site=call_site,
        interaction_seq=interaction_seq,
        previous_len=len(previous),
        current_len=len(current),
        background_growth=bool(background_growth),
        concat_agent_is_prefix=curr_agent.startswith(prev_agent),
        same_tool_id_prefix=(len(curr_tools) >= len(prev_tools) and curr_tools[:len(prev_tools)] == prev_tools),
        same_user_prefix=(len(curr_users) >= len(prev_users) and curr_users[:len(prev_users)] == prev_users),
    )
    if index is not None and 0 <= index < len(previous):
        old = previous[index]
        new = current[index] if index < len(current) else None
        old_type = _safe_slot_type(old)
        new_type = _safe_slot_type(new)
        both_tools = (old_type == new_type == 'tool_call')
        old_text = _entry_text(old) if old_type in {'agent_message_chunk', 'user_message_chunk'} else None
        new_text = _entry_text(new) if new_type in {'agent_message_chunk', 'user_message_chunk'} else None
        same_text_kind = (old_type == new_type and isinstance(old_text, str) and isinstance(new_text, str))
        diag.update(
            index=index,
            is_tail=(index == len(previous) - 1),
            old_type=old_type,
            new_type=new_type,
            prev_slot_type=_safe_slot_type(previous[index - 1]) if index > 0 else None,
            next_new_slot_type=_safe_slot_type(current[index + 1]) if new is not None and index + 1 < len(current) else None,
            same_tool_id=(old.get('toolCallId') == new.get('toolCallId')) if both_tools else None,
            old_status=_safe_tool_status(old),
            new_status=_safe_tool_status(new),
            old_has_kind=bool(old.get('kind')) if old_type == 'tool_call' else None,
            new_has_kind=bool(new.get('kind')) if new_type == 'tool_call' else None,
            same_kind=(old.get('kind') == new.get('kind')) if both_tools else None,
            same_swarm=(old.get('swarm') == new.get('swarm')) if both_tools else None,
            old_len=len(old_text) if isinstance(old_text, str) else None,
            new_len=len(new_text) if isinstance(new_text, str) else None,
            text_equal=(old_text == new_text) if same_text_kind else None,
            is_prefix=new_text.startswith(old_text) if same_text_kind else None,
            rstrip_is_prefix=new_text.startswith(old_text.rstrip('\r\n')) if same_text_kind else None,
        )
    diag.update(extra)
    return diag
def additions(previous, current, *, background_growth=False, call_site=None, interaction_seq=None):
    if len(current) < len(previous):
        raise ProtocolError('Native history shrank; reconciliation required',
            history_diagnostic=_history_diagnostic('history_shrank', previous, current,
                background_growth=background_growth, call_site=call_site, interaction_seq=interaction_seq))
    changed = []
    for index, old in enumerate(previous):
        new = current[index]
        if old == new:
            continue
        if old['sessionUpdate'] == new['sessionUpdate'] == 'tool_call' and old['toolCallId'] == new['toolCallId']:
            if _tool_history_conflict(old, new):
                raise ProtocolError('Native tool history changed; reconciliation required',
                    history_diagnostic=_history_diagnostic('tool_changed', previous, current, index=index,
                        background_growth=background_growth, call_site=call_site, interaction_seq=interaction_seq))
            if any(old.get(k) != new.get(k) for k in ('status', 'kind', 'swarm')):
                changed.append(new)
        elif (old['sessionUpdate'] == new['sessionUpdate']
              and ((old['sessionUpdate'] == 'agent_message_chunk' and background_growth)
                   or (index == len(previous)-1 and old['sessionUpdate'] in {'agent_message_chunk', 'user_message_chunk'}))
              and new['content']['text'].startswith(old['content']['text'])):
            changed.append(dict(sessionUpdate=new['sessionUpdate'], content=dict(type='text',
                text=new['content']['text'][len(old['content']['text']):])))
        else:
            raise ProtocolError('Native history prefix changed; reconciliation required',
                history_diagnostic=_history_diagnostic('prefix_changed', previous, current, index=index,
                    background_growth=background_growth, call_site=call_site, interaction_seq=interaction_seq))
    return changed+current[len(previous):]
def first_replay(published, replay, *, call_site=None, interaction_seq=None):
    """Live deltas and persisted replay have different chunk/tool metadata shapes."""
    tools = {e['toolCallId']: e for e in published if e['sessionUpdate'] == 'tool_call'}
    messages = [e['content']['text'] for e in published
                if e['sessionUpdate'] == 'agent_message_chunk' and e['content']['text']]
    message_index, message_offset = 0, 0
    fresh = []
    for entry in replay:
        if entry['sessionUpdate'] == 'tool_call' and entry['toolCallId'] in tools:
            old = tools[entry['toolCallId']]
            merged = dict(old, **entry)
            if any(merged.get(key) != old.get(key) for key in ('status', 'kind', 'swarm')):
                fresh.append(merged)
            continue
        if entry['sessionUpdate'] == 'agent_message_chunk':
            text = entry['content']['text']
            consumed = 0
            while consumed < len(text) and message_index < len(messages):
                old = messages[message_index]
                count = min(len(text)-consumed, len(old)-message_offset)
                if text[consumed:consumed+count] != old[message_offset:message_offset+count]:
                    raise ProtocolError('Native live message history changed; reconciliation required',
                        history_diagnostic=_history_diagnostic('live_message_changed', published, replay,
                            call_site=call_site, interaction_seq=interaction_seq,
                            message_index=message_index, message_offset=message_offset,
                            published_message_count=len(messages),
                            old_len=len(old), new_len=len(text), consumed=consumed, is_prefix=False))
                consumed += count
                message_offset += count
                if message_offset == len(old):
                    message_index += 1
                    message_offset = 0
            if consumed == len(text):
                continue
            entry = dict(sessionUpdate=entry['sessionUpdate'], content=dict(type='text', text=text[consumed:]))
        fresh.append(entry)
    if message_index != len(messages):
        raise ProtocolError('Native live message history changed; reconciliation required',
            history_diagnostic=_history_diagnostic('live_message_unconsumed', published, replay,
                call_site=call_site, interaction_seq=interaction_seq,
                message_index=message_index, message_offset=message_offset,
                published_message_count=len(messages)))
    return fresh
_TOOL_STATUS_RANK = {'pending': 0, 'in_progress': 1, 'completed': 2, 'failed': 2}
def _agent_chunks(entries):
    return [
        e for e in (entries or ())
        if e.get('sessionUpdate') == 'agent_message_chunk' and _entry_text(e)
    ]
def _text_len(entries):
    return sum(len(_entry_text(e) or '') for e in entries)
def _coalesce_message_slots(updates):
    """Merge consecutive agent_message_chunk entries without crossing tool or user boundaries."""
    slots = []
    prev_was_agent = False
    for entry in updates:
        kind = entry.get('sessionUpdate')
        if kind == 'agent_message_chunk':
            text = _entry_text(entry)
            if not text:
                continue
            if prev_was_agent and slots:
                slots[-1] = dict(
                    sessionUpdate='agent_message_chunk',
                    content=dict(type='text', text=slots[-1]['content']['text'] + text),
                )
            else:
                slots.append(dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=text)))
            prev_was_agent = True
        elif kind in {'tool_call', 'user_message_chunk'}:
            prev_was_agent = False
    return slots
def _prior_turn_tool_ids(store, task, *, baseline=None, predecessor_history=None):
    """Collect established prior-turn toolCallIds from baseline, predecessor replay, and read-only store events."""
    ids = set()
    for src in (baseline, predecessor_history):
        for entry in (src or ()):
            if entry.get('sessionUpdate') == 'tool_call' and entry.get('toolCallId'):
                ids.add(entry['toolCallId'])
    turn = task.get('turn', 1) if isinstance(task, dict) else 1
    task_id = task.get('id') if isinstance(task, dict) else None
    if turn > 1 and task_id and callable(getattr(store, 'events', None)):
        try:
            events = store.events(task_id, None)
        except (KeyError, TypeError, ValueError):
            events = ()
        for ev in (events or ()):
            if ev.get('turn', 0) < turn and ev.get('kind') == 'tool':
                tid = safe_tool_id((ev.get('text') or '').split(' ', 1)[0])
                if tid:
                    ids.add(tid)
    return ids
def _retry_pipe_tool_ids(retry_state, pending_drained=()):
    """Collect toolCallIds observed on physically pipe-drained d1/d2 streams."""
    ids = {
        e['toolCallId'] for e in (pending_drained or ())
        if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')
    }
    def _walk(state):
        if not isinstance(state, dict):
            return
        if state.get('prior') is not None:
            _walk(state['prior'])
        for key in ('d1_updates', 'd2_updates'):
            for entry in (state.get(key) or ()):
                if entry.get('sessionUpdate') == 'tool_call' and entry.get('toolCallId'):
                    ids.add(entry['toolCallId'])
    _walk(retry_state)
    return ids
def _coalesce_user_chunks(updates):
    """Coalesce adjacent user_message_chunk frames while preserving wire order of all other frames."""
    result = []
    for entry in (updates or ()):
        if entry.get('sessionUpdate') == 'user_message_chunk':
            text = _entry_text(entry) or ''
            if result and result[-1].get('sessionUpdate') == 'user_message_chunk':
                result[-1]['content']['text'] += text
            else:
                result.append(dict(sessionUpdate='user_message_chunk', content=dict(type='text', text=text)))
        else:
            result.append(entry)
    return result
def _attribute_attempt_updates(attempt_updates, *, resumed=False, baseline=None, prompt_text=None,
                               known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                               boundary_confirmed=None):
    """Attribute Attempt #1 session/load entries using current IDs, predecessor IDs, and clean corroboration."""
    items = _coalesce_user_chunks(attempt_updates)
    if not items:
        return dict(inflight_current=[], turn_replay=[], ambiguous_tools=[], validation_tools=[])
    if not (resumed or baseline):
        def _is_initial_user(entry):
            if entry.get('sessionUpdate') != 'user_message_chunk':
                return False
            utext = _entry_text(entry) or ''
            if not utext:
                return False
            if dialogue_texts is not None:
                if utext in dialogue_texts:
                    return False
            elif utext.startswith('CALLCLI_DIALOGUE '):
                return False
            return True
        first_user = next((i for i, e in enumerate(items) if _is_initial_user(e)), None)
        if first_user is None:
            inflight = []
            turn_replay = items
        else:
            inflight = items[:first_user]
            turn_replay = items[first_user:]
        validation_tools = [e for e in items if e.get('sessionUpdate') == 'tool_call']
        return dict(inflight_current=inflight, turn_replay=turn_replay, ambiguous_tools=[], validation_tools=validation_tools)

    current_ids = {tid for tid in (known_current_ids or ()) if tid}
    predecessor_ids = {tid for tid in (known_predecessor_ids or ()) if tid} - current_ids
    turn_replay = []
    prefix_end = len(items)
    first_user = next((i for i, e in enumerate(items) if e.get('sessionUpdate') == 'user_message_chunk'), None)
    saved_part = items[first_user:] if first_user is not None else []
    if saved_part and prompt_text and boundary_confirmed is not False:
        sliced = _slice_after_prompt_boundary(
            saved_part, prompt_text,
            dialogue_texts=dialogue_texts, predecessor_ids=predecessor_ids, current_ids=current_ids,
        )
        if sliced is not None:
            turn_replay = sliced[1]
            prefix_end = len(items) - len(turn_replay)

    prefix_items = items[:prefix_end]
    turn_user_indices = []
    for idx, entry in enumerate(prefix_items):
        if entry.get('sessionUpdate') != 'user_message_chunk':
            continue
        utext = _entry_text(entry) or ''
        if not utext:
            continue
        if dialogue_texts is not None:
            if utext in dialogue_texts:
                continue
        elif utext.startswith('CALLCLI_DIALOGUE '):
            continue
        turn_user_indices.append(idx)

    if turn_replay and turn_user_indices:
        prior_user_start, prior_user_end = turn_user_indices[0], len(prefix_items)
    elif len(turn_user_indices) >= 2:
        prior_user_start, prior_user_end = turn_user_indices[0], turn_user_indices[-1]
    else:
        prior_user_start = prior_user_end = None

    inflight_current = []
    ambiguous_tools = []
    validation_tools = []
    for idx, entry in enumerate(prefix_items):
        if entry.get('sessionUpdate') != 'tool_call':
            continue
        tid = entry.get('toolCallId')
        if tid and tid in current_ids:
            inflight_current.append(entry)
            validation_tools.append(entry)
        elif tid and tid in predecessor_ids:
            continue
        elif prior_user_start is not None and prior_user_start <= idx < prior_user_end:
            continue
        else:
            ambiguous_tools.append(entry)
            validation_tools.append(entry)

    for entry in turn_replay:
        if entry.get('sessionUpdate') == 'tool_call':
            validation_tools.append(entry)

    return dict(
        inflight_current=inflight_current,
        turn_replay=turn_replay,
        ambiguous_tools=ambiguous_tools,
        validation_tools=validation_tools,
    )
def _collect_reconcile_tools(drained, retry_state=None, *, resumed=False, baseline=None, prompt_text=None,
                             known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                             boundary_confirmed=None):
    """Collect live pipe-drained and current/ambiguous retry tool frames in wire order without historical replay."""
    if retry_state is None:
        return [e for e in (drained or ()) if e.get('sessionUpdate') == 'tool_call']
    effective_current_ids = set(known_current_ids or ()) | _retry_pipe_tool_ids(retry_state, drained)
    out = []
    def _walk(state):
        if not isinstance(state, dict):
            return
        if state.get('prior') is not None:
            _walk(state['prior'])
        for entry in (state.get('d1_updates') or ()):
            if entry.get('sessionUpdate') == 'tool_call':
                out.append(entry)
        attr = _attribute_attempt_updates(
            state.get('attempt_updates'),
            resumed=resumed, baseline=baseline, prompt_text=prompt_text,
            known_current_ids=effective_current_ids, known_predecessor_ids=known_predecessor_ids,
            dialogue_texts=dialogue_texts, boundary_confirmed=boundary_confirmed,
        )
        for entry in attr['validation_tools']:
            out.append(dict(entry, _retry_create=(entry.get('tool_event') == 'tool_call')))
        for entry in (state.get('d2_updates') or ()):
            if entry.get('sessionUpdate') == 'tool_call':
                out.append(entry)
    _walk(retry_state)
    return out
def _reconcile_drained_tools(drained, history, *, call_site='drain_reconcile', interaction_seq=0):
    """Validate raw drained and retry tool frames in wire order without collapsing via snapshot()."""
    history_tools = {e['toolCallId']: e for e in history if e.get('sessionUpdate') == 'tool_call'}
    seen_tools = {}
    for entry in drained:
        if entry.get('sessionUpdate') != 'tool_call':
            continue
        tid = entry.get('toolCallId')
        if not tid:
            raise ProtocolError('Tool history omitted identity')
        clean = {k: v for k, v in entry.items() if k != '_retry_create'}
        persisted = history_tools.get(tid)
        if persisted is None:
            raise ProtocolError(
                'Native tool history changed; reconciliation required',
                history_diagnostic=_history_diagnostic(
                    'drained_tool_missing', [clean], (), index=0,
                    background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                ),
            )
        if ('swarm' not in clean and clean.get('title') in (None, '', 'swarm')
                and 'swarm' in persisted and isinstance(clean.get('swarm_update'), dict)):
            checked = dict(clean, swarm=clean['swarm_update'])
        else:
            checked = clean
        if _tool_history_conflict(checked, persisted):
            raise ProtocolError(
                'Native tool history changed; reconciliation required',
                history_diagnostic=_history_diagnostic(
                    'drained_tool_conflict', [checked], [persisted], index=0,
                    background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                ),
            )
        d_status = _safe_tool_status(checked)
        h_status = _safe_tool_status(persisted)
        if d_status is not None:
            prev_checked, prev_status = seen_tools.get(tid, (None, None))
            if prev_status is not None:
                if entry.get('_retry_create'):
                    regressed = (
                        prev_status in {'completed', 'failed'}
                        and d_status in {'completed', 'failed'}
                        and d_status != prev_status
                    )
                else:
                    regressed = (
                        _TOOL_STATUS_RANK[d_status] < _TOOL_STATUS_RANK[prev_status]
                        or (prev_status in {'completed', 'failed'} and d_status != prev_status)
                    )
                if regressed:
                    raise ProtocolError(
                        'Native tool history changed; reconciliation required',
                        history_diagnostic=_history_diagnostic(
                            'drained_tool_status_regressed', [prev_checked], [checked], index=0,
                            background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                        ),
                    )
            if (h_status is None
                    or _TOOL_STATUS_RANK[h_status] < _TOOL_STATUS_RANK[d_status]
                    or (d_status in {'completed', 'failed'} and h_status != d_status)):
                raise ProtocolError(
                    'Native tool history changed; reconciliation required',
                    history_diagnostic=_history_diagnostic(
                        'drained_tool_status_regressed', [checked], [persisted], index=0,
                        background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                    ),
                )
            if prev_status is None or _TOOL_STATUS_RANK[d_status] >= _TOOL_STATUS_RANK[prev_status]:
                seen_tools[tid] = (checked, d_status)
def _reconcile_non_tail_slots(rem_slots, history_msgs, persisted_prior_slots, unpersisted_prior_msgs,
                              *, call_site, interaction_seq):
    """Verify non-tail slot growth against persisted prior slots and return trailing unconsumed text."""
    if not persisted_prior_slots:
        return None
    if len(rem_slots) < len(persisted_prior_slots) or len(history_msgs) < len(rem_slots):
        return None
    for idx, p_slot in enumerate(persisted_prior_slots):
        if not rem_slots[idx]['content']['text'].startswith(p_slot['content']['text']):
            return None
    if unpersisted_prior_msgs:
        try:
            first_replay(
                unpersisted_prior_msgs,
                rem_slots[len(persisted_prior_slots):],
                call_site=call_site,
                interaction_seq=interaction_seq,
            )
        except ProtocolError:
            return None
    rem_after_slots = []
    for idx, r_slot in enumerate(rem_slots):
        r_text = r_slot['content']['text']
        h_text = history_msgs[idx]['content']['text']
        allow_growth = idx < len(persisted_prior_slots) or idx == len(rem_slots) - 1
        if allow_growth:
            if not h_text.startswith(r_text):
                return None
            delta = h_text[len(r_text):]
            if delta:
                rem_after_slots.append(
                    dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=delta))
                )
        elif h_text != r_text:
            return None
    rem_after_slots.extend(history_msgs[len(rem_slots):])
    return rem_after_slots
def _reconcile_retry_messages(retry_state, history_msgs, reconciled_msgs, prior_messages,
                              persisted_prior_slots, *, call_site, interaction_seq):
    """Reconcile D1 -> Attempt #1 -> D2 message streams fail-closed without guessing by user chunks."""
    if retry_state.get('prior') is not None:
        rem_base = _reconcile_retry_messages(
            retry_state['prior'], history_msgs, reconciled_msgs,
            prior_messages, persisted_prior_slots,
            call_site=call_site, interaction_seq=interaction_seq,
        )
    else:
        rem_base = reconciled_msgs

    d1_msgs = _agent_chunks(retry_state.get('d1_updates'))
    rem_after_d1 = (
        first_replay(d1_msgs, rem_base, call_site=call_site, interaction_seq=interaction_seq)
        if d1_msgs else rem_base
    )

    attempt_updates = retry_state.get('attempt_updates') or ()
    msg_indices = [
        i for i, e in enumerate(attempt_updates)
        if e.get('sessionUpdate') == 'agent_message_chunk' and _entry_text(e)
    ]
    if not msg_indices:
        rem_for_d2 = rem_after_d1
    else:
        attempt_msgs = [attempt_updates[i] for i in msg_indices]
        unpersisted_prior = prior_messages[len(persisted_prior_slots):]
        rem_for_d2 = None
        last_exc = None
        for split in range(len(attempt_msgs) + 1):
            pre_msgs = attempt_msgs[:split]
            if pre_msgs:
                try:
                    rem_after_pre = first_replay(
                        pre_msgs, rem_after_d1, call_site=call_site, interaction_seq=interaction_seq,
                    )
                except ProtocolError as exc:
                    last_exc = exc
                    continue
            else:
                rem_after_pre = rem_after_d1

            if split == len(attempt_msgs):
                rem_for_d2 = rem_after_pre
                break

            found = False
            for end in range(len(attempt_msgs), split, -1):
                saved_part = attempt_msgs[split:end]
                post_msgs = attempt_msgs[end:]
                rem_after_saved = None
                try:
                    if prior_messages:
                        first_replay(
                            prior_messages, saved_part,
                            call_site=call_site, interaction_seq=interaction_seq,
                        )
                    rem_after_r = first_replay(
                        saved_part, history_msgs,
                        call_site=call_site, interaction_seq=interaction_seq,
                    )
                    rem_after_saved = (
                        rem_after_pre
                        if _text_len(rem_after_pre) <= _text_len(rem_after_r)
                        else rem_after_r
                    )
                except ProtocolError as exc:
                    last_exc = exc
                    slice_start = msg_indices[split]
                    slice_stop = msg_indices[end - 1] + 1
                    rem_slots = _coalesce_message_slots(attempt_updates[slice_start:slice_stop])
                    rem_after_slots = _reconcile_non_tail_slots(
                        rem_slots, history_msgs, persisted_prior_slots, unpersisted_prior,
                        call_site=call_site, interaction_seq=interaction_seq,
                    )
                    if rem_after_slots is not None:
                        rem_after_saved = (
                            rem_after_pre
                            if _text_len(rem_after_pre) <= _text_len(rem_after_slots)
                            else rem_after_slots
                        )

                if rem_after_saved is None:
                    continue

                if post_msgs:
                    try:
                        rem_for_d2 = first_replay(
                            post_msgs, rem_after_saved,
                            call_site=call_site, interaction_seq=interaction_seq,
                        )
                    except ProtocolError as exc:
                        last_exc = exc
                        continue
                else:
                    rem_for_d2 = rem_after_saved
                found = True
                break
            if found:
                break

        if rem_for_d2 is None:
            raise last_exc

    d2_msgs = _agent_chunks(retry_state.get('d2_updates'))
    if d2_msgs:
        return first_replay(d2_msgs, rem_for_d2, call_site=call_site, interaction_seq=interaction_seq)
    return rem_for_d2
def _reconcile_drained(drained, history, fresh, recovered, *, retry_state=None, prior_messages=(),
                       persisted_prior_slots=(), call_site='drain_reconcile', interaction_seq=0,
                       resumed=False, baseline=None, prompt_text=None,
                       known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                       boundary_confirmed=None):
    if not drained and retry_state is None:
        return
    tool_entries = _collect_reconcile_tools(
        drained, retry_state,
        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
        known_current_ids=known_current_ids, known_predecessor_ids=known_predecessor_ids,
        dialogue_texts=dialogue_texts, boundary_confirmed=boundary_confirmed,
    )
    _reconcile_drained_tools(tool_entries, history, call_site=call_site, interaction_seq=interaction_seq)
    recovered_msgs = [
        dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=suffix))
        for _, suffix, _ in recovered if suffix
    ]
    reconciled_msgs = recovered_msgs + _agent_chunks(fresh)
    if retry_state is None:
        drained_msgs = _coalesce_message_slots(
            [e for e in drained if e.get('sessionUpdate') != 'user_message_chunk']
        )
        if drained_msgs:
            first_replay(drained_msgs, reconciled_msgs, call_site=call_site, interaction_seq=interaction_seq)
        return
    history_msgs = _agent_chunks(history)
    _reconcile_retry_messages(
        retry_state, history_msgs, reconciled_msgs,
        list(prior_messages), list(persisted_prior_slots),
        call_site=call_site, interaction_seq=interaction_seq,
    )
def dialogue_body(task, entry):
    payload = dict(task=task['id'], turn=task['turn'],
        interaction_seq=entry['interaction_seq'], command_id=entry['command_id'],
        question_id=entry.get('question_id'), question=entry.get('question'))
    if entry.get('question_ids') is not None:
        payload['question_ids'] = entry['question_ids']
        payload['questions'] = entry.get('questions')
    if entry.get('blocker_interaction_seq') is not None:
        payload['blocker_interaction_seq'] = entry['blocker_interaction_seq']
    header = 'CALLCLI_DIALOGUE '+json.dumps(payload)
    return header+' Continue the same native session; answer the request and remaining questions.\n\n'+entry['prompt']
def history_sections(history, task, commands):
    """Partition only at exact returned inputs, not model-authored labels."""
    boundaries = {dialogue_body(task, c): c['interaction_seq'] for c in commands.values()
        if c.get('kind') == 'dialogue' and c.get('turn') == task['turn'] and c.get('status') == 'returned'}
    sections, interaction = {0: []}, 0
    for entry in history:
        if entry['sessionUpdate'] == 'user_message_chunk':
            next_interaction = boundaries.get(entry['content']['text'])
            if next_interaction is not None:
                if next_interaction <= interaction:
                    raise ProtocolError('Native dialogue history reordered; reconciliation required',
                        history_diagnostic=_history_diagnostic('dialogue_reordered', (), history,
                            call_site='history_sections', interaction_seq=next_interaction))
                interaction = next_interaction
                sections[interaction] = []
        sections[interaction].append(entry)
    return sections
def pending_question(decoder):
    line = decoder.pending.lstrip()
    marker = 'CALLCLI_QUESTION '
    return bool(line) and (line.startswith(marker.rstrip()) or marker.startswith(line))
_DEGRADABLE_HISTORY_REASONS = {
    'prefix_changed',
    'history_shrank',
    'dialogue_missing',
    'dialogue_boundary_missing',
    'dialogue_reordered',
    'live_message_changed',
    'live_message_unconsumed',
    'resumed_boundary_missing',
}
def _iter_retry_streams(retry_state, *, resumed=False, baseline=None, prompt_text=None,
                        known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                        boundary_confirmed=None):
    if not isinstance(retry_state, dict):
        return
    effective_current_ids = set(known_current_ids or ()) | _retry_pipe_tool_ids(retry_state)
    def _walk(state):
        if not isinstance(state, dict):
            return
        if state.get('prior') is not None:
            yield from _walk(state['prior'])
        if state.get('d1_updates'):
            yield state['d1_updates']
        if state.get('attempt_updates'):
            attr = _attribute_attempt_updates(
                state['attempt_updates'],
                resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                known_current_ids=effective_current_ids, known_predecessor_ids=known_predecessor_ids,
                dialogue_texts=dialogue_texts, boundary_confirmed=boundary_confirmed,
            )
            if attr['inflight_current']:
                yield attr['inflight_current']
            if attr['turn_replay']:
                yield attr['turn_replay']
        if state.get('d2_updates'):
            yield state['d2_updates']
    yield from _walk(retry_state)
def _has_completed_fatal_line(updates, *, require_terminated=False):
    pending_line = ''
    for entry in (updates or ()):
        kind = entry.get('sessionUpdate')
        if kind == 'agent_message_chunk':
            chunk = _entry_text(entry) or ''
            if not chunk:
                continue
            parts = (pending_line + chunk).split('\n')
            for seg in parts[:-1]:
                if seg.strip() == _AGY_FATAL_CONST:
                    return True
            pending_line = parts[-1][-64000:]
        elif kind in {'tool_call', 'user_message_chunk'}:
            if pending_line.strip() == _AGY_FATAL_CONST:
                return True
            pending_line = ''
    if not require_terminated and pending_line.strip() == _AGY_FATAL_CONST:
        return True
    return False
def _updates_have_fatal(updates, fatal_fn=None, *, require_terminated=False):
    if _has_completed_fatal_line(updates, require_terminated=require_terminated):
        return True
    if fatal_fn is not None and not require_terminated:
        text = ''.join(_entry_text(e) or '' for e in (updates or ()) if e.get('sessionUpdate') == 'agent_message_chunk')
        return bool(text) and fatal_fn(text)
    return False
def _has_attributed_load_fatal(owner, turn_history, *, fatal_fn, resumed=False, baseline=None, prompt_text=None,
                               known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                               boundary_confirmed=True, extra_streams=()):
    """Shared fatal attribution across foreground/pipe guards, retry streams, and validated current turn replay."""
    if getattr(owner, 'fatal_observed', False):
        return True
    if _updates_have_fatal(getattr(owner, 'pending_drained', ()), fatal_fn, require_terminated=True):
        return True
    retry_state = getattr(owner, 'pending_retry_state', None)
    if retry_state is not None:
        for stream in _iter_retry_streams(
            retry_state,
            resumed=resumed,
            baseline=baseline,
            prompt_text=prompt_text,
            known_current_ids=known_current_ids,
            known_predecessor_ids=known_predecessor_ids,
            dialogue_texts=dialogue_texts,
            boundary_confirmed=boundary_confirmed,
        ):
            if _updates_have_fatal(stream, fatal_fn):
                return True
    if turn_history is not None and _updates_have_fatal(turn_history, fatal_fn):
        return True
    for stream in (extra_streams or ()):
        if _updates_have_fatal(stream, fatal_fn):
            return True
    return False
def _salvage_wire_signals(updates):
    """Extract complete stage/question/skill/answer events from wire frames; never flush partial questions."""
    dec = EventDecoder()
    signals = []
    for entry in (updates or ()):
        kind = entry.get('sessionUpdate')
        if kind in {'tool_call', 'user_message_chunk'}:
            if dec.pending and not pending_question(dec):
                for ev_kind, ev_text in dec.finish():
                    if ev_kind in SUBSTANTIVE_EVENT_KINDS:
                        signals.append((ev_kind, ev_text))
            else:
                dec.pending = ''
                dec.pending_overflow = False
            continue
        if kind != 'agent_message_chunk':
            continue
        chunk = _entry_text(entry) or ''
        if not chunk:
            continue
        parts = chunk.split('\n')
        for idx, part in enumerate(parts):
            ended = idx < len(parts) - 1
            remaining = 64000 - len(dec.pending)
            dec.pending += part[:remaining]
            dec.pending_overflow |= len(part) > remaining
            if ended:
                for ev_kind, ev_text in dec.finish():
                    if ev_kind in SUBSTANTIVE_EVENT_KINDS:
                        signals.append((ev_kind, ev_text))
    return signals
def _iter_salvage_slices(retry_state, pending_drained, *, current_interaction, baseline=None,
                         prompt_text=None, task=None, commands=None, pre_dialogue_history=None, resumed=False,
                         known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                         boundary_confirmed=None, section_splitter=None):
    effective_current_ids = set(known_current_ids or ()) | _retry_pipe_tool_ids(retry_state, pending_drained)
    def _walk_retry(r_state):
        if not isinstance(r_state, dict):
            return
        if r_state.get('prior') is not None:
            yield from _walk_retry(r_state['prior'])
        if r_state.get('d1_updates'):
            yield current_interaction, r_state['d1_updates'], True
        att = r_state.get('attempt_updates')
        if att:
            attr = _attribute_attempt_updates(
                att,
                resumed=resumed, baseline=baseline, prompt_text=prompt_text,
                known_current_ids=effective_current_ids, known_predecessor_ids=known_predecessor_ids,
                dialogue_texts=dialogue_texts, boundary_confirmed=boundary_confirmed,
            )
            inflight = attr['inflight_current']
            turn_part = attr['turn_replay']
            if inflight:
                yield current_interaction, inflight, True
            if turn_part:
                if section_splitter is not None:
                    att_secs = section_splitter(turn_part)
                elif task is not None and commands is not None:
                    try:
                        att_secs = history_sections(turn_part, task, commands)
                    except ProtocolError:
                        att_secs = {current_interaction: turn_part}
                else:
                    att_secs = {current_interaction: turn_part}
                if current_interaction > 0 and current_interaction not in att_secs and att_secs:
                    m_seq = max(att_secs)
                    pre_p, post_p = _extract_post_dialogue_entries(att_secs[m_seq], pre_dialogue_history or ())
                    att_secs[m_seq] = pre_p
                    att_secs[current_interaction] = post_p
                for a_seq, a_sec in sorted(att_secs.items()):
                    if a_sec:
                        yield a_seq, a_sec, False
        if r_state.get('d2_updates'):
            yield current_interaction, r_state['d2_updates'], True
    yield from _walk_retry(retry_state)
    if pending_drained and retry_state is None:
        yield current_interaction, pending_drained, True
def _check_degraded_drained_tools(drained, history, *, call_site='drain_reconcile', interaction_seq=0,
                                  retry_state=None, resumed=False, baseline=None, prompt_text=None,
                                  known_current_ids=(), known_predecessor_ids=(), dialogue_texts=None,
                                  boundary_confirmed=None):
    """Enforce tool conflict, status regression, and vanished failed-tool safety even under compacted history."""
    history_tools = {e['toolCallId']: e for e in history if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')}
    seen_tools = {}
    tool_entries = _collect_reconcile_tools(
        drained, retry_state,
        resumed=resumed, baseline=baseline, prompt_text=prompt_text,
        known_current_ids=known_current_ids, known_predecessor_ids=known_predecessor_ids,
        dialogue_texts=dialogue_texts, boundary_confirmed=boundary_confirmed,
    )
    for entry in tool_entries:
        if entry.get('sessionUpdate') != 'tool_call':
            continue
        tid = entry.get('toolCallId')
        if not tid:
            raise ProtocolError('Tool history omitted identity')
        clean = {k: v for k, v in entry.items() if k != '_retry_create'}
        d_status = _safe_tool_status(clean)
        if d_status is not None:
            prev_checked, prev_status = seen_tools.get(tid, (None, None))
            if prev_status is not None:
                if entry.get('_retry_create'):
                    regressed = (
                        prev_status in {'completed', 'failed'}
                        and d_status in {'completed', 'failed'}
                        and d_status != prev_status
                    )
                else:
                    regressed = (
                        _TOOL_STATUS_RANK[d_status] < _TOOL_STATUS_RANK[prev_status]
                        or (prev_status in {'completed', 'failed'} and d_status != prev_status)
                    )
                if regressed:
                    raise ProtocolError(
                        'Native tool history changed; reconciliation required',
                        history_diagnostic=_history_diagnostic(
                            'drained_tool_status_regressed', [prev_checked], [clean], index=0,
                            background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                        ),
                    )
            if prev_status is None or _TOOL_STATUS_RANK[d_status] >= _TOOL_STATUS_RANK[prev_status]:
                seen_tools[tid] = (clean, d_status)
        persisted = history_tools.get(tid)
        if persisted is None:
            if d_status == 'failed':
                raise ProtocolError(
                    'Native tool history changed; reconciliation required',
                    history_diagnostic=_history_diagnostic(
                        'drained_tool_missing', [clean], (), index=0,
                        background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                    ),
                )
            continue
        if ('swarm' not in clean and clean.get('title') in (None, '', 'swarm')
                and 'swarm' in persisted and isinstance(clean.get('swarm_update'), dict)):
            checked = dict(clean, swarm=clean['swarm_update'])
        else:
            checked = clean
        if _tool_history_conflict(checked, persisted):
            raise ProtocolError(
                'Native tool history changed; reconciliation required',
                history_diagnostic=_history_diagnostic(
                    'drained_tool_conflict', [checked], [persisted], index=0,
                    background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                ),
            )
        h_status = _safe_tool_status(persisted)
        if d_status is not None and (
            h_status is None
            or _TOOL_STATUS_RANK[h_status] < _TOOL_STATUS_RANK[d_status]
            or (d_status in {'completed', 'failed'} and h_status != d_status)
        ):
            raise ProtocolError(
                'Native tool history changed; reconciliation required',
                history_diagnostic=_history_diagnostic(
                    'drained_tool_status_regressed', [checked], [persisted], index=0,
                    background_growth=True, call_site=call_site, interaction_seq=interaction_seq,
                ),
            )
def _extract_post_dialogue_entries(entries, pre_history):
    """Split compacted/merged entries into (pre_dialogue_prefix, post_dialogue_suffix) without resurrecting old text."""
    if not entries:
        return [], []
    pre_tools = {
        e.get('toolCallId') for e in (pre_history or ())
        if e.get('sessionUpdate') == 'tool_call' and e.get('toolCallId')
    }
    pre_agent_texts = [
        _entry_text(e) for e in (pre_history or ())
        if e.get('sessionUpdate') == 'agent_message_chunk' and _entry_text(e)
    ]
    pre_part = []
    pending_users = []
    idx = 0
    agent_cursor = 0
    while idx < len(entries):
        entry = entries[idx]
        kind = entry.get('sessionUpdate')
        if kind == 'user_message_chunk':
            if idx == 0 and not pre_part and not pending_users:
                pre_part.append(entry)
            else:
                pending_users.append(entry)
            idx += 1
            continue
        if kind == 'tool_call' and entry.get('toolCallId') in pre_tools:
            if pending_users:
                pre_part.extend(pending_users)
                pending_users.clear()
            pre_part.append(entry)
            idx += 1
            continue
        if kind == 'agent_message_chunk' and agent_cursor < len(pre_agent_texts):
            rem = _entry_text(entry) or ''
            cur = agent_cursor
            matched_chunks = []
            while rem and cur < len(pre_agent_texts):
                exact_j = next((j for j in range(cur, len(pre_agent_texts)) if rem == pre_agent_texts[j]), None)
                if exact_j is not None:
                    matched_chunks.append(dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=rem)))
                    cur = exact_j + 1
                    rem = ''
                    break
                prefix_j = next((j for j in range(cur, len(pre_agent_texts)) if rem.startswith(pre_agent_texts[j])), None)
                if prefix_j is None:
                    break
                ptext = pre_agent_texts[prefix_j]
                matched_chunks.append(dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=ptext)))
                rem = rem[len(ptext):]
                cur = prefix_j + 1
            if matched_chunks:
                if pending_users:
                    pre_part.extend(pending_users)
                    pending_users.clear()
                if not rem:
                    if len(matched_chunks) == 1:
                        pre_part.append(entry)
                    else:
                        pre_part.extend(matched_chunks)
                    agent_cursor = cur
                    idx += 1
                    continue
                pre_part.extend(matched_chunks)
                post_part = [dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=rem))]
                post_part.extend(entries[idx + 1:])
                return pre_part, post_part
        break
    return pre_part, list(pending_users) + list(entries[idx:])
def _slice_after_prompt_boundary(history, prompt_text, *, dialogue_texts=None, predecessor_ids=(), current_ids=()):
    if not prompt_text:
        return None
    history = _coalesce_user_chunks(history)
    pred_only = set(predecessor_ids or ()) - set(current_ids or ())
    for i in range(len(history) - 1, -1, -1):
        e = history[i]
        if e.get('sessionUpdate') != 'user_message_chunk':
            continue
        utext = e.get('content', {}).get('text', '')
        if not isinstance(utext, str) or not utext:
            continue
        if dialogue_texts is not None:
            if utext in dialogue_texts:
                continue
        elif utext.startswith('CALLCLI_DIALOGUE '):
            continue
        if utext == prompt_text or utext.endswith(prompt_text):
            if pred_only and any(
                item.get('sessionUpdate') == 'tool_call' and item.get('toolCallId') in pred_only
                for item in history[i + 1:]
            ):
                return None
            prefix = utext[:-len(prompt_text)] if utext != prompt_text else ''
            base = list(history[:i])
            if prefix:
                base.append(dict(sessionUpdate='user_message_chunk', content=dict(type='text', text=prefix)))
            return base, list(history[i:])
        return None
    return None
