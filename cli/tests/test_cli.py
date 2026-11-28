import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, PYTHONPATH=str(CLI))


def mapping(command=None):
    checks = []
    check_ids = []
    if command:
        checks = [{'id': 'test', 'revision': 1, 'command': command, 'acceptance_ids': ['AC-001'],
                   'required': True, 'smoke': False}]
        check_ids = ['test']
    return {
        'baseline': {'version': '1', 'frozen_at': '2026-11-28T00:00:00Z', 'source': 'user'},
        'requirements': [{'id': 'R-001', 'revision': 1, 'text': 'Works', 'deliverables': ['tool'],
                          'acceptance_ids': ['AC-001'], 'stage_ids': ['S1'], 'source': 'request'}],
        'acceptance': [{'id': 'AC-001', 'revision': 1, 'requirement_ids': ['R-001'], 'stage_ids': ['S1'],
                        'operation': 'run check', 'inputs': [], 'expected': 'exit zero', 'threshold': 'N/A: exit code',
                        'evidence_source': 'check log', 'logic_locations': ['src/main.py'], 'check_ids': check_ids,
                        **({'blocked_reason': 'check not configured'} if not command else {})}],
        'stages': [{'id': 'S1', 'revision': 1, 'name': 'Core', 'goal': 'Works', 'inputs': [], 'tasks': ['run'],
                    'deliverables': ['tool'], 'dependencies': [], 'acceptance_ids': ['AC-001'],
                    'exit_criteria': 'AC-001', 'high_risk': False, 'state': '进行中'}],
        'checks': checks, 'decisions': []}


def invoke(root, *args, data=None):
    return subprocess.run([sys.executable, '-m', 'spd', *args], cwd=root, env=ENV,
                          input=(json.dumps(data) if data is not None else ''), text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'src').mkdir()
        (self.root / 'src/main.py').write_text('initial\n')

    def tearDown(self):
        self.temp.cleanup()

    def init(self, value=None):
        return invoke(self.root, 'init', data=value or mapping())

    def db(self):
        import sqlite3
        db = sqlite3.connect(self.root / '.spd/state.db')
        db.row_factory = sqlite3.Row
        return db

    def assert_log_hashes(self, root, row):
        hashes = json.loads(row['log_hashes_json'])
        for stream in ('stdout', 'stderr'):
            path = root / row[f'{stream}_path']
            self.assertTrue(path.is_file())
            self.assertEqual(hashes[stream], hashlib.sha256(path.read_bytes()).hexdigest())
        if row['fingerprint_manifest_path']:
            self.assertEqual(hashes['fingerprint_manifest'], hashlib.sha256(
                (root / row['fingerprint_manifest_path']).read_bytes()).hexdigest())

    def execute_blocked(self, value):
        from spd.checks import CheckResults, execute
        from spd.mapping import config_for
        with self.db() as db:
            with self.assertRaises(CheckResults) as caught:
                execute(self.root, db, config_for(value), value)
            row = db.execute('select * from check_runs order by rowid desc limit 1').fetchone()
        self.assertEqual(row['status'], 'BLOCKED')
        return caught.exception, row

    def test_init_idempotent_and_empty_directories(self):
        result = self.init(mapping([sys.executable, '-c', 'pass']))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / '.spd/state.db').is_file())
        self.assertTrue((self.root / '.spd/config.json').is_file())
        self.assertTrue((self.root / '.spd/evidence').is_dir())
        with self.db() as db:
            self.assertEqual(db.execute('select count(*) from requirements').fetchone()[0], 1)
            version = db.execute("select value from metadata where key='current_baseline'").fetchone()[0]
        self.assertEqual(invoke(self.root, 'check').returncode, 0)
        result = self.init(mapping([sys.executable, '-c', 'pass']))
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.db() as db:
            self.assertEqual(db.execute('select count(*) from check_runs').fetchone()[0], 1)
            self.assertEqual(db.execute("select value from metadata where key='current_baseline'").fetchone()[0], version)

    def test_changed_mapping_requires_decision_then_keeps_history(self):
        self.assertEqual(self.init().returncode, 0)
        changed = mapping()
        changed['requirements'][0]['text'] = 'Changed'
        result = self.init(changed)
        self.assertEqual(result.returncode, 2)
        self.assertIn('decision record', result.stderr)
        with self.db() as db:
            self.assertEqual(db.execute('select count(*) from baselines').fetchone()[0], 1)
            self.assertEqual(db.execute('select text from requirements').fetchone()[0], 'Works')
        changed['baseline']['version'] = '2'
        changed['decisions'] = [{'date': '2026-11-28', 'change': 'revise text', 'source': 'user', 'reason': 'clarified',
                                 'affected_requirement_ids': ['R-001'], 'affected_stage_ids': ['S1'],
                                 'before': {'text': 'Works'}, 'after': {'text': 'Changed'}}]
        result = self.init(changed)
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.db() as db:
            self.assertEqual(db.execute('select count(*) from baselines').fetchone()[0], 2)
            self.assertEqual(db.execute("select text from requirements where baseline_version='1'").fetchone()[0], 'Works')
            self.assertEqual(db.execute("select text from requirements where baseline_version='2'").fetchone()[0], 'Changed')

    def test_invalid_mapping_cases(self):
        self.assertEqual(self.init({'acceptance': []}).returncode, 2)
        dangling = mapping()
        dangling['acceptance'][0]['stage_ids'] = ['S9']
        self.assertEqual(self.init(dangling).returncode, 2)
        cycle = mapping()
        cycle['stages'][0]['dependencies'] = ['S1']
        result = self.init(cycle)
        self.assertEqual(result.returncode, 2)
        self.assertIn('cyclic', result.stderr)

    def test_status_contract_and_uninitialized(self):
        self.assertEqual(invoke(self.root, 'status').returncode, 4)
        error = invoke(self.root, 'status', '--json')
        self.assertEqual(error.returncode, 4)
        self.assertEqual(set(json.loads(error.stdout)), {'error'})
        self.assertEqual(self.init().returncode, 0)
        result = invoke(self.root, 'status', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(set(value), {'schema_version', 'tool_version', 'project_root', 'mode', 'baseline', 'fingerprint',
                                      'current_stage_id', 'stages', 'requirements', 'acceptance', 'checks', 'issues',
                                      'decisions', 'pending_decisions', 'next_step', 'gate_enforcement'})
        self.assertFalse(value['gate_enforcement'])
        self.assertFalse(value['stages'][0]['gate']['implemented'])

    def test_check_order_status_logs_and_truncation(self):
        value = mapping([sys.executable, '-c', "import sys; sys.stdout.write('x'*20000)"])
        second = {'id': 'fail', 'revision': 1, 'command': [sys.executable, '-c', 'import sys; sys.exit(7)'],
                  'acceptance_ids': ['AC-001'], 'required': False, 'smoke': False}
        value['checks'].append(second); value['acceptance'][0]['check_ids'].append('fail')
        result = self.init(value)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = invoke(self.root, 'check')
        self.assertEqual(result.returncode, 1, result.stderr)
        with self.db() as db:
            rows = db.execute('select * from check_runs order by rowid').fetchall()
            self.assertEqual([r['status'] for r in rows], ['PASS', 'FAIL'])
            self.assertEqual([r['exit_code'] for r in rows], [0, 7])
            self.assertLessEqual(len(rows[0]['stdout_tail']), 16 * 1024)
            self.assertEqual(rows[0]['stdout_truncated'], 1)
            for row in rows:
                self.assert_log_hashes(self.root, row)

    def test_no_checks_and_missing_executable(self):
        self.assertEqual(self.init().returncode, 0)
        self.assertNotEqual(invoke(self.root, 'check').returncode, 0)
        value = mapping(['spd-tool-that-does-not-exist-xyz'])
        other = tempfile.TemporaryDirectory()
        try:
            root = Path(other.name)
            (root / 'input').write_text('x')
            self.assertEqual(invoke(root, 'init', data=value).returncode, 0)
            result = invoke(root, 'check')
            self.assertEqual(result.returncode, 3)
            with sqlite3_connect(root / '.spd/state.db') as db:
                db.row_factory = __import__('sqlite3').Row
                row = db.execute('select * from check_runs').fetchone()
                self.assertEqual(row['status'], 'BLOCKED')
                self.assert_log_hashes(root, row)
                self.assertEqual((root / row['stdout_path']).read_bytes(), b'')
                self.assertEqual((root / row['stderr_path']).read_bytes(), b'')
        finally:
            other.cleanup()

    def test_blocked_before_fingerprint_has_empty_logs(self):
        from spd.mapping import SPDException
        value = mapping([sys.executable, '-c', 'pass'])
        self.assertEqual(self.init(value).returncode, 0)
        with mock.patch('spd.checks.fingerprint', side_effect=SPDException(3, 'Unreadable input')):
            error, row = self.execute_blocked(value)
        self.assertEqual(error.code, 3)
        self.assert_log_hashes(self.root, row)
        self.assertEqual((self.root / row['stdout_path']).read_bytes(), b'')
        self.assertEqual((self.root / row['stderr_path']).read_bytes(), b'')

    def test_permission_and_dependency_launch_failures_have_logs(self):
        value = mapping([sys.executable, '-c', 'pass'])
        self.assertEqual(self.init(value).returncode, 0)
        for failure in (PermissionError('Not executable'), OSError('Dependency unavailable')):
            with self.subTest(failure=str(failure)):
                with mock.patch('spd.checks.subprocess.Popen', side_effect=failure):
                    error, row = self.execute_blocked(value)
                self.assertEqual(error.code, 3)
                self.assert_log_hashes(self.root, row)

    @unittest.skipUnless(os.name == 'posix', 'SIGINT fixture requires POSIX')
    def test_interrupted_run_preserves_output_and_hashes(self):
        value = mapping([sys.executable, '-c',
                         'import os, signal, time; os.write(1, b"partial stdout\\n"); '
                         'os.write(2, b"partial stderr\\n"); '
                         'os.kill(os.getppid(), signal.SIGINT); time.sleep(10)'])
        self.assertEqual(self.init(value).returncode, 0)
        result = invoke(self.root, 'check')
        self.assertEqual(result.returncode, 3, result.stderr)
        with self.db() as db:
            row = db.execute('select * from check_runs').fetchone()
        self.assertEqual(row['status'], 'BLOCKED')
        self.assertIn('Interrupted', row['reason'])
        self.assert_log_hashes(self.root, row)
        self.assertEqual((self.root / row['stdout_path']).read_bytes(), b'partial stdout\n')
        self.assertEqual((self.root / row['stderr_path']).read_bytes(), b'partial stderr\n')

    def test_partial_log_write_hashes_saved_bytes(self):
        from spd.checks import drain
        value = mapping([sys.executable, '-c', 'import os; os.write(1, b"abcdefgh")'])
        self.assertEqual(self.init(value).returncode, 0)

        class PartialWriter:
            def __init__(self, target):
                self.target = target

            def write(self, data):
                self.target.write(data[:3])
                self.target.flush()
                raise OSError('simulated disk full')

            def flush(self):
                self.target.flush()

            def fileno(self):
                return self.target.fileno()

        def partial_drain(pipe, target, result):
            drain(pipe, PartialWriter(target), result)

        with mock.patch('spd.checks.drain', side_effect=partial_drain):
            error, row = self.execute_blocked(value)
        self.assertEqual(error.code, 5)
        self.assertIn('simulated disk full', row['reason'])
        self.assert_log_hashes(self.root, row)
        self.assertEqual((self.root / row['stdout_path']).read_bytes(), b'abc')

    def test_unreadable_log_records_hash_failure_reason(self):
        value = mapping([sys.executable, '-c', 'print("ok")'])
        self.assertEqual(self.init(value).returncode, 0)
        original_open = Path.open

        def deny_read(path, mode='r', *args, **kwargs):
            if path.name == 'stdout.log' and mode == 'rb':
                raise PermissionError('simulated unreadable log')
            return original_open(path, mode, *args, **kwargs)

        with mock.patch.object(Path, 'open', deny_read):
            error, row = self.execute_blocked(value)
        self.assertEqual(error.code, 5)
        self.assertIsNone(json.loads(row['log_hashes_json'])['stdout'])
        self.assertIn('simulated unreadable log', row['reason'])
        self.assertIn('stdout', row['reason'])
        self.assertTrue((self.root / row['stdout_path']).is_file())
        self.assertEqual((self.root / row['stdout_path']).read_bytes(), b'ok\n')

    def test_fingerprint_change_stales_pass(self):
        self.assertEqual(self.init(mapping([sys.executable, '-c', 'pass'])).returncode, 0)
        self.assertEqual(invoke(self.root, 'check').returncode, 0)
        before = json.loads(invoke(self.root, 'status', '--json').stdout)
        self.assertEqual(before['acceptance'][0]['status'], 'PASS')
        (self.root / 'src/main.py').write_text('changed\n')
        after = json.loads(invoke(self.root, 'status', '--json').stdout)
        self.assertNotEqual(before['fingerprint'], after['fingerprint'])
        self.assertTrue(after['acceptance'][0]['stale'])
        self.assertIn('fingerprint changed', after['acceptance'][0]['stale_reason'])

    def test_git_fingerprint_tracks_worktree_content(self):
        if not shutil.which('git'):
            self.skipTest('git unavailable; no-git fingerprint path is covered by other tests')
        def git(*args):
            return subprocess.run(['git', '-C', str(self.root), *args], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, check=True)
        git('init', '-q')
        git('config', 'user.email', 'spd-test@example.invalid')
        git('config', 'user.name', 'SPD Test')
        git('add', 'src/main.py')
        git('commit', '-qm', 'fixture')
        from spd.fingerprint import fingerprint
        first = fingerprint(self.root)
        (self.root / 'src/main.py').write_text('tracked file changed\n')
        second = fingerprint(self.root)
        self.assertEqual(first['kind'], 'git')
        self.assertNotEqual(first['dirty_hash'], second['dirty_hash'])

    def test_end_to_end_pass(self):
        self.assertEqual(self.init(mapping([sys.executable, '-c', 'print("ok")'])).returncode, 0)
        self.assertEqual(invoke(self.root, 'check').returncode, 0)
        value = json.loads(invoke(self.root, 'status', '--json').stdout)
        self.assertEqual(value['acceptance'][0]['status'], 'PASS')
        self.assertTrue(value['acceptance'][0]['evidence_run_ids'])


def sqlite3_connect(path):
    import sqlite3
    return sqlite3.connect(path)


if __name__ == '__main__':
    unittest.main()
