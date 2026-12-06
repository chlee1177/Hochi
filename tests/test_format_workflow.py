"""Exercise the organizer entry points and consent boundaries across file families."""
import codecs
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
from folder_organizer import Cancelled, FolderOrganizer, digest

ANSWER = json.dumps({'folder': ['검증'], 'reason': '테스트 자료', 'tags': [], 'summary': '', 'confidence': .9})


class FormatWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ai = Mock(return_value=ANSWER)
        self.engine = FolderOrganizer(self.root, ai=self.ai)

    def index(self):
        return {i['relative']: i for i in self.engine.analyze()['items']}

    def test_text_code_csv_and_json_keep_original_values(self):
        for name, data in [('표.csv', '성명,부서\n김명,연구'.encode('cp949')),
                           ('값.json', '{"장소":"서울"}'.encode('utf-32')),
                           ('analysis.R', codecs.BOM_UTF16_LE + 'count <- 2'.encode('utf-16-le')),
                           ('demo.swift', b'let count = 10')]:
            (self.root / name).write_bytes(data)
        self.assertTrue(all(i['selected'] for i in self.index().values()))
        payloads = {call.args[0][1]['text'] for call in self.ai.call_args_list}
        self.assertEqual(payloads, {'성명,부서\n김명,연구', '{"장소":"서울"}', 'count <- 2', 'let count = 10'})

    def test_media_and_design_stay_manual_even_in_filename_mode(self):
        self.engine.use_content = False
        for name in ('강의.mkv', '메모.flac', '도면.dwg', '설계.psd', 'installer.exe', 'backup.rar'):
            (self.root / name).write_bytes(b'opaque')
        rows = self.index()
        for row in rows.values():
            self.assertTrue(row['review_required'])
            self.assertFalse(row['selected'])
            with self.assertRaises(ValueError):
                self.engine.analyze_reviewed(row['relative'], allow_external=True)
        for name in ('강의.mkv', '메모.flac'):
            self.assertEqual(rows[name]['summary'], name)
        self.assertIn('6바이트', rows['도면.dwg']['summary'])
        self.assertIn('미지원', rows['backup.rar']['scope'])
        self.ai.assert_not_called()
        self.engine.edit_item('도면.dwg', '도면', '도면.dwg', True, approve_review=True)
        self.engine.apply(self.engine.plan['id'])
        self.assertEqual((self.engine.output / '도면/도면.dwg').read_bytes(), b'opaque')

    def test_transport_stream_or_typescript_by_packet_structure(self):
        (self.root / 'code.mts').write_text('export const seven = 7;')
        (self.root / 'recording.ts').write_bytes((b'G' + bytes(187)) * 4)
        items = self.index()
        self.assertEqual(items['recording.ts']['kind'], 'video')
        self.assertIn('영상', items['recording.ts']['file_type'])
        self.assertEqual(items['code.mts']['kind'], 'text')
        self.assertIn('export const', self.ai.call_args.args[0][1]['text'])
        self.ai.assert_called_once()

    def test_custom_terms_screen_extracted_sheet_or_archive_body_before_call(self):
        self.engine.sensitive_terms = ('project42',)
        (self.root / 'notes.txt').write_text('ＰＲＯＪＥＣＴ４２ draft', encoding='utf8')
        with zipfile.ZipFile(self.root / 'pack.zip', 'w') as package:
            package.writestr('memo.csv', 'pROJEct42,draft')
        rows = self.index()
        self.assertTrue(rows['notes.txt']['sensitive'])
        row = self.engine.analyze_archive_members('pack.zip', ['memo.csv'])
        self.assertTrue(row['sensitive'])
        self.ai.assert_not_called()
        self.engine.analyze_reviewed('pack.zip', allow_external=True)
        self.assertIn('pROJEct42', self.ai.call_args.args[0][1]['text'])
        self.ai.assert_called_once()

    def test_approval_bound_to_original_bytes_even_if_stat_preserved(self):
        path = self.root / '계약서.txt'
        path.write_bytes(b'v1')
        self.index()
        st = path.stat()
        path.write_bytes(b'v2')
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, '바뀌었'):
            self.engine.analyze_reviewed(path.name, allow_external=True)
        self.ai.assert_not_called()

    def test_zero_bytes_and_unreadable_nonempty_are_distinct(self):
        (self.root / 'empty.doc').write_bytes(b'')
        (self.root / 'damaged.doc').write_bytes(b'not a document')
        items = self.index()
        self.assertIn('0바이트', items['empty.doc']['skip_reason'])
        self.assertNotIn('0바이트', items['damaged.doc']['skip_reason'])
        self.ai.assert_not_called()

    def test_sha256_can_cancel_within_file(self):
        path = self.root / 'clip.mp4'
        path.write_bytes(b'video')
        event = threading.Event()
        event.set()
        with self.assertRaises(Cancelled):
            digest(path, event)
