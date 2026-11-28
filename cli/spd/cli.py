"""Argument dispatch and stable D03 exit code mapping."""
import argparse
import json
from pathlib import Path
import sys

from . import __version__
from .checks import CheckResults, execute
from .mapping import SPDException, validate
from .status import get_status, render
from .store import audit, connect, current, init as initialize, load_config

PRIORITY = (6, 5, 2, 4, 7, 3, 1)


def parser():
    p = argparse.ArgumentParser(prog='spd')
    commands = p.add_subparsers(dest='command', required=True)
    commands.add_parser('init', help='initialize or revise the frozen mapping')
    status = commands.add_parser('status', help='show project and evidence status')
    status.add_argument('--json', action='store_true', dest='as_json')
    commands.add_parser('check', help='run all configured checks')
    return p


def main(argv=None):
    json_query = False
    try:
        args = parser().parse_args(argv)
        json_query = args.command == 'status' and args.as_json
        root = Path.cwd().resolve()
        if not root.is_dir():
            raise SPDException(4, f'Target directory does not exist: {root}')
        if args.command == 'init':
            raw = sys.stdin.read()
            if not raw.strip():
                # Empty mapping explicitly creates an unfrozen project.
                from .store import init_empty
                version, changed = init_empty(root)
            else:
                try:
                    mapping = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise SPDException(2, f'Invalid mapping JSON: {exc}') from exc
                validate(mapping)
                version, changed = initialize(root, mapping)
            print(f"Project state: {root / '.spd' / 'state.db'}")
            print(f"Check config: {root / '.spd' / 'config.json'}")
            print(f"Evidence: {root / '.spd' / 'evidence'}")
            print(f"Baseline version: {version or 'not frozen'}")
            print(f"Import summary: {'updated' if changed else 'unchanged'}")
            if raw.strip():
                print(f"Requirements={len(mapping['requirements'])} acceptance={len(mapping['acceptance'])} "
                      f"stages={len(mapping['stages'])} checks={len(mapping.get('checks', []))}")
            return 0
        db = connect(root)
        try:
            if args.command == 'status':
                value = get_status(root, db)
                with db:
                    db.execute('INSERT INTO audit_events(action,audit_json) VALUES (?,?)',
                               ('status query', audit(root, 'status query', str(root))))
                if args.as_json:
                    print(json.dumps(value, ensure_ascii=True, sort_keys=False, separators=(',', ':')))
                else:
                    print(render(root, db, value))
                return 0
            if args.command == 'check':
                base = current(db)
                if not base:
                    raise SPDException(4, 'No frozen baseline; run spd init with mapping')
                mapping = json.loads(base['mapping_json'])
                config = load_config(root, mapping)
                try:
                    results = execute(root, db, config, mapping)
                except CheckResults as exc:
                    for row in exc.results:
                        print_result(row)
                    print(f"Totals: PASS={sum(r['status']=='PASS' for r in exc.results)} FAIL={sum(r['status']=='FAIL' for r in exc.results)} BLOCKED={sum(r['status']=='BLOCKED' for r in exc.results)}", file=sys.stderr)
                    raise
                for row in results:
                    print_result(row)
                print(f"Totals: PASS={len(results)} FAIL=0 BLOCKED=0")
                return 0
        finally:
            db.close()
    except SPDException as exc:
        report_error(exc.code, str(exc), exc.reasons, json_query)
        return exc.code
    except PermissionError as exc:
        report_error(5, f'Permission/I/O error: {exc}', [str(exc)], json_query)
        return 5
    except OSError as exc:
        report_error(5, f'I/O error: {exc}', [str(exc)], json_query)
        return 5
    except Exception as exc:
        report_error(5, f'State/internal error: {exc}', [str(exc)], json_query)
        return 5
    return 0


def report_error(code, message, reasons, json_query):
    if json_query:
        print(json.dumps({'error': {'code': code, 'message': message, 'reasons': reasons}}, separators=(',', ':')))
    print(f'spd: {message}', file=sys.stderr)
    for reason in reasons:
        print(f'reason: {reason}', file=sys.stderr)


def print_result(row):
    print(f"{row['id']}: {row['status']} exit_code={row['exit_code']} run_id={row['run_id']} "
          f"stdout={row['stdout_path']} stderr={row['stderr_path']}" +
          (f" reason={row['reason']}" if row.get('reason') else ''))
