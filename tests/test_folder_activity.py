"""Per-folder action history, plan notifications, and private data exclusions."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
from app_storage import AppStorage, StorageError
from drive_upload import DriveProblem, preview_upload
from folder_organizer import Cancelled, FolderOrganizer
from versions import VersionMonitor


class RecordingStore:
    def __init__(self, root):
        self.root = root
        self.events = []

    def add_event(self, kind, *, source, details):
        self.events.append((kind, source, dict(details)))


class FolderActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / 'project'
        self.root.mkdir()
        self.store = RecordingStore(self.root / 'AppData' / 'FileNest')
        self.store.root.mkdir(parents=True)
        self.engine = FolderOrganizer(self.root, storage=self.store, ai=lambda *_: json.dumps(
            {'folder': ['선택'], 'reason': '자료', 'tags': ['예시'], 'summary': '요약', 'confidence': 0.95}))
        self.monitor = VersionMonitor(self.engine)

    def events(self, kind):
        return [details for label, source, details in self.store.events if label == kind and source == str(self.root)]

    def test_empty_analysis_and_cancellation_do_not_drop_scan_history(self):
        with self.assertRaisesRegex(ValueError, '파일이 없습니다'):
            self.engine.analyze()
        self.assertEqual(self.events('폴더 스캔 완료'), [dict(files=0, skipped=0)])
        self.assertEqual(self.events('파일 분석 실패')[0]['files'], 0)
        self.assertEqual(self.events('파일 분석 실패')[0]['failed'], 1)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.engine.scan(cancel)
        self.assertEqual(self.events('폴더 스캔 취소')[0]['files'], 0)
        self.assertEqual(self.events('폴더 스캔 취소')[0]['failed'], 0)

    def test_partial_analysis_error_counts_without_file_names_or_error_text(self):
        (self.root / 'a-empty.txt').write_bytes(b'')
        (self.root / 'b-private.txt').write_text('personal body')
        private_detail = 'error with sensitive input'
        def provider_error(*args):
            raise RuntimeError(private_detail)
        self.engine.ai = provider_error
        with self.assertRaisesRegex(RuntimeError, private_detail):
            self.engine.analyze()
        failure, = self.events('파일 분석 실패')
        self.assertEqual((failure['files'], failure['processed'], failure['skipped'], failure['error_type']),
                         (2, 1, 1, 'RuntimeError'))
        history = json.dumps(self.store.events)
        for text in ('b-private.txt', 'personal body', private_detail):
            self.assertNotIn(text, history)

    def test_manual_checks_and_automatic_changes_only(self):
        self.monitor.refresh()
        self.assertEqual(self.events('버전 확인 완료')[0]['files'], 0)
        self.monitor.refresh(automatic=True)
        self.assertFalse(self.events('감시 변경 감지'))
        file = self.root / '자료'
        file.write_bytes(b'v1')
        self.monitor.refresh(automatic=True)
        self.monitor.refresh(automatic=True)
        file.write_bytes(b'updated')
        self.monitor.refresh(automatic=True)
        file = file.rename(self.root / '다른 이름')
        self.monitor.refresh(automatic=True)
        file.unlink()
        self.monitor.refresh(automatic=True)
        actions = self.events('감시 변경 감지')
        self.assertEqual([{k: v for k,v in event.items() if k in ('created','updated','renamed','removed') and v}
                          for event in actions], [{'created':1}, {'updated':1}, {'renamed':1}, {'removed':1}])
        self.assertTrue(all(event['automatic'] for event in actions))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.monitor.refresh(cancel, automatic=True)
        self.assertEqual(len(self.events('버전 확인 취소')), 1)

    def test_private_tree_is_excluded_even_when_user_selects_an_ancestor(self):
        (self.store.root / 'user-data.db').write_bytes(b'shared sample')
        (self.root / 'real-one.bin').write_bytes(b'shared sample')
        (self.root / 'real-two.bin').write_bytes(b'shared sample')
        planned_names = {record['relative'] for record in self.engine.scan()}
        self.assertEqual(planned_names, {'real-one.bin','real-two.bin'})
        self.assertEqual(set(self.engine.duplicates()[0]['files']), planned_names)
        self.assertEqual({Path(row['path']).name for row in self.monitor.refresh()}, planned_names)
        preview = preview_upload(self.root, exclude=self.store.root)
        self.assertFalse(any('FileNest' in d for d in preview.directories))
        self.assertNotIn('user-data.db', {Path(f.relative).name for f in preview.files})
        with self.assertRaisesRegex(DriveProblem, '데이터 폴더'):
            preview_upload(self.store.root, exclude=self.store.root)
        with self.assertRaisesRegex(ValueError, '데이터 폴더'):
            FolderOrganizer(self.store.root, storage=self.store)
        with self.assertRaisesRegex(ValueError, '데이터 폴더'):
            FolderOrganizer(self.root, output=self.store.root / 'outside-project', storage=self.store)
        with self.assertRaisesRegex(ValueError, '데이터 폴더'):
            self.engine.resolve_record(str(self.store.root / 'user-data.db'))

    def test_plan_hooks_run_after_project_lock_and_follow_committed_state(self):
        (self.root / 'a.txt').write_text('example')
        snapshots = []
        def observe(engine):
            with engine._locked():
                snapshots.append(deepcopy(engine.plan))
        self.engine.on_plan_changed = observe
        plan = self.engine.analyze()
        self.engine.skip_items(['a.txt'])
        self.engine.edit_item('a.txt', '예시', 'a.txt', True, approve_review=True)
        self.assertEqual(self.engine.apply(plan['id'])['held'], 0)
        self.assertEqual(snapshots[0]['items'][0]['status'], 'analyzed')
        self.assertEqual(snapshots[1]['items'][0]['status'], 'skipped')
        self.assertTrue(snapshots[2]['items'][0]['selected'])
        self.assertIsNone(snapshots[3])
        self.engine.undo()
        self.assertIsNone(snapshots[4])
        self.assertEqual(self.events('파일 이동 완료')[-1]['moves'], 1)
        self.assertEqual(self.events('이동 되돌리기 완료')[-1]['files'], 1)

    def test_real_storage_reopens_with_history_for_multiple_folders(self):
        store = AppStorage(self.store.root)
        second = self.base / '다른 폴더'
        second.mkdir()
        first = FolderOrganizer(self.root, storage=store)
        first.scan()
        other = FolderOrganizer(second, storage=store)
        (second / 'confidential.pdf').write_bytes(b'example bytes')
        VersionMonitor(other).refresh()
        reopened = AppStorage(self.store.root)
        self.assertEqual(set(reopened.recent_folders()), {str(self.root), str(second)})
        self.assertEqual(reopened.recent_events(self.root)[0]['details'], {'files': 0, 'skipped': 0})
        self.assertEqual(reopened.recent_events(second)[0]['details']['created'], 1)
        logs = ''.join(p.read_text(encoding='utf-8') for p in reopened.log_dir.glob('*.log'))
        self.assertIn('폴더 스캔 완료', logs)
        self.assertNotIn('confidential.pdf', logs)
        self.assertNotIn(str(second), logs)

    def test_failed_reanalysis_preserves_last_successful_draft(self):
        (self.root / 'sample.txt').write_text('test')
        history = []
        self.engine.on_plan_changed = lambda engine: history.append(deepcopy(engine.plan))
        self.engine.analyze()
        self.engine.edit_item('sample.txt', '수정', '사용자 편집.txt', True)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.engine.analyze(cancel=cancel)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]['items'][0]['new_name'], '사용자 편집.txt')

    def test_central_write_warning_preserves_completed_move_and_recovery(self):
        (self.root / 'a.txt').write_text('content')
        plan = self.engine.analyze()
        warnings = []
        def unavailable(*args, **kwargs):
            raise StorageError('저장 공간을 확인하세요.')
        self.engine.on_storage_warning = warnings.append
        self.engine.on_plan_changed = unavailable
        self.store.add_event = unavailable
        outcome = self.engine.apply(plan['id'])
        self.assertEqual(len(outcome['moves']), 1)
        self.assertIsNone(self.engine.plan)
        self.assertFalse((self.root / 'a.txt').exists())
        self.assertTrue(any('작업 이력' in text for text in warnings))
        self.assertTrue(any('검토 초안' in text for text in warnings))
        self.assertEqual(self.engine.undo(), 1)
        self.assertTrue((self.root / 'a.txt').exists())
        self.engine.on_storage_warning = None
        with self.assertRaises(StorageError):
            self.engine.scan()

    def test_invalidated_plan_after_recheck_clears_durable_draft(self):
        first = self.root / 'first.txt'
        first.write_bytes(b'one')
        history = []
        self.engine.on_plan_changed = lambda engine: history.append(deepcopy(engine.plan))
        plan = self.engine.analyze()
        first.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '바뀌'):
            self.engine.apply(plan['id'])
        self.assertIsNone(history[-1])
        self.assertEqual(self.events('파일 이동 실패')[0]['failed'], 1)
