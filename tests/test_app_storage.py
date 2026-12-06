"""Central SQLite state, isolated test directories, cross-process log delivery."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / 'file-organizer'
sys.path.insert(0, str(APP))
from app_storage import APPLICATION_ID, SCHEMA_VERSION, AppStorage, StorageError


class StorageTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.root = self.base / 'FileNest 자료'
        self.source = self.base / '프로젝트'

    def test_two_sessions_settings_sources_drafts_and_history(self):
        first = AppStorage(self.root)
        self.assertEqual(first.db_path, self.root / 'db' / 'FileNest.sqlite3')
        self.assertTrue(first.log_dir.is_dir())
        first.save_settings({'recursive': True, 'provider': 'codex', 'sensitive_terms': '경비'})
        first.save_project_settings(self.source, {'quiet_days': 8, 'monitor_enabled': True})
        first.remember_folder(self.source, make_current=True)
        first.save_draft(self.source, self.base / '정리', {'items': [{'selected': True}]})
        first.add_event('파일 이동 완료', self.source, {'moves': 2})
        second = AppStorage(self.root)
        self.assertEqual(second.load_settings(), {'recursive': True, 'provider': 'codex',
                         'sensitive_terms': '경비', 'last_folder': str(self.source)})
        self.assertEqual(second.load_project_settings(self.source / '..' / self.source.name),
                         {'quiet_days': 8, 'monitor_enabled': True})
        self.assertEqual(second.load_project_settings(self.base / 'other'), {})
        self.assertEqual(second.recent_folders(), [str(self.source)])
        self.assertEqual(second.recent_events(self.source)[0]['details'], {'moves': 2})
        self.assertEqual(second.load_draft(self.source, self.base / '정리'), {'items': [{'selected': True}]})
        self.assertIsNone(second.load_draft(self.source, self.base / 'other'))
        second.delete_draft(self.source, self.base / '정리')
        self.assertIsNone(first.load_draft(self.source, self.base / '정리'))
        second.save_settings({'provider': 'claude'})
        self.assertTrue(first.load_settings()['recursive'])
        self.assertEqual(first.load_settings()['provider'], 'claude')

    def test_private_keys_fail_entire_update(self):
        store = AppStorage(self.root)
        store.save_settings({'provider': 'ollama'})
        for name in ('apiKey', 'refresh_token', 'clientSecret', 'password', 'credentials'):
            with self.subTest(key=name), self.assertRaises(StorageError):
                store.save_settings({'provider': 'claude', 'other': {name: 'redact'}})
        self.assertEqual(store.load_settings(), {'provider': 'ollama'})

    def test_local_midnight_rotation_private_logs_and_error_class(self):
        store = AppStorage(self.root)
        with patch('app_storage._now', return_value=datetime(2026, 12, 3, 23, 59, tzinfo=timezone.utc)):
            store.log_event('앱 시작', self.source)
        with patch('app_storage._now', return_value=datetime(2026, 12, 4, 0, 1, tzinfo=timezone.utc)):
            store.add_event('파일 분석 실패', self.source, {'files': 2, 'moves': ['secret original'],
                            'automatic': False, 'error_type': 'UnicodeDecodeError', 'key': 'private',
                            'message': 'private', 'originals': ['secret original']})
            store.log_event('앱 종료')
        dec3 = json.loads((store.log_dir / '2026-12-03.log').read_text('utf-8').strip())
        self.assertEqual(dec3['kind'], '앱 시작')
        dec4 = (store.log_dir / '2026-12-04.log').read_text('utf-8')
        self.assertNotIn('secret', dec4)
        self.assertNotIn('private', dec4)
        self.assertNotIn(str(self.source), dec4)
        events = list(store.iter_events(self.source))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['details'], {'files': 2, 'moves': 1, 'automatic': False, 'error_type': 'UnicodeDecodeError'})
        self.assertEqual([json.loads(s)['kind'] for s in dec4.splitlines()], ['파일 분석 실패', '앱 종료'])

    def test_history_search_by_workspace_and_order(self):
        store = AppStorage(self.root)
        other = self.base / 'other'
        store.add_event('검사', other)
        store.add_event('분석', self.source)
        store.add_event('이동', other)
        self.assertEqual([r['kind'] for r in store.iter_events()], ['이동', '분석', '검사'])
        self.assertEqual([r['kind'] for r in store.iter_events(other)], ['이동', '검사'])
        self.assertEqual(len(store.recent_events(limit=1)), 1)
        self.assertEqual(store.recent_folders(), [str(other), str(self.source)])

    def test_concurrent_independent_processes_share_state_and_logs(self):
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from app_storage import AppStorage
store = AppStorage(sys.argv[2])
key = sys.argv[3]
for n in range(12):
    store.save_settings({key: n})
    store.add_event('파일 분석 완료', Path(sys.argv[2]).parent / key, {'files': n})
"""
        procs = [subprocess.Popen([sys.executable, '-c', script, str(APP), str(self.root), name],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for name in ('first', 'second')]
        for proc in procs:
            _, error = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, error.decode('utf-8', 'replace'))
        store = AppStorage(self.root)
        self.assertEqual(store.load_settings(), {'first': 11, 'second': 11})
        self.assertEqual(len(store.recent_events()), 24)
        rows = [json.loads(row) for day in store.log_dir.glob('*.log')
                for row in day.read_text('utf-8').splitlines()]
        self.assertEqual(len(rows), 24)
        self.assertEqual(len({row['id'] for row in rows}), 24)

    def test_replays_pending_log_after_write_failure_only_once(self):
        store = AppStorage(self.root)
        day = datetime(2026, 12, 5, 14, 0, tzinfo=timezone.utc)
        with patch('app_storage._now', return_value=day), patch.object(store, '_flush_logs', side_effect=StorageError('full')):
            with self.assertRaises(StorageError):
                store.add_event('새 이벤트', self.source, {'files': 3})
        with sqlite3.connect(store.db_path) as db:
            (expected,) = db.execute('SELECT entry FROM pending_logs').fetchone()
        daily = store.log_dir / '2026-12-05.log'
        # Interrupted after writing part of one line. Recover without duplication.
        daily.write_bytes(expected.encode('utf-8')[:16])
        reopened = AppStorage(self.root)
        self.assertEqual(daily.read_bytes(), (expected + '\n').encode('utf-8'))
        self.assertEqual(len(reopened.recent_events()), 1)
        # Crash after fully writing the line but before acknowledging delivery.
        with sqlite3.connect(store.db_path) as db:
            db.execute('INSERT INTO pending_logs(uid,day,entry) VALUES(?,?,?)',
                       (json.loads(expected)['id'], '2026-12-05', expected))
        AppStorage(self.root)
        self.assertEqual(daily.read_bytes(), (expected + '\n').encode('utf-8'))

    def test_foreign_newer_and_corrupt_databases_are_preserved(self):
        dbpath = self.root / 'db' / 'FileNest.sqlite3'
        dbpath.parent.mkdir(parents=True)
        with sqlite3.connect(dbpath) as db:
            db.execute('CREATE TABLE unrelated(keep TEXT)')
        before = dbpath.read_bytes()
        with self.assertRaisesRegex(StorageError, '다른 데이터 폴더'):
            AppStorage(self.root)
        self.assertEqual(dbpath.read_bytes(), before)
        with sqlite3.connect(dbpath) as db:
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION + 1}')
        with self.assertRaisesRegex(StorageError, '새 버전'):
            AppStorage(self.root)
        dbpath.write_bytes(b'not a database')
        with self.assertRaises(StorageError):
            AppStorage(self.root)
        self.assertEqual(dbpath.read_bytes(), b'not a database')

    def test_invalid_location_and_env_override(self):
        with patch.dict(os.environ, {'FILENEST_DATA_DIR': str(self.root)}):
            self.assertEqual(AppStorage().root, self.root)
            self.assertEqual(AppStorage(self.base).root, self.base)
            with self.assertRaisesRegex(StorageError, '절대 경로'):
                AppStorage('relative')
        file = self.base / 'regular'
        file.write_text('keep')
        with self.assertRaises(StorageError):
            AppStorage(file)
        self.assertEqual(file.read_text(), 'keep')

    def test_reject_symlink_database(self):
        dbpath = self.root / 'db' / 'FileNest.sqlite3'
        dbpath.parent.mkdir(parents=True)
        target = self.base / 'keep'
        target.write_text('original')
        try:
            dbpath.symlink_to(target)
        except OSError:
            self.skipTest('symlinks unavailable')
        with self.assertRaises(StorageError):
            AppStorage(self.root)
        self.assertEqual(target.read_text(), 'original')


if __name__ == '__main__':
    unittest.main()
