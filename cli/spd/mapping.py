"""Validation for D04 mappings and D05 command configuration."""
import hashlib
import json
import re


class SPDException(Exception):
    def __init__(self, code, message, reasons=None):
        super().__init__(message)
        self.code = code
        self.reasons = reasons or [message]


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise SPDException(2, message)


def fields(obj, names, context):
    require(isinstance(obj, dict), f"{context}: expected object")
    for name in names.split():
        require(name in obj, f"{context}: missing required field {name}")


def strings(value, context, nonempty=False):
    require(isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value),
            f"{context}: expected array of nonempty strings")
    require(not nonempty or bool(value), f"{context}: must not be empty")
    require(len(value) == len(set(value)), f"{context}: duplicate values")


def validate_checks(checks, ac_ids, config=False):
    require(isinstance(checks, list), "checks: expected array")
    seen = set()
    for c in checks:
        fields(c, "id command acceptance_ids required smoke", "check")
        require(isinstance(c['id'], str) and c['id'].strip() and c['id'] not in seen,
                "check id must be a unique nonempty string")
        seen.add(c['id'])
        require(set(c) <= {'id', 'revision', 'command', 'acceptance_ids', 'required', 'smoke'},
                f"check {c['id']}: unsupported fields (results cannot be imported)")
        if config:
            require('revision' not in c, "config checks must not contain revision")
        if 'revision' in c:
            require(type(c['revision']) is int and c['revision'] > 0, "check revision must be positive integer")
        require(isinstance(c['command'], list) and bool(c['command']) and
                all(isinstance(v, str) and '\x00' not in v for v in c['command']) and
                bool(c['command'][0].strip()), f"check {c['id']}: command must be nonempty argv array")
        strings(c['acceptance_ids'], 'check acceptance_ids')
        require(set(c['acceptance_ids']) <= ac_ids, f"check {c['id']}: dangling acceptance reference")
        require(type(c['required']) is bool and type(c['smoke']) is bool, "required/smoke must be boolean")
    return checks


def config_for(mapping):
    return {'checks': [{k: v for k, v in c.items() if k != 'revision'} for c in mapping.get('checks', [])]}


def definition(mapping):
    return {k: v for k, v in mapping.items() if k not in ('baseline', 'decisions')}


def validate(mapping):
    fields(mapping, 'requirements acceptance stages decisions baseline', 'mapping')
    specs = {
        'requirements': ('R-[0-9]{3,}', 'id revision text deliverables acceptance_ids stage_ids source'),
        'acceptance': ('AC-[0-9]{3,}', 'id revision requirement_ids stage_ids operation inputs expected threshold evidence_source logic_locations check_ids'),
        'stages': ('S[1-9][0-9]*', 'id revision name goal inputs tasks deliverables dependencies acceptance_ids exit_criteria high_risk state'),
    }
    indexes = {}
    for group, (pattern, required) in specs.items():
        require(isinstance(mapping[group], list), f'{group}: expected array')
        indexes[group] = {}
        for obj in mapping[group]:
            fields(obj, required, group)
            ident = obj['id']
            require(isinstance(ident, str) and re.fullmatch(pattern, ident) is not None and
                    not ident.endswith('-000'), f'{group}: invalid ID {ident!r}')
            require(ident not in indexes[group], f'{group}: duplicate ID {ident}')
            require(type(obj['revision']) is int and obj['revision'] > 0, f'{ident}: invalid revision')
            require(not {'status', 'stale', 'latest_run', 'evidence_run_ids'} & set(obj),
                    f'{ident}: execution results cannot be imported')
            indexes[group][ident] = obj
    fields(mapping['baseline'], 'version frozen_at source', 'baseline')
    require(isinstance(mapping['baseline']['version'], (str, int)) and
            not isinstance(mapping['baseline']['version'], bool) and bool(str(mapping['baseline']['version'])),
            'baseline version must be nonempty')
    for key in ('frozen_at', 'source'):
        require(isinstance(mapping['baseline'][key], str) and bool(mapping['baseline'][key].strip()),
                f'baseline {key} must be nonempty')
    reqs, acs, stages = (indexes[k] for k in specs)
    checks = validate_checks(mapping.get('checks', []), set(acs))
    check_index = {c['id']: c for c in checks}
    def refs(obj, field, targets):
        strings(obj[field], f"{obj['id']} {field}")
        require(set(obj[field]) <= set(targets), f"{obj['id']}: dangling {field} reference")
    for r in reqs.values():
        refs(r, 'acceptance_ids', acs)
        refs(r, 'stage_ids', stages)
        strings(r['deliverables'], f"{r['id']} deliverables", True)
        require(r['acceptance_ids'] and r['stage_ids'], f"{r['id']}: core requirement needs AC and stage")
        for key in ('text', 'source'):
            require(isinstance(r[key], str) and bool(r[key].strip()), f"{r['id']}: {key} required")
    for ac in acs.values():
        refs(ac, 'requirement_ids', reqs)
        refs(ac, 'stage_ids', stages)
        refs(ac, 'check_ids', check_index)
        require(ac['requirement_ids'] and ac['stage_ids'], f"{ac['id']}: requirement and stage required")
        for key in ('operation', 'expected', 'threshold', 'evidence_source'):
            require(ac[key] is not None and ac[key] != '', f"{ac['id']}: {key} needs a value or explicit N/A reason")
        strings(ac['logic_locations'], f"{ac['id']} logic_locations")
        require(ac['check_ids'] or ac.get('blocked_reason') or ac.get('na_reason'),
                f"{ac['id']}: needs runnable check or blocked_reason/na_reason")
    for s in stages.values():
        refs(s, 'dependencies', stages)
        refs(s, 'acceptance_ids', acs)
        require(s['state'] in ('进行中', '待沟通', '修复中', '阻塞'),
                f"{s['id']}: invalid state; Step 1 cannot import stage approval")
        require(type(s['high_risk']) is bool, f"{s['id']}: high_risk must be boolean")
        for key in ('inputs', 'tasks', 'deliverables'):
            strings(s[key], f"{s['id']} {key}")
        for key in ('name', 'goal', 'exit_criteria'):
            require(isinstance(s[key], str) and bool(s[key].strip()), f"{s['id']}: {key} required")
    # Reciprocal links prevent an apparently complete but disconnected traceability graph.
    for r in reqs.values():
        for aid in r['acceptance_ids']:
            require(r['id'] in acs[aid]['requirement_ids'], f"{r['id']}/{aid}: inconsistent requirement link")
    for ac in acs.values():
        for rid in ac['requirement_ids']:
            require(ac['id'] in reqs[rid]['acceptance_ids'], f"{ac['id']}/{rid}: inconsistent acceptance link")
        for sid in ac['stage_ids']:
            require(ac['id'] in stages[sid]['acceptance_ids'], f"{ac['id']}/{sid}: inconsistent stage link")
        for cid in ac['check_ids']:
            require(ac['id'] in check_index[cid]['acceptance_ids'], f"{ac['id']}/{cid}: inconsistent check link")
    for s in stages.values():
        for aid in s['acceptance_ids']:
            require(s['id'] in acs[aid]['stage_ids'], f"{s['id']}/{aid}: inconsistent stage link")
    for c in checks:
        for aid in c['acceptance_ids']:
            require(c['id'] in acs[aid]['check_ids'], f"{c['id']}/{aid}: inconsistent check link")
    visited, active = set(), set()
    def visit(sid):
        require(sid not in active, f'cyclic stage dependency at {sid}')
        if sid not in visited:
            active.add(sid)
            for dep in stages[sid]['dependencies']:
                visit(dep)
            active.remove(sid)
            visited.add(sid)
    for sid in sorted(stages):
        visit(sid)
    require(isinstance(mapping['decisions'], list), 'decisions: expected array')
    decision_ids = set()
    for d in mapping['decisions']:
        fields(d, 'date change source reason affected_requirement_ids affected_stage_ids before after', 'decision')
        for key in ('date', 'change', 'source', 'reason'):
            require(isinstance(d[key], str) and bool(d[key].strip()), f'decision {key} required')
        for key, targets in (('affected_requirement_ids', reqs), ('affected_stage_ids', stages)):
            strings(d[key], f'decision {key}')
            require(set(d[key]) <= set(targets), f'decision: dangling {key} reference')
        if 'id' in d:
            require(type(d['id']) is int and d['id'] > 0 and d['id'] not in decision_ids, 'invalid decision id')
            decision_ids.add(d['id'])
        require(not d.get('exception'), 'Step 1 cannot import exception workflows')
    outputs = mapping.get('generated_outputs', [])
    strings(outputs, 'generated_outputs')
    for path in outputs:
        require(not path.startswith('/') and '..' not in path.split('/') and
                not any(ch in path for ch in '*?[') and path.strip('/.') != '',
                'generated_outputs must be literal project-relative output paths')
    return mapping
