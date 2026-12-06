"""Offline fixtures for page OCR, visual approval and data minimization."""
import base64
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
import local_ocr

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def scan_image():
    image = Image.new('RGB', (940, 240), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((30, 60), 'FILE ORGANIZER REPORT',
              font=ImageFont.load_default(size=50), fill='black')
    return image


def mixed_pdf(path, scans=1, scan_header=None):
    writer = PdfWriter()
    page = writer.add_blank_page(420, 160)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    title = scan_header or 'NATIVE TITLE'
    content.set_data(f'BT /F1 6 Tf 20 75 Td ({title}) Tj ET'.encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(content)
    pixels = BytesIO()
    scan_image().save(pixels, 'PDF')
    for _ in range(scans):
        scan = writer.add_page(PdfReader(BytesIO(pixels.getvalue())).pages[0])
        if scan_header:
            scan.merge_page(page)
    writer.write(path)


class LocalOcrTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_only_explicit_approval_builds_a_metadata_free_preview(self):
        path = self.root / 'photo.png'
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text('comment', 'private marker')
        scan_image().save(path, pnginfo=metadata)
        with patch.object(local_ocr._Reader, 'recognize', return_value='OCR TEXT'):
            with patch.object(local_ocr, '_preview', side_effect=AssertionError('no preview without approval')):
                result = local_ocr.extract_visual(path)
            approved = local_ocr.extract_visual(path, approved=True)
        self.assertEqual((result.text, result.visual, result.images), ('OCR TEXT', True, []))
        raw = base64.b64decode(approved.images[0]['image_url'].split(',', 1)[1])
        self.assertNotIn(b'private marker', raw)
        with Image.open(BytesIO(raw)) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertFalse(image.getexif())
            self.assertLessEqual(max(image.size), local_ocr.PREVIEW_SIDE)

    def test_missing_engine_leaves_preview_available_for_review(self):
        path = self.root / 'file.tiff'
        scan_image().save(path)
        with patch.object(local_ocr, '_tesseract', side_effect=local_ocr._OcrIssue('Tesseract OCR 미설치')):
            result = local_ocr.extract_visual(path, approved=True)
        self.assertEqual(result.text, '')
        self.assertEqual(result.error, 'Tesseract OCR 미설치')
        self.assertTrue(result.visual)
        self.assertEqual(len(result.images), 1)

    def test_tesseract_prefers_korean_and_english_available_models(self):
        with patch.object(local_ocr, '_tesseract', return_value=('tesseract', [])), \
             patch.object(local_ocr, '_run', side_effect=['List of languages:\neng\nkor\nosd', '문서']) as run:
            reader = local_ocr._Reader(None)
            self.assertEqual(reader.recognize(scan_image()), '문서')
        self.assertIn('kor+eng', run.call_args.args[0])

    def test_format_mismatch_and_oversized_image_do_not_produce_previews(self):
        path = self.root / 'fake.jpg'
        scan_image().save(path, 'PNG')
        self.assertIn('형식 불일치', local_ocr.extract_visual(path, approved=True).error)
        path = path.rename(self.root / 'real.png')
        with patch.object(local_ocr, 'MAX_PIXELS', 100):
            result = local_ocr.extract_visual(path, approved=True)
        self.assertFalse(result.visual)
        self.assertIn('화소', result.error)
        self.assertFalse(result.images)

    def test_mixed_pdf_keeps_page_order_and_limits_scan_previews(self):
        path = self.root / 'mixed.pdf'
        mixed_pdf(path, scans=4)
        with patch.object(local_ocr._Reader, 'recognize', return_value='SCAN TEXT') as recognize:
            result = local_ocr.extract_visual(path, approved=True)
        self.assertEqual(recognize.call_count, 3)
        self.assertLess(result.text.index('NATIVE TITLE'), result.text.index('SCAN TEXT'))
        self.assertIn('[4쪽 OCR]', result.text)
        self.assertIn('3개', result.error)
        self.assertEqual(len(result.images), 3)

    def test_long_selectable_header_does_not_hide_scanned_body(self):
        path = self.root / 'header-and-scan.pdf'
        header = 'MEETING MINUTES ' * 7 + 'END'
        mixed_pdf(path, scan_header=header)
        with patch.object(local_ocr._Reader, 'recognize', return_value='SCANNED BODY') as engine:
            result = local_ocr.extract_visual(path)
        engine.assert_called_once()
        self.assertIn(f'[2쪽 본문]\n{header}', result.text)
        self.assertIn('[2쪽 OCR]\nSCANNED BODY', result.text)
        self.assertTrue(result.visual)
        self.assertFalse(result.images)

        with patch.object(local_ocr, '_render', side_effect=local_ocr._OcrIssue('렌더링 실패')):
            failed = local_ocr.extract_visual(path)
        self.assertIn(f'[2쪽 본문]\n{header}', failed.text)
        self.assertIn('2쪽 OCR 미완료', failed.error)
        self.assertTrue(failed.visual)
        self.assertFalse(failed.images)

    def test_encrypted_corrupt_and_blank_pdf_have_distinct_reasons(self):
        path = self.root / 'test.pdf'
        writer = PdfWriter()
        writer.add_blank_page(72, 72)
        writer.write(path)
        blank = local_ocr.extract_visual(path, approved=True)
        writer.encrypt('test')
        writer.write(path)
        encrypted = local_ocr.extract_visual(path, approved=True)
        path.write_bytes(b'bad')
        corrupt = local_ocr.extract_visual(path, approved=True)
        self.assertIn('텍스트 없음', blank.error)
        self.assertIn('암호화', encrypted.error)
        self.assertIn('추출 불가', corrupt.error)
        self.assertFalse(any(item.images for item in (blank, encrypted, corrupt)))

    def test_cancellation_propagates_before_decode(self):
        def cancel():
            raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            local_ocr.extract_visual(self.root / 'none.pdf', cancel=cancel)

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract OCR not installed')
    def test_real_local_tesseract_reads_scanned_page_and_native_text(self):
        binary, lang_args = local_ocr._tesseract()
        available = subprocess.check_output([binary, '--list-langs', *lang_args],
                                            cwd=Path(binary).parent, timeout=5).splitlines()
        if b'eng' not in available:
            self.skipTest('English traineddata not installed')
        path = self.root / 'mixed.pdf'
        mixed_pdf(path)
        result = local_ocr.extract_visual(path)
        self.assertEqual(result.error, '')
        self.assertIn('NATIVE TITLE', result.text)
        self.assertIn('ORGANIZER REPORT', result.text)
        self.assertTrue(result.visual)
        self.assertFalse(result.images)


if __name__ == '__main__':
    unittest.main()
