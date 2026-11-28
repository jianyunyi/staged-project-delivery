"""Ordered argv-only check execution with full byte logs and bounded DB tails."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
from datetime import datetime, timezone

from .fingerprint import fingerprint, identity
from .mapping import SPDException, canonical, digest
from .store import audit, current, load_config, safe_path

TAIL = 16 * 1024


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def drain(pipe, file_obj, results):
    tail = bytearray()
    truncated = False
    complete = True
    try:
        while True:
            chunk = pipe.read(8192)
            if not chunk:
                break
            if complete:
                try:
                    file_obj.write(chunk)
                    file_obj.flush()
                except OSError as exc:
                    complete = False
                    results['error'] = str(exc)
            tail.extend(chunk)
            if len(tail) > TAIL:
                del tail[:-TAIL]
                truncated = True
        file_obj.flush()
        os.fsync(file_obj.fileno())
    except OSError as exc:
        complete = False
        results['error'] = str(exc)
    finally:
        pipe.close()
    results.update(tail=bytes(tail), truncated=truncated, complete=complete)


def execute(root, db, config, mapping):
    generated = mapping.get('generated_outputs', [])
    if not config['checks']:
        raise SPDException(3, 'No configured checks; refusing to report success')
    baseline = current(db)
    if baseline is None:
        raise SPDException(4, 'No frozen baseline; run spd init with mapping')
    before_config = load_config(root, mapping)
    config_hash = digest(before_config)
    # A configuration change requires a new baseline/decision; no silent definition revisions.
    if config_hash != digest(json.loads(baseline['config_json'])):
        raise SPDException(2, 'Check configuration differs from frozen baseline; submit updated mapping and decision via spd init')
    results, failure_codes = [], []
    for item in config['checks']:
        run_id = secrets.token_hex(12)
        run_dir = safe_path(root, f'.spd/evidence/{run_id}')
        run_dir.mkdir(parents=True)
        out_path = safe_path(root, f'.spd/evidence/{run_id}/stdout.log')
        err_path = safe_path(root, f'.spd/evidence/{run_id}/stderr.log')
        manifest_path = safe_path(root, f'.spd/evidence/{run_id}/fingerprint.json')
        started = timestamp()
        try:
            out_path.touch()
            err_path.touch()
            before, before_files = fingerprint(root, generated, with_manifest=True)
            manifest_path.write_text(json.dumps({'before': before, 'before_files': before_files,
                                                 'exclusions': before['exclusions']}, indent=2) + '\n')
        except (OSError, SPDException) as exc:
            failure_codes.append(exc.code if isinstance(exc, SPDException) else 5)
            hashes, errors = log_hashes({'stdout': out_path, 'stderr': err_path}, create=True)
            reason = '; '.join([str(exc), *errors])
            if errors:
                failure_codes.append(5)
            insert_not_run(db, item, baseline['version'], run_id, started, reason, config_hash, root,
                           out_path, err_path, hashes)
            results.append({'id': item['id'], 'run_id': run_id, 'status': 'BLOCKED', 'exit_code': None,
                            'stdout_path': str(out_path.relative_to(root)), 'stderr_path': str(err_path.relative_to(root)), 'reason': reason})
            continue
        stdout_res, stderr_res = {}, {}
        process = None
        threads = []
        exit_code, reason, status = None, None, None
        with out_path.open('wb') as stdout_file, err_path.open('wb') as stderr_file:
            try:
                process = subprocess.Popen(item['command'], cwd=root, shell=False, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, start_new_session=(os.name != 'nt'))
                t1 = threading.Thread(target=drain, args=(process.stdout, stdout_file, stdout_res), daemon=True)
                t2 = threading.Thread(target=drain, args=(process.stderr, stderr_file, stderr_res), daemon=True)
                t1.start(); t2.start()
                threads = [t1, t2]
                while process.poll() is None:
                    time.sleep(0.02)
                exit_code = process.returncode
                t1.join(); t2.join()
                if not stdout_res.get('complete', False) or not stderr_res.get('complete', False):
                    status, reason = 'BLOCKED', 'Evidence log write failed'
                    failure_codes.append(5)
                elif exit_code < 0:
                    status, reason = 'BLOCKED', f'Command interrupted by signal {-exit_code}'
                elif exit_code != 0:
                    status = 'FAIL'
                else:
                    status = 'PASS'
            except FileNotFoundError as exc:
                status, reason = 'BLOCKED', f'Missing executable: {exc.filename}'
            except PermissionError as exc:
                status, reason = 'BLOCKED', f'Permission denied: {exc}'
            except KeyboardInterrupt:
                status, reason = 'BLOCKED', 'Interrupted by user'
                if process and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait()
                if process:
                    exit_code = process.returncode
                for thread in threads:
                    thread.join()
            except OSError as exc:
                status, reason = 'BLOCKED', f'Could not run command: {exc}'
        ended = timestamp()
        try:
            after, after_files = fingerprint(root, generated, with_manifest=True)
            manifest = json.loads(manifest_path.read_text())
            manifest['after'] = after
            manifest['after_files'] = after_files
            manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
            stable = identity(before) == identity(after)
        except (OSError, SPDException) as exc:
            after, stable = None, False
            status, reason = 'BLOCKED', f'Fingerprint failed: {exc}'
            failure_codes.append(exc.code if isinstance(exc, SPDException) else 5)
        complete = stdout_res.get('complete', False) and stderr_res.get('complete', False)
        if status == 'PASS' and (not stable or not complete):
            status, reason = 'BLOCKED', 'Input fingerprint changed during check' if not stable else 'Evidence incomplete'
        if status == 'BLOCKED':
            failure_codes.append(3)
        elif status == 'FAIL':
            failure_codes.append(1)
        after_config = load_config(root, mapping)
        if digest(after_config) != config_hash:
            reason = (reason + '; ' if reason else '') + 'Configuration changed during check run'
            if status == 'PASS':
                status = 'BLOCKED'
            failure_codes.append(2)
        hashes, errors = log_hashes({'stdout': out_path, 'stderr': err_path,
                                     'fingerprint_manifest': manifest_path})
        if errors:
            status = 'BLOCKED'
            reason = '; '.join(([reason] if reason else []) + errors)
            failure_codes.append(5)
        for stream, result in [('stdout', stdout_res), ('stderr', stderr_res)]:
            if result.get('error'):
                reason = (reason + '; ' if reason else '') + f'{stream} log: {result["error"]}'
        db.execute('''INSERT INTO check_runs
            (run_id,check_id,check_revision,baseline_version,started_at,ended_at,exit_code,status,reason,
             stdout_tail,stderr_tail,truncated,stdout_truncated,stderr_truncated,stdout_path,stderr_path,
             log_hashes_json,fingerprint_before_json,fingerprint_after_json,config_hash,fingerprint_manifest_path,audit_json)
             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (run_id, item['id'], revision(db, item['id']), baseline['version'], started, ended, exit_code,
                    status, reason, stdout_res.get('tail'), stderr_res.get('tail'),
                    int(stdout_res.get('truncated', False) or stderr_res.get('truncated', False)),
                    int(stdout_res.get('truncated', False)), int(stderr_res.get('truncated', False)),
                    str(out_path.relative_to(root)), str(err_path.relative_to(root)), canonical(hashes),
                    canonical(before), canonical(after) if after else None, config_hash,
                    str(manifest_path.relative_to(root)), audit(root, 'check run', item['id'])))
        db.commit()
        results.append({'id': item['id'], 'run_id': run_id, 'status': status, 'exit_code': exit_code,
                        'stdout_path': str(out_path.relative_to(root)), 'stderr_path': str(err_path.relative_to(root)),
                        'reason': reason})
        if digest(after_config) != config_hash or reason == 'Interrupted by user':
            break
    if failure_codes:
        priority = (6, 5, 2, 4, 7, 3, 1)
        code = next(c for c in priority if c in failure_codes)
        raise CheckResults(code, results, 'One or more checks did not produce valid PASS evidence')
    return results


class CheckResults(SPDException):
    def __init__(self, code, results, message):
        super().__init__(code, message, [f"{r['id']}: {r['status']}: {r.get('reason') or 'raw exit code ' + str(r['exit_code'])}"
                                        for r in results if r['status'] != 'PASS'])
        self.results = results


def revision(db, check_id):
    return db.execute('SELECT MAX(revision) FROM checks WHERE id=?', (check_id,)).fetchone()[0]


def log_hashes(paths, create=False):
    """Hash saved bytes, including empty/partial logs; never substitute a pipe hash."""
    hashes, errors = {}, []
    for stream, path in paths.items():
        try:
            if create:
                path.touch(exist_ok=True)
            hasher = hashlib.sha256()
            with path.open('rb') as source:
                for chunk in iter(lambda: source.read(65536), b''):
                    hasher.update(chunk)
            hashes[stream] = hasher.hexdigest()
        except OSError as exc:
            hashes[stream] = None
            errors.append(f'Cannot create/read/hash {stream} evidence {path}: {exc}')
    return hashes, errors


def insert_not_run(db, item, baseline, run_id, started, reason, config_hash, root,
                   out_path, err_path, hashes):
    db.execute('''INSERT INTO check_runs
        (run_id,check_id,check_revision,baseline_version,started_at,ended_at,status,reason,config_hash,
         stdout_path,stderr_path,log_hashes_json,audit_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
               (run_id, item['id'], revision(db, item['id']), baseline, started, timestamp(), 'BLOCKED', reason, config_hash,
                str(out_path.relative_to(root)), str(err_path.relative_to(root)), canonical(hashes),
                audit(root, 'check blocked before launch', item['id'])))
    db.commit()
