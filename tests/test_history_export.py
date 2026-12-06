import codecs
import csv
from concurrent.futures import ThreadPoolExecutor
import errno
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
from history_export import export_history
from app_storage import AppStorage


def event(i=1):
    return {'created_at': '2026-12-03T18:21:05+09:00', 'kind': '스캔',
            'source': '/검토 폴더/업무', 'details': {'순번': i, '경로': ['회의,문서 "본문"\n(최종).txt']}}


class HistoryExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def read(self, path):
        with path.open(newline='', encoding='utf-8-sig') as source:
            return list(csv.reader(source))

    def test_stream_including_unicode_and_nested_details_exceeds_ui_window(self):
        path, count = export_history(self.root, (event(i) for i in range(1200)))
        self.assertEqual((path.parent, count), (self.root, 1200))
        self.assertTrue(path.read_bytes().startswith(codecs.BOM_UTF8))
        header, *rows = self.read(path)
        self.assertEqual(len(header), 4)
        self.assertEqual(len(rows), 1200)
        self.assertEqual(rows[-1][:3], [event()['created_at'], '스캔', '/검토 폴더/업무'])
        self.assertEqual(json.loads(rows[-1][3]), event(1199)['details'])

    def test_reopening_store_exports_only_the_chosen_source_and_keeps_runtime_separate(self):
        central = self.root / '앱 데이터'
        export_dir = self.root / '내보내기'
        export_dir.mkdir()
        source = self.root / '최근 원본'
        store = AppStorage(central)
        store.add_event('폴더 스캔 완료', source, {'files': 8})
        store.add_event('버전 확인 완료', self.root / '다른 원본', {'files': 3})
        store.add_event('감시 켜기', source)
        reopened = AppStorage(central)
        saved, count = export_history(export_dir, reopened.iter_events(source))
        rows = self.read(saved)[1:]
        self.assertEqual(count, 2)
        self.assertEqual([row[1] for row in rows], ['감시 켜기', '폴더 스캔 완료'])
        self.assertTrue(all(row[2] == str(source) for row in rows))
        self.assertEqual(json.loads(rows[1][3]), {'files': 8})
        self.assertEqual(list(export_dir.iterdir()), [saved])
        self.assertTrue(reopened.db_path.is_file())

    def test_spreadsheet_formula_prefixes_are_escaped_without_changing_ordinary_unicode(self):
        fields = ['=1+2', ' +4', '-3', '＠SUM(1)', '\ufeff\t=1', '\tplain', '\nnew', '한글 원본']
        path, _ = export_history(self.root, ({**event(), 'source': s} for s in fields))
        self.assertEqual([r[2] for r in self.read(path)[1:]], ["'" + s for s in fields[:-1]] + fields[-1:])

    def test_generator_or_write_failure_does_not_publish_partial_file(self):
        def broken():
            yield event()
            raise OSError('읽기 실패')
        with self.assertRaisesRegex(OSError, '읽기 실패'):
            export_history(self.root, broken())
        self.assertEqual(list(self.root.iterdir()), [])
        with patch('history_export.os.fsync', side_effect=OSError('저장 실패')):
            with self.assertRaisesRegex(OSError, '저장 실패'):
                export_history(self.root, [event()])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cancellation_removes_temporary_and_closes_source_cursor(self):
        cancel, closed = Event(), Event()
        def events():
            try:
                yield event()
                cancel.set()
                yield event()
            finally:
                closed.set()
        with self.assertRaisesRegex(InterruptedError, '취소'):
            export_history(self.root, events(), cancel=cancel)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(closed.is_set())

    def test_empty_and_simultaneous_exports_use_distinct_complete_files(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: export_history(self.root, []), range(4)))
        self.assertEqual(len({path for path, _ in results}), 4)
        for path, count in results:
            self.assertEqual(count, 0)
            self.assertEqual(len(self.read(path)), 1)

    def test_existing_csv_remains_intact_even_when_name_collides(self):
        from datetime import datetime
        previous = self.root / ('FileNest-기록-20261203-120000-' + UUID(int=1).hex + '.csv')
        previous.write_bytes(b'keep')
        with patch('history_export.datetime') as clock, \
             patch('history_export.uuid.uuid4', side_effect=[UUID(int=1), UUID(int=2)]):
            clock.now.return_value = datetime(2026, 12, 3, 12, 0)
            path, _ = export_history(self.root, [event()])
        self.assertEqual(previous.read_bytes(), b'keep')
        self.assertNotEqual(path, previous)

    @unittest.skipIf(sys.platform == 'win32', 'POSIX filesystem fallback')
    def test_export_to_volume_without_hard_links(self):
        with patch('history_export.os.link', side_effect=OSError(errno.ENOTSUP, 'no hard links')):
            path, count = export_history(self.root, [event()])
        self.assertEqual(count, 1)
        self.assertEqual(len(self.read(path)), 2)
        self.assertEqual(list(self.root.iterdir()), [path])


if __name__ == '__main__':
    unittest.main()
