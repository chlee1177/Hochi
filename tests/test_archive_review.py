import bz2
import gzip
import io
import lzma
from pathlib import Path
import stat
import struct
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
import archive_review as ar


def read_text(path):
    return [{'type': 'input_text', 'text': path.read_text(encoding='utf-8')}], '텍스트'


class ArchiveReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def zip(self, values):
        path = self.folder / '자료.ZIP'
        with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, value in values:
                archive.writestr(name, value)
        return path

    def test_inventory_and_selection_never_read_unselected_zip_entries(self):
        path = self.zip([('팀/기록.csv', '회의록'), ('private/secret.txt', '개인 정보')])
        with patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError('listing extracted a member')):
            self.assertEqual([m.name for m in ar.list_archive(path)], ['팀/기록.csv', 'private/secret.txt'])
        opened = []
        orig = zipfile.ZipFile.open

        def track(archive, info, *args, **kwargs):
            opened.append(info.filename)
            return orig(archive, info, *args, **kwargs)

        paths = []
        def inspect(temp):
            paths.append(temp)
            self.assertEqual(temp.suffix, '.csv')
            self.assertEqual(temp.name, 'item.csv')
            return read_text(temp)

        with patch.object(zipfile.ZipFile, 'open', track):
            parts, scope = ar.selected_member_evidence(path, ['팀/기록.csv'], inspect)
        self.assertEqual(opened, ['팀/기록.csv'])
        self.assertEqual(parts, [{'type': 'input_text', 'text': '[팀/기록.csv]\n회의록'}])
        self.assertIn('1개', scope)
        self.assertFalse(paths[0].exists())

    def test_lists_unsafe_entries_but_refuses_to_read_them(self):
        link = zipfile.ZipInfo('링크.txt')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            path = self.zip([('../a', ''), ('/abs', ''), ('sub\\abs', ''), ('file:stream', ''),
                             ('data.zip', ''), ('dup', 'x'), ('dup', 'y'), ('g/', ''), (link, '../a')])
        rows = ar.list_archive(path)
        self.assertTrue(all(row.reason for row in rows))
        for row in rows:
            with self.subTest(name=row.name), self.assertRaises(ar.ArchiveIssue):
                ar.selected_member_evidence(path, [row.name], self.fail)

    def test_duplicate_missing_empty_and_quantity_checked_before_extraction(self):
        path = self.zip([('a', '')])
        for names in (['missing'], [], ['a', 'a'], list(map(str, range(ar.MAX_SELECTED + 1)))):
            with self.subTest(names=names), self.assertRaises(ar.ArchiveIssue):
                ar.selected_member_evidence(path, names, self.fail)

    def test_encrypted_and_size_limits(self):
        path = self.zip([('a.txt', 'a' * 30)])
        blob = bytearray(path.read_bytes())
        central = blob.index(b'PK\x01\x02')
        blob[central + 8] |= 1
        blob[6] |= 1
        path.write_bytes(blob)
        self.assertIn('암호화', ar.list_archive(path)[0].reason)
        with self.assertRaisesRegex(ar.ArchiveIssue, '암호화'):
            ar.selected_member_evidence(path, ['a.txt'], self.fail)
        path = self.zip([('a.txt', 'a' * 30)])
        with patch.object(ar, 'MAX_MEMBER', 10):
            self.assertIn('크기', ar.list_archive(path)[0].reason)
        with patch.object(ar, 'MAX_SELECTED_BYTES', 10), self.assertRaises(ar.ArchiveIssue):
            ar.selected_member_evidence(path, ['a.txt'], self.fail)
        with patch.object(ar, 'MAX_ARCHIVE', 10), self.assertRaises(ar.ArchiveIssue):
            ar.list_archive(path)

    def test_corrupt_zip_count_and_bad_crc_are_single_archive_errors(self):
        path = self.zip([('a.txt', '123')])
        blob = bytearray(path.read_bytes())
        central = blob.index(b'PK\x01\x02')
        blob[central + 16] ^= 1
        path.write_bytes(blob)
        with self.assertRaises(ar.ArchiveIssue):
            ar.selected_member_evidence(path, ['a.txt'], read_text)
        end = blob.index(b'PK\x05\x06')
        struct.pack_into('<2H', blob, end + 8, 0, 0)
        path.write_bytes(blob)
        with self.assertRaises(ar.ArchiveIssue):
            ar.list_archive(path)

    def tar_bytes(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            for name, raw in (('./맑음/a.txt', b'hello'), ('excluded.txt', b'private')):
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                archive.addfile(info, io.BytesIO(raw))
            link = tarfile.TarInfo('link')
            link.type = tarfile.LNKTYPE
            link.linkname = 'excluded.txt'
            archive.addfile(link)
        return data.getvalue()

    def test_standard_tar_families_and_link_rejection(self):
        raw = self.tar_bytes()
        for suffix, compress in (('.tar', bytes), ('.tgz', gzip.compress), ('.tar.bz2', bz2.compress),
                                 ('.tar.xz', lzma.compress)):
            with self.subTest(suffix=suffix):
                path = self.folder / ('archive' + suffix)
                path.write_bytes(compress(raw))
                members = ar.list_archive(path)
                self.assertFalse(members[0].reason)
                self.assertIn('링크', members[-1].reason)
                parts, _ = ar.selected_member_evidence(path, ['./맑음/a.txt'], read_text)
                self.assertEqual(parts[0]['text'], '[./맑음/a.txt]\nhello')

    def test_compressed_tar_budget_and_cancel(self):
        path = self.folder / 'fixture.tgz'
        path.write_bytes(gzip.compress(self.tar_bytes()))
        with patch.object(ar, 'MAX_TAR_BYTES', 1024), self.assertRaises(ar.ArchiveIssue):
            ar.list_archive(path)
        stop = threading.Event()
        stop.set()
        with self.assertRaisesRegex(ar.ArchiveIssue, '취소'):
            ar.list_archive(path, cancel=stop)

    def test_unsupported_formats_and_content_are_explained(self):
        path = self.folder / '2.7z'
        path.touch()
        self.assertTrue(ar.is_archive(path))
        with self.assertRaisesRegex(ar.ArchiveIssue, '미지원'):
            ar.list_archive(path)
        path = self.zip([('photo.png', 'image bytes')])
        with self.assertRaisesRegex(ar.ArchiveIssue, '글자'):
            ar.selected_member_evidence(path, ['photo.png'], lambda _: ([{'type': 'input_image'}], '이미지'))

    def test_metadata_items_and_cancelled_extractor_kept_local(self):
        path = self.zip([('a.txt', 'hello'), ('song.mp3', 'audio'), ('run.exe', 'exe')])
        rows = ar.list_archive(path)
        self.assertFalse(rows[0].reason)
        self.assertTrue(all('분석 제외' in row.reason for row in rows[1:]))
        class LocalCancel(ValueError):
            pass
        def cancelled(_):
            raise LocalCancel('중단')
        with self.assertRaises(LocalCancel):
            ar.selected_member_evidence(path, ['a.txt'], cancelled)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(ar.ArchiveCancelled):
            ar.selected_member_evidence(path, ['a.txt'], self.fail, cancel=stop)

    def test_engine_inventory_member_selection_and_sensitive_approval_are_separate(self):
        import json
        from unittest.mock import Mock
        from folder_organizer import FolderOrganizer
        ai = Mock(return_value=json.dumps({'folder': ['업무'], 'reason': '문서', 'summary': '회의록',
                                           'tags': ['회의'], 'confidence': 0.9}))
        path = self.zip([('회의.txt', '월요일 안건'), ('급여/기록.csv', '명세서'),
                         ('제외.txt', '제외한 파일의 내용')])
        engine = FolderOrganizer(self.folder, ai=ai)
        item = engine.analyze()['items'][0]
        self.assertTrue(item['review_required'])
        self.assertEqual(len(engine.archive_inventory(path.name)), 3)
        ai.assert_not_called()
        item = engine.analyze_archive_members(path.name, ['급여/기록.csv'])
        self.assertTrue(item['sensitive'])
        ai.assert_not_called()
        engine.analyze_reviewed(path.name, allow_external=True)
        request = json.dumps(ai.call_args.args[0], ensure_ascii=False)
        self.assertIn('명세서', request)
        self.assertNotIn('월요일', request)
        self.assertNotIn('제외', request)
        self.assertEqual(ai.call_count, 1)
        item = engine.analyze_archive_members(path.name, ['회의.txt'])
        request = json.dumps(ai.call_args.args[0], ensure_ascii=False)
        self.assertIn('월요일 안건', request)
        self.assertNotIn('급여', request)
        self.assertFalse(item['approved_move'])
        self.assertTrue(path.exists())
