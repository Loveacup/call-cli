"""Privacy-safe projection of coordination commands and their observable effects."""
from collections import defaultdict
import json
import math

try:
    from .events import EDIT_TOOL_KINDS, is_progress_stage, parse_tool_event
except ImportError:
    from events import EDIT_TOOL_KINDS, is_progress_stage, parse_tool_event


COORDINATION_EFFECTS = frozenset({
    'question_answered', 'shifted_to_progress', 'no_observable_shift', 'late_tail_note', 'unsent',
})
_TIMESTAMPS = (
    'accepted_at', 'claimed_at', 'send_started_at', 'returned_at', 'cancelled_at',
    'withdrawn_at', 'superseded_at', 'queued_at', 'target_started_at', 'target_completed_at',
    'target_cancelled_at', 'target_unknown_at',
)
_STARTED_TARGET = {'target_started', 'target_completed'}
_CLEAN_STATES = {'completed', 'waiting_reply'}


def coordination_commands(task):
    for cid, command in task.get('commands', {}).items():
        kind = command.get('kind')
        if kind == 'dialogue' or (kind is None and 'source_turn' in command):
            yield cid, command


def is_free_form_dialogue(command):
    return (command.get('kind') == 'dialogue' and not command.get('question_id')
            and not command.get('question_ids') and command.get('blocker_interaction_seq') is None)


def _timestamp(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _latency(accepted, observed):
    if accepted is not None and observed is not None:
        return max(0.0, observed - accepted)
    return None


def _post_evidence(events):
    has_tool = has_answer = edited = stage = False
    calls = {}
    for event in events:
        kind = event['kind']
        if kind == 'tool':
            has_tool = True
            tool = parse_tool_event(event.get('text', ''))
            tool_kind, status, tool_id = tool['kind'] or tool['name'], tool['status'], tool['tool_id']
            if tool_id:
                prev_kind, prev_status = calls.get(tool_id, ('', ''))
                calls[tool_id] = (tool_kind or prev_kind, status or prev_status)
            elif tool_kind in EDIT_TOOL_KINDS and status == 'completed':
                edited = True
        elif kind == 'answer':
            has_answer |= bool(event.get('text', '').strip())
        elif is_progress_stage(event):
            stage = True
    progress = stage or edited or any(
        kind in EDIT_TOOL_KINDS and status == 'completed' for kind, status in calls.values()
    )
    return progress, has_tool, has_answer


def _clean_end(task, settlements, turn):
    event = settlements.get(turn)
    if event is not None and event['kind'] not in _CLEAN_STATES:
        return False
    if event is not None and 'clean_end_turn' in event:
        return event['clean_end_turn'] is True
    return (turn == task.get('turn') and task['state'] in _CLEAN_STATES
            and task.get('exit_code') == 0 and task.get('stop_reason') == 'end_turn')


def build_coordination_ledger(task, events):
    """Classify only recorded evidence; never derive command timestamps from events."""
    commands = dict(coordination_commands(task))
    evidence_turns = set()
    latest_claim = {}
    effects_by_turn = defaultdict(list)
    settlements = {}
    for command in commands.values():
        if command.get('kind') == 'dialogue' and (
            command.get('claimed_at') is not None
            or command['status'] in {'claimed', 'send_started', 'returned', 'cancelled', 'unknown'}
        ):
            turn, seq = command.get('turn'), command.get('interaction_seq', 0)
            latest_claim[turn] = max(latest_claim.get(turn, 0), seq)
        if command.get('kind') == 'dialogue':
            if command['status'] == 'returned' and not (command.get('question_id') or command.get('question_ids')):
                evidence_turns.add(command.get('turn'))
        elif command['status'] in _STARTED_TARGET:
            evidence_turns.update((command.get('source_turn'), command.get('target_turn')))
    if evidence_turns:
        for event in events:
            turn, kind = event.get('turn'), event['kind']
            if turn not in evidence_turns:
                continue
            if kind in {'tool', 'stage', 'answer'}:
                effects_by_turn[turn].append(event)
            elif event.get('token') == f'{turn}:settled':
                settlements[turn] = event

    ledger = {}
    for cid, command in commands.items():
        status = command['status']
        dialogue = command.get('kind') == 'dialogue'
        delivered = status == 'returned' if dialogue else status in _STARTED_TARGET
        claim = 'claimed_at' if dialogue else 'target_started_at'
        delivery = 'returned_at' if dialogue else 'target_completed_at'
        entry = dict(
            command_id=cid, kind='dialogue' if dialogue else 'intervene',
            status=status, delivered=delivered, effect='unsent',
        )
        for key in ('turn', 'source_turn', 'target_turn', 'interaction_seq', 'superseded_by'):
            if key in command:
                entry[key] = command[key]
        for key in _TIMESTAMPS:
            if key == 'accepted_at' or key in command:
                entry[key] = _timestamp(command.get(key))
        entry['claim_latency_s'] = _latency(entry['accepted_at'], entry.get(claim))
        entry['delivery_latency_s'] = _latency(entry['accepted_at'], entry.get(delivery)) if delivered else None
        ledger[cid] = entry
        if not delivered:
            continue
        if dialogue and (command.get('question_id') or command.get('question_ids')):
            entry['effect'] = 'question_answered'
            continue

        turn = command.get('turn' if dialogue else 'target_turn')
        seq = command.get('interaction_seq', 0)
        observed = effects_by_turn.get(turn, ())
        if dialogue:
            post = (ev for ev in observed if ev.get('interaction_seq', 0) == seq)
            prior = (ev for ev in observed if ev.get('interaction_seq', 0) < seq)
            last = latest_claim.get(turn) == seq
        else:
            source_turn = command.get('source_turn')
            # A later same-turn dialogue has its own evidence, not the target prompt's.
            post = (ev for ev in observed if ev.get('interaction_seq', 0) == 0)
            prior = effects_by_turn.get(source_turn, ()) if source_turn != turn else ()
            last = status == 'target_completed' and turn not in latest_claim
        progress, has_tool, has_answer = _post_evidence(post)
        if progress:
            entry['effect'] = 'shifted_to_progress'
        elif (not has_tool and has_answer and last and _clean_end(task, settlements, turn)
              and any(ev['kind'] == 'tool' or is_progress_stage(ev) for ev in prior)):
            entry['effect'] = 'late_tail_note'
        else:
            entry['effect'] = 'no_observable_shift'
    return ledger


def _stored_events(db, task_id):
    for row in db.execute('SELECT data FROM events WHERE task=? ORDER BY rowid', (task_id,)):
        yield json.loads(row[0])


def refresh_coordination_ledger(db, task, *, seal=False):
    projection = build_coordination_ledger(task, _stored_events(db, task['id']))
    if projection or seal or 'coordination_ledger' in task:
        task['coordination_ledger'] = projection
