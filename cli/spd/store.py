"""Transactional SQLite snapshots and append-only evidence history (schema 1)."""
import getpass
import json
import os
from pathlib import Path
import platform
import sqlite3
from datetime import datetime, timezone

from .mapping import SPDException, canonical, config_for, definition, digest, require

SCHEMA_VERSION = 1


def now():
    return datetime.now(timezone.utc).isoformat()


def audit(root, action, obj):
    return canonical({'actor': getpass.getuser(), 'object': obj,
                      'environment': {'project_root': str(root), 'platform': platform.platform(),
                                      'python': platform.python_version(), 'target': 'local'},
                      'scope': action, 'source': 'explicit CLI invocation / tool fact', 'time': now()})


def connect(root, create=False):
    path = root / '.spd' / 'state.db'
    if (root / '.spd').is_symlink():
        raise SPDException(5, '.spd must not be a symlink')
    existed = path.exists()
    if not existed and not create:
        raise SPDException(4, 'Project not initialized: run spd init')
    if path.is_symlink():
        raise SPDException(5, 'state.db must not be a symlink')
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    has_metadata = db.execute("SELECT name FROM sqlite_master WHERE name='metadata'").fetchone()
    if existed and not has_metadata:
        db.close()
        raise SPDException(6, 'Existing state database has no compatible schema metadata')
    if not create or has_metadata:
        try:
            row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            version = int(row['value']) if row else None
        except (sqlite3.DatabaseError, ValueError) as exc:
            db.close()
            raise SPDException(6, 'Missing or incompatible schema_version') from exc
        if version != SCHEMA_VERSION:
            db.close()
            raise SPDException(6, f'Unsupported schema_version {version}; supported: {SCHEMA_VERSION}; no migration available')
    return db


def schema(db):
    # Entity JSON holds the original structured fields; indexed sketch columns support SQL inspection.
    statements = [
        'CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
        '''CREATE TABLE IF NOT EXISTS baselines (
            version TEXT PRIMARY KEY, sequence INTEGER UNIQUE NOT NULL, frozen_at TEXT NOT NULL,
            source TEXT NOT NULL, mapping_json TEXT NOT NULL, definition_hash TEXT NOT NULL,
            config_json TEXT NOT NULL, audit_json TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY, action TEXT NOT NULL, audit_json TEXT NOT NULL)''',
    ]
    entity_columns = {
        'requirements': 'text TEXT, deliverables_json TEXT, source TEXT',
        'acceptance': 'operation TEXT, inputs_json TEXT, expected TEXT, threshold TEXT, evidence_source TEXT, logic_locations_json TEXT, na_reason TEXT',
        'stages': 'name TEXT, goal TEXT, inputs_json TEXT, tasks_json TEXT, deliverables_json TEXT, exit_criteria TEXT, high_risk INTEGER, state TEXT, checkpoint_json TEXT',
        'checks': 'command_json TEXT, required INTEGER, smoke INTEGER, config_hash TEXT, na_reason TEXT',
    }
    for table, columns in entity_columns.items():
        statements.append(f'''CREATE TABLE IF NOT EXISTS {table} (
            id TEXT NOT NULL, revision INTEGER NOT NULL, baseline_version TEXT NOT NULL REFERENCES baselines(version),
            {columns}, data_json TEXT NOT NULL, audit_json TEXT NOT NULL, PRIMARY KEY(id, revision))''')
    for table, left, right in [('requirement_acceptance', 'requirements', 'acceptance'),
                               ('acceptance_stages', 'acceptance', 'stages'),
                               ('acceptance_checks', 'acceptance', 'checks'),
                               ('stage_dependencies', 'stages', 'stages'),
                               ('requirement_stages', 'requirements', 'stages')]:
        statements.append(f'''CREATE TABLE IF NOT EXISTS {table} (
            left_id TEXT, left_revision INTEGER, right_id TEXT, right_revision INTEGER,
            baseline_version TEXT NOT NULL REFERENCES baselines(version),
            PRIMARY KEY(left_id,left_revision,right_id,right_revision),
            FOREIGN KEY(left_id,left_revision) REFERENCES {left}(id,revision),
            FOREIGN KEY(right_id,right_revision) REFERENCES {right}(id,revision))''')
    statements += [
        '''CREATE TABLE IF NOT EXISTS check_runs (
            run_id TEXT PRIMARY KEY, check_id TEXT NOT NULL, check_revision INTEGER NOT NULL,
            baseline_version TEXT NOT NULL REFERENCES baselines(version), started_at TEXT NOT NULL,
            ended_at TEXT, exit_code INTEGER, status TEXT NOT NULL, reason TEXT,
            stdout_tail BLOB, stderr_tail BLOB, truncated INTEGER,
            stdout_truncated INTEGER, stderr_truncated INTEGER,
            stdout_path TEXT, stderr_path TEXT, log_hashes_json TEXT,
            fingerprint_before_json TEXT, fingerprint_after_json TEXT, config_hash TEXT,
            fingerprint_manifest_path TEXT, audit_json TEXT NOT NULL,
            FOREIGN KEY(check_id,check_revision) REFERENCES checks(id,revision))''',
        '''CREATE TABLE IF NOT EXISTS issues (
            id TEXT PRIMARY KEY, severity TEXT, type TEXT, summary TEXT, stage_refs_json TEXT,
            ac_refs_json TEXT, discovered_version TEXT, evidence_json TEXT, reproduction_json TEXT,
            impact TEXT, root_cause TEXT, root_cause_basis TEXT, related_paths_json TEXT,
            exclusions_json TEXT, fix_plan_json TEXT, alternatives_json TEXT, risks_json TEXT,
            verification_json TEXT, recovery_json TEXT, state TEXT, decision_source TEXT, audit_json TEXT)''',
        '''CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, change TEXT, source TEXT, reason TEXT,
            affected_requirements_json TEXT, affected_stages_json TEXT, before_json TEXT, after_json TEXT,
            supersedes_id INTEGER REFERENCES decisions(id), status TEXT, exception_json TEXT,
            input_hash TEXT UNIQUE, data_json TEXT, audit_json TEXT)''',
        '''CREATE TABLE IF NOT EXISTS metrics (
            id INTEGER PRIMARY KEY, stage_id TEXT, kind TEXT, category TEXT, baseline_fingerprint_json TEXT,
            endpoint_fingerprint_json TEXT, value_json TEXT, availability TEXT, reason TEXT,
            evidence_json TEXT, issue_id TEXT REFERENCES issues(id), entered_at TEXT, resolved_at TEXT, audit_json TEXT)''',
    ]
    for statement in statements:
        db.execute(statement)
    db.execute("INSERT OR IGNORE INTO metadata VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))


def metadata(db, key):
    row = db.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone()
    return row['value'] if row else None


def current(db):
    return db.execute('SELECT * FROM baselines WHERE version=?', (metadata(db, 'current_baseline'),)).fetchone()


def load_config(root, mapping):
    path = root / '.spd/config.json'
    if not path.exists():
        raise SPDException(2, 'Missing .spd/config.json')
    try:
        value = json.loads(path.read_text())
    except (ValueError, UnicodeError) as exc:
        raise SPDException(2, f'Invalid config JSON: {exc}') from exc
    require(isinstance(value, dict) and set(value) == {'checks'}, 'config must contain only checks')
    from .mapping import validate_checks
    validate_checks(value['checks'], {a['id'] for a in mapping['acceptance']}, config=True)
    return value


def safe_path(root, relative):
    """All tool-owned writes must remain beneath the real .spd directory."""
    path = root / relative
    base = root / '.spd'
    if base.is_symlink() or not path.resolve().is_relative_to(base.resolve()):
        raise SPDException(5, f'Unsafe state/evidence path: {relative}')
    cursor = path
    while cursor != root:
        if cursor.is_symlink():
            raise SPDException(5, f'Symlink in state/evidence path: {relative}')
        cursor = cursor.parent
    return path


def init(root, mapping):
    base = root / '.spd'
    safe_path(root, '.spd/config.json')
    base.mkdir(exist_ok=True)
    safe_path(root, '.spd/evidence').mkdir(exist_ok=True)
    db = connect(root, create=True)
    config_path = safe_path(root, '.spd/config.json')
    old_config = config_path.read_bytes() if config_path.exists() else None
    changed_file = False
    try:
        with db:
            schema(db)
            old = current(db)
            imported_config = config_for(mapping)
            fresh = [d for d in mapping['decisions'] if not db.execute(
                'SELECT 1 FROM decisions WHERE input_hash=?', (digest(d),)).fetchone()]
            if old and old['definition_hash'] == digest(definition(mapping)):
                actual = load_config(root, json.loads(old['mapping_json']))
                require(actual == json.loads(old['config_json']),
                        'Config differs from frozen baseline; submit changed checks and a decision via init')
                db.execute('INSERT INTO audit_events(action,audit_json) VALUES (?,?)',
                           ('init no-op', audit(root, 'init no-op', old['version'])))
                return old['version'], False
            if old:
                require(bool(fresh), 'Changed mapping requires a new decision record (date/change/source/reason/affected IDs/before/after)')
            sequence = (old['sequence'] + 1) if old else 1
            version = str(mapping['baseline']['version'])
            if db.execute('SELECT 1 FROM baselines WHERE version=?', (version,)).fetchone():
                version = str(sequence) if version.isdecimal() else f'{version}.r{sequence}'
                require(not db.execute('SELECT 1 FROM baselines WHERE version=?', (version,)).fetchone(),
                        'baseline version already exists: supply a new version')
            # Snapshot every entity with a new revision; old rows and run FKs remain readable.
            snapshot = json.loads(canonical(mapping))
            snapshot['baseline']['version'] = version
            for table in ('requirements', 'acceptance', 'stages', 'checks'):
                for obj in snapshot.get(table, []):
                    maximum = db.execute(f'SELECT MAX(revision) FROM {table} WHERE id=?', (obj['id'],)).fetchone()[0]
                    obj['revision'] = max(obj.get('revision', 1), (maximum or 0) + 1)
            db.execute('INSERT INTO baselines VALUES (?,?,?,?,?,?,?,?)',
                       (version, sequence, mapping['baseline']['frozen_at'], mapping['baseline']['source'],
                        canonical(snapshot), digest(definition(mapping)), canonical(imported_config), audit(root, 'freeze baseline', version)))
            columns = {
                'requirements': ['text', 'deliverables_json', 'source'],
                'acceptance': ['operation', 'inputs_json', 'expected', 'threshold', 'evidence_source', 'logic_locations_json', 'na_reason'],
                'stages': ['name', 'goal', 'inputs_json', 'tasks_json', 'deliverables_json', 'exit_criteria', 'high_risk', 'state'],
                'checks': ['command_json', 'required', 'smoke', 'config_hash'],
            }
            for table, cols in columns.items():
                for obj in snapshot.get(table, []):
                    values = []
                    for col in cols:
                        value = obj.get(col.removesuffix('_json'))
                        if col == 'config_hash':
                            value = digest(imported_config)
                        elif col.endswith('_json'):
                            value = canonical(value)
                        elif isinstance(value, (dict, list)):
                            value = canonical(value)
                        values.append(value)
                    names = ['id', 'revision', 'baseline_version'] + cols + ['data_json', 'audit_json']
                    db.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' for _ in names)})",
                               [obj['id'], obj['revision'], version] + values + [canonical(obj), audit(root, 'import', obj['id'])])
            indexed = {t: {o['id']: o for o in snapshot.get(t, [])} for t in columns}
            for table, left, field, right in [
                ('requirement_acceptance', 'requirements', 'acceptance_ids', 'acceptance'),
                ('requirement_stages', 'requirements', 'stage_ids', 'stages'),
                ('acceptance_stages', 'acceptance', 'stage_ids', 'stages'),
                ('acceptance_checks', 'acceptance', 'check_ids', 'checks'),
                ('stage_dependencies', 'stages', 'dependencies', 'stages')]:
                for obj in indexed[left].values():
                    for ref in obj[field]:
                        db.execute(f'INSERT INTO {table} VALUES (?,?,?,?,?)',
                                   (obj['id'], obj['revision'], ref, indexed[right][ref]['revision'], version))
            for d in fresh:
                if d.get('supersedes_id') is not None:
                    require(db.execute('SELECT 1 FROM decisions WHERE id=?', (d['supersedes_id'],)).fetchone(),
                            'decision: dangling supersedes_id reference')
                db.execute('''INSERT INTO decisions
                    (date,change,source,reason,affected_requirements_json,affected_stages_json,before_json,after_json,
                    supersedes_id,status,exception_json,input_hash,data_json,audit_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (d['date'], d['change'], d['source'], d['reason'], canonical(d['affected_requirement_ids']),
                            canonical(d['affected_stage_ids']), canonical(d['before']), canonical(d['after']),
                            d.get('supersedes_id'), d.get('status', '已确认'), None, digest(d), canonical(d), audit(root, 'decision', d['change'])))
            for key, value in [('current_baseline', version), ('frozen_at', mapping['baseline']['frozen_at']),
                               ('freeze_source', mapping['baseline']['source'])]:
                db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)', (key, value))
            # Replace config only after complete validation, before commit; restore on commit failure.
            tmp = safe_path(root, '.spd/config.json.tmp')
            tmp.write_text(json.dumps(imported_config, indent=2) + '\n')
            os.replace(tmp, config_path)
            changed_file = True
        return version, True
    except BaseException:
        if changed_file:
            if old_config is None:
                config_path.unlink(missing_ok=True)
            else:
                config_path.write_bytes(old_config)
        raise
    finally:
        db.close()


def init_empty(root):
    """Create a usable state store without claiming an acceptance baseline."""
    base = root / '.spd'
    safe_path(root, '.spd/config.json')
    base.mkdir(exist_ok=True)
    safe_path(root, '.spd/evidence').mkdir(exist_ok=True)
    db = connect(root, create=True)
    try:
        with db:
            schema(db)
            old = current(db)
            if old:
                return old['version'], False
            config_path = safe_path(root, '.spd/config.json')
            if not config_path.exists():
                config_path.write_text('{"checks": []}\n')
            if metadata(db, 'initialized'):
                return None, False
            db.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)', ('initialized', 'true'))
            db.execute('INSERT INTO audit_events(action,audit_json) VALUES (?,?)',
                       ('init empty', audit(root, 'init empty', 'unfrozen project')))
        return None, True
    finally:
        db.close()
