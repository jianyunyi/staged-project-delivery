"""D09 machine and human status projections."""
import json
import hashlib
from pathlib import Path

from .fingerprint import fingerprint, identity
from .mapping import SPDException, canonical
from .store import current, load_config, metadata, safe_path
from . import __version__

TOP_LEVEL = ['schema_version', 'tool_version', 'project_root', 'mode', 'baseline', 'fingerprint',
             'current_stage_id', 'stages', 'requirements', 'acceptance', 'checks', 'issues',
             'decisions', 'pending_decisions', 'next_step', 'gate_enforcement']


def evidence(db, root, config, mapping, current_fp):
    config_hash = hashlib.sha256(canonical(config).encode()).hexdigest()
    frozen_config = json.loads(current(db)['config_json']) if current(db) else {'checks': []}
    checks, check_by_id, ac_status, ac_stale, ac_reasons, ac_runs = [], {}, {}, {}, {}, {}
    for ac in mapping['acceptance']:
        ac_status[ac['id']] = 'NOT RUN'
        ac_stale[ac['id']] = False
        ac_reasons[ac['id']] = None
        ac_runs[ac['id']] = []
    for item in config['checks']:
        row = db.execute('SELECT * FROM check_runs WHERE check_id=? ORDER BY rowid DESC LIMIT 1', (item['id'],)).fetchone()
        stale = False
        reason = None
        latest = None
        state = 'NOT RUN'
        if row:
            state = row['status']
            run_fp = json.loads(row['fingerprint_after_json']) if row['fingerprint_after_json'] else None
            if row['baseline_version'] != metadata(db, 'current_baseline'):
                stale, reason = True, 'baseline changed'
            elif row['check_revision'] != db.execute('SELECT MAX(revision) FROM checks WHERE id=?', (item['id'],)).fetchone()[0]:
                stale, reason = True, 'check revision changed'
            elif row['config_hash'] != config_hash:
                stale, reason = True, 'check config changed'
            elif state == 'PASS' and (run_fp is None or identity(run_fp) != identity(current_fp)):
                stale, reason = True, 'project fingerprint changed'
            elif row['fingerprint_before_json'] and run_fp and identity(json.loads(row['fingerprint_before_json'])) != identity(run_fp):
                stale, reason = True, 'input changed during check; re-run required'
            if state == 'PASS':
                hashes = json.loads(row['log_hashes_json'] or '{}')
                for stream, column in [('stdout', 'stdout_path'), ('stderr', 'stderr_path'),
                                       ('fingerprint_manifest', 'fingerprint_manifest_path')]:
                    try:
                        path = safe_path(root, row[column]) if row[column] else None
                        if path is None or file_hash(path) != hashes.get(stream):
                            stale, reason = True, 'evidence log/manifest missing or altered'
                    except (OSError, SPDException):
                        stale, reason = True, 'evidence log/manifest missing or unreadable'
            if config != frozen_config:
                stale, reason = True, 'check config changed; re-import with decision before running'
            latest = {k: row[k] for k in ('run_id', 'started_at', 'ended_at', 'exit_code', 'status', 'baseline_version',
                                           'stdout_path', 'stderr_path')}
            latest['fingerprint'] = run_fp
        checks.append({'id': item['id'], 'revision': db.execute('SELECT MAX(revision) FROM checks WHERE id=?', (item['id'],)).fetchone()[0],
                        'command': item['command'], 'acceptance_ids': item['acceptance_ids'], 'required': item['required'],
                        'smoke': item['smoke'], 'status': state, 'stale': stale, 'reason': reason or (row['reason'] if row else 'Check not run'), 'latest_run': latest})
        check_by_id[item['id']] = checks[-1]
    for ac in mapping['acceptance']:
        associated = [check_by_id[cid] for cid in ac['check_ids'] if cid in check_by_id]
        ran = [c for c in associated if c['latest_run']]
        ac_runs[ac['id']] = [c['latest_run']['run_id'] for c in ran]
        if not associated and ac.get('na_reason'):
            ac_status[ac['id']] = 'N/A'
        elif not associated and ac.get('blocked_reason'):
            ac_status[ac['id']] = 'BLOCKED'
            ac_reasons[ac['id']] = ac['blocked_reason']
        elif any(c['status'] == 'FAIL' for c in associated):
            ac_status[ac['id']] = 'FAIL'
        elif any(c['status'] == 'BLOCKED' for c in associated):
            ac_status[ac['id']] = 'BLOCKED'
        elif associated and all(c['status'] == 'PASS' for c in associated):
            ac_status[ac['id']] = 'PASS'
        if any(c['stale'] for c in ran):
            ac_stale[ac['id']] = True
            ac_reasons[ac['id']] = next(c['reason'] for c in ran if c['stale'])
        if config != frozen_config and db.execute('SELECT 1 FROM check_runs WHERE status=\'PASS\' LIMIT 1').fetchone():
            ac_stale[ac['id']] = True
            ac_reasons[ac['id']] = 'check config changed; re-import with decision before running'
    acceptance = []
    for ac in mapping['acceptance']:
        state, stale = ac_status[ac['id']], ac_stale[ac['id']]
        acceptance.append({'id': ac['id'], 'revision': ac['revision'], 'requirement_ids': ac['requirement_ids'],
                           'stage_ids': ac['stage_ids'], 'check_ids': ac['check_ids'], 'status': state,
                           'stale': stale, 'stale_reason': ac_reasons[ac['id']],
                           'reason': ac_reasons[ac['id']] or ac.get('na_reason') or ('No check has run' if state == 'NOT RUN' else None),
                           'evidence_run_ids': ac_runs[ac['id']]})
    return checks, acceptance


def get_status(root, db):
    base = current(db)
    mapping = json.loads(base['mapping_json']) if base else {'requirements': [], 'acceptance': [], 'stages': [], 'checks': [], 'baseline': {'version': None}}
    config = load_config(root, mapping)
    fp = fingerprint(root, mapping.get('generated_outputs', []))
    checks, acceptance = evidence(db, root, config, mapping, fp)
    stages = []
    for s in mapping['stages']:
        stages.append({'id': s['id'], 'state': s['state'], 'dependencies': s['dependencies'],
                       'acceptance_ids': s['acceptance_ids'],
                       'gate': {'implemented': False, 'eligible': None,
                                'reasons': ['Stage gate enforcement is not implemented in Step 1'], 'exception_ids': []}})
    reqs = [{k: r[k] for k in ('id', 'revision', 'text', 'deliverables', 'acceptance_ids', 'stage_ids')}
            for r in mapping['requirements']]
    decisions = []
    for row in db.execute('SELECT * FROM decisions ORDER BY id'):
        data = json.loads(row['data_json']) if row['data_json'] else {}
        decisions.append({'id': row['id'], 'date': row['date'], 'change': row['change'], 'source': row['source'],
                          'reason': row['reason'], 'affected_requirement_ids': json.loads(row['affected_requirements_json']),
                          'affected_stage_ids': json.loads(row['affected_stages_json']), 'status': row['status'], 'exception': None})
    return {'schema_version': int(metadata(db, 'schema_version')), 'tool_version': __version__,
            'project_root': str(root), 'mode': 'Standard',
            'baseline': {'version': base['version'] if base else None, 'frozen': bool(base),
                         'frozen_at': base['frozen_at'] if base else None, 'source': base['source'] if base else None},
            'fingerprint': fp, 'current_stage_id': mapping['stages'][0]['id'] if mapping['stages'] else None,
            'stages': stages, 'requirements': reqs, 'acceptance': acceptance, 'checks': checks,
            'issues': [], 'decisions': decisions, 'pending_decisions': [
                {k: d[k] for k in ('id', 'change', 'source', 'reason')}
                for d in decisions if d['status'] == '待确认'],
            'next_step': next_step(acceptance), 'gate_enforcement': False}


def next_step(acceptance):
    if not acceptance:
        return 'Import and freeze a structured mapping with spd init.'
    if any(a['stale'] for a in acceptance):
        return 'Re-run checks for stale acceptance evidence.'
    if any(a['status'] == 'NOT RUN' for a in acceptance):
        return 'Run configured checks with spd check.'
    return 'Review current evidence; stage approval is not implemented.'


def file_hash(path):
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


def render(root, db, value=None):
    value = value if value is not None else get_status(root, db)
    lines = [f"Mode: {value['mode']}", f"Baseline: {value['baseline']['version']} (frozen={value['baseline']['frozen']})",
             f"Current stage: {value['current_stage_id'] or 'N/A'}", 'Unclosed blockers: unknown (issue workflow not implemented)',
             'Deferred warnings/risks: unknown (issue workflow not implemented)',
             f"Pending decisions: {len(value['pending_decisions'])}", f"Next step: {value['next_step']}", 'Evidence:']
    for ac in value['acceptance']:
        suffix = f"; needs re-verify: {ac['stale_reason']}" if ac['stale'] else ''
        lines.append(f"  {ac['id']}: {ac['status']}{suffix}; runs={','.join(ac['evidence_run_ids']) or 'none'}")
    for stage in value['stages']:
        lines.append(f"Gate {stage['id']}: not implemented")
    lines.append(f"Current PASS: {sum(a['status']=='PASS' and not a['stale'] for a in value['acceptance'])}; "
                 f"stale PASS: {sum(a['status']=='PASS' and a['stale'] for a in value['acceptance'])}")
    return '\n'.join(lines)
