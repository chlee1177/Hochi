"""Exercise document readers with local, generated Office and Hangul documents."""
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
from document_extract import DocumentIssue, OLE_MAGIC, extract_document


class Streams(dict):
    """Expose named binary streams at the olefile boundary."""
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def exists(self, name):
        return name in self

    def get_size(self, name):
        return len(self['/'.join(name) if isinstance(name, list) else name])

    def openstream(self, name):
        return io.BytesIO(self['/'.join(name) if isinstance(name, list) else name])

    def listdir(self):
        return [name.split('/') for name in self]


class DocumentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def package(self, suffix, entries):
        path = self.root / ('회의' + suffix)
        with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return path

    def binary(self, suffix, streams):
        path = self.root / ('회의' + suffix)
        path.write_bytes(OLE_MAGIC)
        with patch('olefile.OleFileIO', return_value=Streams(streams)):
            return extract_document(path)

    def test_docx_preserves_runs_and_paragraphs_without_embedded_content(self):
        path = self.package('.docx', {'word/document.xml': '<d><p><t>공</t><t>문</t></p><p><t>새 문단</t></p></d>',
                                     'word/embeddings/data.xml': '<t>hidden attachment</t>'})
        self.assertEqual(extract_document(path), '공문\n새 문단')

    def test_xlsx_relationship_order_shared_strings_values_and_external_relationship(self):
        path = self.package('.xlsx', {
            'xl/workbook.xml': '<book xmlns:r="urn:rel"><sheet name="둘" r:id="r2"/><sheet name="하나" r:id="r1"/>'
                               '<sheet name="링크" r:id="outside"/></book>',
            'xl/_rels/workbook.xml.rels': '<rels><Relationship Id="r1" Type="x/worksheet" Target="/xl/worksheets/a.xml"/>'
                                          '<Relationship Id="r2" Type="x/worksheet" Target="worksheets/b.xml"/>'
                                          '<Relationship Id="outside" Type="x/worksheet" TargetMode="External" '
                                          'Target="https://example.invalid/evil"/></rels>',
            'xl/sharedStrings.xml': '<sst><si><r><t>예</t></r><r><t>산</t></r></si></sst>',
            'xl/worksheets/a.xml': '<s><c t="s"><v>0</v></c><c><f>MAGIC()</f><v>42</v></c></s>',
            'xl/worksheets/b.xml': '<s><c t="inlineStr"><is><t>작업표</t></is></c></s>'})
        self.assertEqual(extract_document(path), '시트 · 둘\n작업표\n시트 · 하나\n예산 | 42')

    def test_pptx_uses_presentation_order_and_limits_first_slide(self):
        path = self.package('.pptx', {
            'ppt/presentation.xml': '<presentation xmlns:r="urn:r"><sldId r:id="r2"/><sldId r:id="r1"/></presentation>',
            'ppt/_rels/presentation.xml.rels': '<r><Relationship Id="r1" Type="x/slide" Target="slides/slide1.xml"/>'
                                               '<Relationship Id="r2" Type="x/slide" Target="slides/slide2.xml"/></r>',
            'ppt/slides/slide1.xml': '<s><p><t>마지막 슬라이드</t></p></s>',
            'ppt/slides/slide2.xml': '<s><p><t>' + '첫' * 20000 + '</t></p></s>'})
        text = extract_document(path)
        self.assertLessEqual(len(text), 12000)
        self.assertTrue(text.startswith('슬라이드 1\n첫'))
        self.assertTrue(text.endswith('슬라이드 2\n마지막 슬라이드'))

    def test_hwpx_section_order_and_empty(self):
        path = self.package('.hwpx', {'Contents/section10.xml': '<s><p><t>끝</t></p></s>',
                                     'Contents/section0.xml': '<s><p><t>시작</t></p></s>',
                                     'version.xml': '<HCFVersion major="5" xmlVersion="1.4"/>'})
        self.assertEqual(extract_document(path), '구역 1\n시작\n구역 11\n끝')
        path = self.package('.hwpx', {'Contents/section0.xml': '<s><p><t>  </t></p></s>'})
        with self.assertRaisesRegex(DocumentIssue, '텍스트 없음'):
            extract_document(path)

    def test_hwpx_encryption_version_and_corruption(self):
        for entries, reason in [
            ({'META-INF/manifest.xml': '<manifest><encryption-data/></manifest>'}, '암호화'),
            ({'META-INF/encryption.xml': '<encryption/>'}, '암호화'),
            ({'version.xml': '<version major="6"/>'}, '버전'),
            ({'Contents/section0.xml': '<broken'}, '추출 불가')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(DocumentIssue, reason):
                extract_document(self.package('.hwpx', entries))

    def test_reject_xml_dtd_and_oversized_document_part(self):
        path = self.package('.docx', {'word/document.xml': '<!DOCTYPE x [<!ENTITY a "abc">]><t>&a;</t>'})
        with self.assertRaisesRegex(DocumentIssue, '추출 불가'):
            extract_document(path)
        with patch('document_extract.MAX_PART', 4), self.assertRaisesRegex(DocumentIssue, '한도'):
            extract_document(path)

    def test_nonstandard_zip_compression_held_for_review(self):
        path = self.root / '압축.docx'
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_LZMA) as archive:
            archive.writestr('word/document.xml', '<d><t>내용</t></d>')
        with self.assertRaisesRegex(DocumentIssue, '압축 방식 미지원'):
            extract_document(path)

    def hwp_header(self, flags, major=5):
        return b'HWP Document File'.ljust(32, b'\0') + struct.pack('<II', major << 24, flags)

    def test_hwp_records_raw_deflate_and_inline_controls(self):
        data = '시작'.encode('utf-16-le') + b'\x09\0' + b'x' * 14 + '끝'.encode('utf-16-le')
        rec = struct.pack('<I', 67 | (len(data) << 20)) + data
        inflater = zlib.compressobj(wbits=-15)
        compressed = inflater.compress(rec) + inflater.flush()
        for flag, stream in [(0, rec), (1, compressed)]:
            with self.subTest(flag=flag):
                self.assertEqual(self.binary('.hwp', {'FileHeader': self.hwp_header(flag),
                                                      'BodyText/Section0': stream}), '구역 1\n시작 끝')

    def test_hwp_security_version_corrupt_classifications(self):
        for flags, major, reason in [(2, 5, '암호화'), (4, 5, '배포용'), (0, 6, '버전')]:
            with self.subTest(flags=flags), self.assertRaisesRegex(DocumentIssue, reason):
                self.binary('.hwp', {'FileHeader': self.hwp_header(flags, major)})
        path = self.root / 'old.hwp'
        path.write_bytes(b'HWP Document File V3.00')
        with self.assertRaisesRegex(DocumentIssue, '버전'):
            extract_document(path)
        with self.assertRaisesRegex(DocumentIssue, '손상'):
            self.binary('.hwp', {'FileHeader': self.hwp_header(1), 'BodyText/Section0': b'x'})

    def test_doc_main_story_ignores_other_stories(self):
        fib = bytearray(1024)
        struct.pack_into('<HH', fib, 0, 0xa5ec, 0x00c1)
        struct.pack_into('<H', fib, 10, 0x0200)
        struct.pack_into('<H', fib, 32, 14)
        struct.pack_into('<H', fib, 62, 22)
        struct.pack_into('<I', fib, 76, 2)
        struct.pack_into('<H', fib, 152, 34)
        body = '본문주석'.encode('utf-16-le')
        pieces = struct.pack('<IIHIH', 0, 4, 0, len(fib), 0)
        clx = b'\x02' + struct.pack('<I', len(pieces)) + pieces
        struct.pack_into('<II', fib, 154 + 33 * 8, 0, len(clx))
        self.assertEqual(self.binary('.doc', {'WordDocument': fib + body, '1Table': clx}), '본문')
        struct.pack_into('<H', fib, 10, 0x0100)
        with self.assertRaisesRegex(DocumentIssue, '암호화'):
            self.binary('.doc', {'WordDocument': fib})

    def test_ppt_reads_live_slides(self):
        def record(kind, contents=b'', version=0):
            return struct.pack('<HHI', version, kind, len(contents)) + contents
        data = bytearray(record(4008, b'old revision'))
        doc = len(data)
        persist = record(1011, struct.pack('<I', 2))
        data.extend(record(1000, record(4080, persist + record(4000, '제목'.encode('utf-16-le')), 15), 15))
        slide = len(data)
        data.extend(record(1006, record(4008, b'body'), 15))
        directory = len(data)
        data.extend(record(6002, struct.pack('<III', (2 << 20) | 1, doc, slide)))
        current = len(data)
        data.extend(record(4085, bytes(8) + struct.pack('<III', 0, directory, 1)))
        current_user = bytes(12) + struct.pack('<II', 0xe391c05f, current)
        self.assertEqual(self.binary('.ppt', {'Current User': current_user, 'PowerPoint Document': data}),
                         '슬라이드 1\n제목\nbody')

    def test_real_biff_workbook(self):
        def rec(tag, data):
            return struct.pack('<HH', tag, len(data)) + data
        path = self.root / 'old.xls'
        path.write_bytes(rec(0x0009, struct.pack('<HH', 2, 0x0010)) +
                         rec(0x0004, bytes(7) + b'\x05hello') + rec(0x000a, b''))
        self.assertEqual(extract_document(path), '시트 · Sheet 1\nhello')

    def test_encrypted_ooxml_uses_ole_container(self):
        with self.assertRaisesRegex(DocumentIssue, '암호화'):
            self.binary('.docx', {'EncryptedPackage': b'cipher'})


if __name__ == '__main__':
    unittest.main()
