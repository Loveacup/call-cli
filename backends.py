"""Backend seam: start fields, execution/public events, and session control.

Adapters run under a single claimed turn. They emit only normalized public
events and return a settlement; ownership, turns and reservations stay shared.
A backend need not use ACPX. Register it here and ship its module with the runner.
"""
from __future__ import annotations
import re

try:
    from .backend_contract import ModelSelectionError, TurnResult
except ImportError:
    from backend_contract import ModelSelectionError, TurnResult

# AGY execution modes; the routing branch and the redaction whitelist share this set.
AGY_MODES = frozenset({'single', 'swarm', 'teamwork', 'dynamic'})
try:
    from .acpx_backend import AcpxBackend
    from .agy import AgyBackend
except ImportError:
    from acpx_backend import AcpxBackend
    from agy import AgyBackend


BACKENDS = {name: AcpxBackend() for name in ('omp', 'codex', 'pi', 'kiro')}
BACKENDS['agy'] = AgyBackend()
EXPLICIT_BACKENDS = frozenset({'acpx', 'oar'})
_AGY_ALIASES = {
    'oc': 'gemini-pro-orchestrator',
    'oa': 'gemini-pro-orchestrator-argon',
    '4c': 'gemini-4-carbon',
    # AGY no longer advertises a `gemini-4-argon`; argon survives only as the
    # orchestrator tier. Keeping the old name here makes `g4a` fail at session
    # creation with "did not advertise that model", so point it at the model that
    # actually exists under the same variant name.
    '4a': 'gemini-pro-orchestrator-argon',
    '4h': 'gemini-4-hydrogen',
    'on': 'gemini-pro-orchestrator-neon',
    '4n': 'gemini-4-neon',
    **{'g4' + k: v for k, v in zip('cahn', ('gemini-4-carbon', 'gemini-pro-orchestrator-argon',
                                            'gemini-4-hydrogen', 'gemini-4-neon'))},
}
_AGY_BAD_SHORTHAND_RE = re.compile(
    r'(?:o[can]|g?4[cahn])[st]*(?:[ ,_:/+\-]*(?:o[can]|g?4[cahn])[st]*)*(?: +[st]+)?(?:-(?:low|medium|high|xhigh))?',
    re.IGNORECASE,
)
# Advertised models carry the effort level as a suffix; ACP wants the two apart. Only
# hydrogen is advertised bare-with-thought_level, so only it gets split.
_AGY_FUSED_ID = re.compile(r'(gemini-[a-z0-9-]+?)-(low|medium|high|xhigh)')
_AGY_ACP_SPLIT = frozenset({'gemini-4-hydrogen'})
# Whatever the account currently advertises is the safe default; naming a family the
# server has not advertised only ends in a session-create failure.
_AGY_DEFAULT_MODEL = 'gemini-4-hydrogen'


def _oar_backend():
    try:
        from .oar_backend import OarBackend
    except ImportError:
        from oar_backend import OarBackend
    return OarBackend()


def backend_for(target, backend=None):
    if isinstance(target, dict):
        agent = target.get('agent')
        resolved = target.get('backend') if backend is None else backend
    else:
        agent = target
        resolved = backend
    if resolved == 'oar':
        if agent != 'agy':
            raise ValueError('OAR backend is supported only for AGY')
        return _oar_backend()
    if resolved not in (None, 'acpx'):
        raise ValueError('Unknown backend override: ' + str(resolved))
    try:
        return BACKENDS[agent]
    except KeyError:
        raise ValueError('Unknown backend: '+str(agent)) from None


def _prepare_oar_agy(model, effort, agy_approval, agy_swarm, agy_worker_model, agy_mode):
    if agy_mode is not None and agy_mode != 'single':
        raise ModelSelectionError('OAR backend cannot be combined with AGY swarm/teamwork/dynamic modes')
    if agy_swarm is not None and agy_swarm != 'off':
        raise ModelSelectionError('OAR backend conflicts with agy_swarm=native')
    if agy_worker_model is not None:
        raise ValueError('OAR backend does not support agy_worker_model')
    if isinstance(model, str):
        suffix = model[-1:] if model[-1:] in {'s', 't'} else ''
        base = model[:-1] if suffix else model
        if base in _AGY_ALIASES:
            if suffix:
                raise ModelSelectionError('OAR backend cannot be combined with AGY swarm/teamwork shorthand')
            model = _AGY_ALIASES[base]
        elif _AGY_BAD_SHORTHAND_RE.fullmatch(model):
            raise ModelSelectionError('Invalid AGY shorthand; use oc/oa/on/4c/4a/4h/4n/g4c/g4a/g4h/g4n with at most one s or t suffix')
    model = 'gemini-pro-orchestrator' if model is None else model
    if agy_approval not in (None, 'skip-permissions'):
        raise ValueError('OAR AGY backend currently supports skip-permissions only')
    fields = backend_for('agy').prepare_start(model, effort, agy_approval)
    fields.update(backend='oar', agy_swarm='off', acpx_record_id=None)
    if agy_mode == 'single':
        fields['agy_mode'] = 'single'
    return fields


def prepare_start(agent, model=None, effort=None, agy_approval=None, *, agy_swarm=None, agy_worker_model=None, agy_mode=None, backend=None):
    if backend is not None:
        if backend not in EXPLICIT_BACKENDS:
            raise ValueError('backend must be acpx or oar')
        if backend == 'oar':
            if agent != 'agy':
                raise ValueError('OAR backend is supported only for AGY')
            return _prepare_oar_agy(model, effort, agy_approval, agy_swarm, agy_worker_model, agy_mode)
        if agent == 'agy':
            if agy_mode in {'swarm', 'teamwork', 'dynamic'} or agy_swarm == 'native':
                raise ModelSelectionError('backend=acpx conflicts with native AGY swarm/teamwork/dynamic mode')
            if agy_worker_model is not None:
                raise ValueError('backend=acpx does not support agy_worker_model')
            if agy_swarm is None and agy_mode is None:
                agy_swarm = 'off'
    if agy_mode is not None:
        if agent != 'agy' or agy_mode not in AGY_MODES:
            raise ModelSelectionError('Unsupported explicit AGY mode')
        route = 'off' if agy_mode == 'single' else 'native'
        if agy_swarm is not None and agy_swarm != route:
            raise ModelSelectionError('agy_mode conflicts with agy_swarm')
        if agy_mode == 'dynamic' and agy_worker_model is not None:
            raise ModelSelectionError('Dynamic child tiers belong to the approved script, not agy_worker_model')
        if agy_mode == 'dynamic' and isinstance(model, str) and re.fullmatch(r'(?:o[can]|g?4[cahn])[st]?', model):
            raise ModelSelectionError('Dynamic requires an advertised model ID, not a mode shorthand')
        agy_swarm = route
    if agent != 'agy':
        if agy_swarm is not None or agy_worker_model is not None:
            raise ValueError('agy_swarm/agy_worker_model are supported only for AGY')
        fields = backend_for(agent).prepare_start(model, effort, agy_approval)
        if backend is not None:
            fields['backend'] = backend
        return fields
    if isinstance(model, str):
        suffix = model[-1:] if model[-1:] in {'s','t'} else ''
        base = model[:-1] if suffix else model
        if base in _AGY_ALIASES:
            intent = 'teamwork' if suffix == 't' else 'swarm' if suffix == 's' else 'single'
            if agy_mode is not None and agy_mode != intent:
                raise ModelSelectionError('model shorthand conflicts with agy_mode')
            if suffix == 't': agy_mode = 'teamwork'
            shorthand_mode = 'native' if suffix else 'off'
            if agy_swarm is not None and agy_swarm != shorthand_mode:
                raise ModelSelectionError('model shorthand conflicts with agy_swarm; bare requires off, s requires native')
            agy_swarm = shorthand_mode
            model = _AGY_ALIASES[base]
        elif _AGY_BAD_SHORTHAND_RE.fullmatch(model):
            raise ModelSelectionError('Invalid AGY shorthand; use oc/oa/on/4c/4a/4h/4n/g4c/g4a/g4h/g4n with at most one s or t suffix')
    model = _AGY_DEFAULT_MODEL if model is None else model
    argon = isinstance(model, str) and (model == 'gemini-pro-orchestrator-argon'
        or model == 'gemini-4-argon' or model.startswith('gemini-4-argon-'))
    mode = ('off' if argon else 'native') if agy_swarm is None else agy_swarm
    if mode not in {'native', 'off'}:
        raise ValueError('agy_swarm must be native or off')
    if mode == 'off':
        # AGY lists fused IDs (`gemini-4-hydrogen-medium`) in `agy models`, but its ACP
        # server advertises the bare model plus a `thought_level` option, so passing the
        # fused ID straight through fails session creation with unsupported_model.
        fused = _AGY_FUSED_ID.fullmatch(model) if isinstance(model, str) else None
        if fused and fused.group(1) in _AGY_ACP_SPLIT:
            model = fused.group(1)
            if effort is None:
                effort = fused.group(2)
    if mode == 'off' and agy_worker_model is not None:
        raise ValueError('agy_worker_model requires native swarm')
    if mode == 'native':
        backend_for(agent).validate_selection(model, None)
        if agy_worker_model is not None:
            backend_for(agent).validate_selection(agy_worker_model, None)
        fields = backend_for(agent).prepare_start(model, effort, agy_approval)
        if agy_worker_model is not None:
            fields['agy_worker_model'] = agy_worker_model
    else:
        fields = backend_for(agent).prepare_start(model, effort, agy_approval)
    fields['agy_swarm'] = mode
    if agy_mode is not None or mode == 'native':
        fields['agy_mode'] = agy_mode or 'swarm'
    if backend is not None:
        fields['backend'] = backend
    return fields
