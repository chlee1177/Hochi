"""Local PDF text and OCR. Provider images are made only for an approved file."""
import base64
from contextlib import closing
from dataclasses import dataclass, field
from io import BytesIO
from itertools import islice
import math
import os
from pathlib import Path
import subprocess
import sys
import time

IMAGE_FORMATS = {
    '.png': 'PNG', '.apng': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.jpe': 'JPEG',
    '.jfif': 'JPEG', '.gif': 'GIF', '.webp': 'WEBP', '.avif': 'AVIF', '.avifs': 'AVIF',
    '.bmp': 'BMP', '.dib': 'DIB', '.tif': 'TIFF', '.tiff': 'TIFF', '.ico': 'ICO',
    '.pbm': 'PPM', '.pgm': 'PPM', '.ppm': 'PPM', '.pnm': 'PPM', '.jp2': 'JPEG2000',
    '.j2k': 'JPEG2000', '.jpf': 'JPEG2000', '.jpx': 'JPEG2000',
}
IMAGE_SUFFIXES = frozenset(IMAGE_FORMATS)
TEXT_LIMIT = 12_000
PDF_PAGES = 10
SCAN_PAGES = 3
OCR_SIDE = 2400
PREVIEW_SIDE = 1280
MAX_PIXELS = 25_000_000
MAX_IMAGE_BYTES = 16 * 1024**2
MAX_PDF_BYTES = 32 * 1024**2


@dataclass
class VisualEvidence:
    text: str = ''
    scope: str = ''
    visual: bool = False
    images: list = field(default_factory=list)
    error: str = ''


class _OcrIssue(Exception):
    """A user-facing local extraction issue, with no command output or document data."""


def _tesseract():
    # Search application resources and installed tools. Do not execute a program
    # placed in a folder alongside the user's input file.
    executable = 'tesseract.exe' if sys.platform == 'win32' else 'tesseract'
    bundled = Path(__file__).resolve().parent / 'ocr' / executable
    candidates = [bundled]
    if sys.platform == 'win32':
        for var in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
            value = os.environ.get(var)
            if value:
                base = Path(value) / 'Programs' if var == 'LOCALAPPDATA' else Path(value)
                candidates.append(base / 'Tesseract-OCR' / executable)
    path = os.environ.get('PATH', '').split(os.pathsep)
    for directory in path:
        if os.path.isabs(directory) and Path(directory).resolve() != Path.cwd():
            candidates.append(Path(directory) / executable)
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            tessdata = candidate.parent / 'tessdata'
            # Some Windows builds open traineddata via narrow paths. Resolve
            # the working directory through CreateProcessW, then pass ASCII.
            return str(candidate), (['--tessdata-dir', 'tessdata'] if tessdata.is_dir() else [])
    raise _OcrIssue('Tesseract OCR 미설치')


def _run(args, data, timeout, cancel):
    try:
        process = subprocess.Popen(args, cwd=Path(args[0]).parent,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError:
        raise _OcrIssue('Tesseract OCR 실행 불가') from None
    end = time.monotonic() + timeout
    with process:
        try:
            while time.monotonic() < end:
                if cancel:
                    cancel()
                try:
                    output, _ = process.communicate(data, timeout=min(.3, max(.01, end - time.monotonic())))
                    if process.returncode:
                        raise _OcrIssue('Tesseract OCR 처리 실패')
                    return output.decode('utf-8', errors='replace')
                except subprocess.TimeoutExpired:
                    data = None
            raise _OcrIssue('Tesseract OCR 시간 초과')
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


class _Reader:
    """Use the same engine and language selection for this file's pages."""
    def __init__(self, cancel):
        self.cancel = cancel
        self.command = None
        self.language = ''
        self.error = ''

    def recognize(self, image):
        if self.error:
            raise _OcrIssue(self.error)
        if not self.command:
            try:
                binary, data_args = _tesseract()
                available = _run([binary, '--list-langs', *data_args], None, 5, self.cancel)
                languages = set(available.splitlines())
                self.language = '+'.join(k for k in ('kor', 'eng') if k in languages)
                if not self.language:
                    raise _OcrIssue('Tesseract 한국어(kor) 또는 영어(eng) 언어 데이터 필요')
                self.command = [binary, 'stdin', 'stdout', *data_args, '-l', self.language, '--dpi', '200', '--psm', '11']
            except _OcrIssue as exc:
                self.error = str(exc)
                raise
        png = BytesIO()
        image.convert('L').save(png, 'PNG')
        return _run(self.command, png.getvalue(), 20, self.cancel).strip()[:TEXT_LIMIT]


def _preview(image):
    # A new raster strips EXIF, GPS, comments, extra frames and PDF attachments.
    from PIL import Image
    image = image.copy()
    image.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE), Image.Resampling.LANCZOS)
    image.info.clear()
    data = BytesIO()
    image.save(data, 'JPEG', quality=78)
    url = 'data:image/jpeg;base64,' + base64.b64encode(data.getvalue()).decode('ascii')
    return {'type': 'input_image', 'image_url': url, 'detail': 'low'}


def _image(path, approved, reader):
    from PIL import Image, ImageOps, UnidentifiedImageError
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise _OcrIssue('이미지 16 MiB 초과')
    try:
        with Image.open(path, formats=[IMAGE_FORMATS[path.suffix.lower()]]) as source:
            if source.width * source.height > MAX_PIXELS:
                raise _OcrIssue('이미지 2,500만 화소 초과')
            # Downsample before copying or converting very large sources.
            orientation = source.getexif().get(274, 1)
            source.thumbnail((OCR_SIDE, OCR_SIDE), Image.Resampling.LANCZOS)
            image = source.convert('RGBA')
            if orientation != 1:
                image = ImageOps.exif_transpose(image)
            background = Image.new('RGB', image.size, 'white')
            background.paste(image, mask=image.getchannel('A'))
    except (UnidentifiedImageError, SyntaxError, OSError, ValueError, Image.DecompressionBombError):
        raise _OcrIssue('이미지 손상 또는 형식 불일치') from None
    result = VisualEvidence(visual=True, scope='이미지 첫 프레임 · 로컬 OCR')
    if approved:
        result.images.append(_preview(background))
    try:
        result.text = reader.recognize(background)
        result.scope += f' ({reader.language})'
        if not result.text:
            result.error = 'OCR에서 인식한 텍스트 없음'
    except _OcrIssue as exc:
        result.error = str(exc)
    return result


def _large_raster(page, width, height, pdfium):
    # A page number or selectable caption can accompany a full-page scan.
    images = page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=2)
    for obj in islice(images, 64):
        left, bottom, right, top = obj.get_bounds()
        if abs((right - left) * (top - bottom)) >= width * height * .35:
            return True
    return False


def _render(page, width, height):
    if not (0 < width < 1_000_000 and 0 < height < 1_000_000):
        raise _OcrIssue('PDF 페이지 크기 미지원')
    scale = min(200 / 72, OCR_SIDE / max(width, height))
    if not math.isfinite(scale) or min(width, height) * scale < 1:
        raise _OcrIssue('PDF 페이지 비율 미지원')
    with closing(page.render(scale=scale, rev_byteorder=True)) as bitmap:
        return bitmap.to_pil().convert('RGB')


def _pdf(path, approved, reader):
    import pypdfium2 as pdfium
    if path.stat().st_size > MAX_PDF_BYTES:
        raise _OcrIssue('PDF 32 MiB 초과')
    result = VisualEvidence()
    parts, issues = [], []
    chars, scans, seen = 0, 0, 0
    try:
        with pdfium.PdfDocument(path) as doc:
            if pdfium.raw.FPDF_GetSecurityHandlerRevision(doc) != -1:
                raise _OcrIssue('암호화 PDF')
            count = len(doc)
            for i in range(min(count, PDF_PAGES)):
                if reader.cancel:
                    reader.cancel()
                if chars >= TEXT_LIMIT:
                    break
                seen = i + 1
                with closing(doc[i]) as page, closing(page.get_textpage()) as textpage:
                    length = min(TEXT_LIMIT - chars, textpage.count_chars())
                    text = textpage.get_text_range(count=length).strip() if length else ''
                    if text:
                        labelled = f'[{seen}쪽 본문]\n{text}\n'
                        parts.append(labelled)
                        chars += len(labelled)
                    width, height = page.get_size()
                    if text and not _large_raster(page, width, height, pdfium):
                        continue
                    if scans >= SCAN_PAGES:
                        issues.append(f'OCR은 처음 {SCAN_PAGES}개 스캔 쪽까지')
                        continue
                    try:
                        bitmap = _render(page, width, height)
                    except (_OcrIssue, pdfium.PdfiumError) as exc:
                        result.visual = True
                        scans += 1
                        reason = str(exc) if isinstance(exc, _OcrIssue) else '페이지 렌더링 실패'
                        issues.append(f'{seen}쪽 OCR 미완료 ({reason})')
                        continue
                    if bitmap.convert('L').getextrema() == (255, 255):
                        continue
                    scans += 1
                    result.visual = True
                    if approved:
                        result.images.append(_preview(bitmap))
                    try:
                        ocr = reader.recognize(bitmap)
                        if ocr:
                            labelled = f'[{seen}쪽 OCR]\n{ocr}\n'
                            parts.append(labelled)
                            chars += len(labelled)
                        else:
                            issues.append(f'{seen}쪽 OCR에서 인식한 텍스트 없음')
                    except _OcrIssue as exc:
                        issues.append(str(exc))
    except pdfium.PdfiumError as exc:
        if getattr(exc, 'err_code', None) == pdfium.raw.FPDF_ERR_PASSWORD:
            raise _OcrIssue('암호화 PDF') from None
        raise _OcrIssue('PDF 텍스트 또는 페이지 추출 불가') from None
    result.text = '\n'.join(parts).strip()[:TEXT_LIMIT]
    result.scope = f'PDF {count}쪽 중 앞 {seen}쪽 · 최대 12,000자'
    if scans:
        result.scope += f' · 이미지 페이지 {scans}쪽 로컬 OCR'
        if reader.language:
            result.scope += f' ({reader.language})'
    if not result.text and not issues:
        issues.append('텍스트 없음')
    result.error = ' · '.join(dict.fromkeys(issues))
    return result


def extract_visual(path, *, approved=False, cancel=None):
    """Extract locally. cancel is an optional callback raising the caller's exception.

    visual signals a reviewable image even when OCR is unavailable. The caller
    may display scope/error and screen text locally. It must gate external AI
    separately; approval here only permits constructing sanitized previews.
    """
    if cancel:
        cancel()
    path = Path(path)
    try:
        reader = _Reader(cancel)
        if path.suffix.lower() in IMAGE_SUFFIXES:
            return _image(path, approved, reader)
        if path.suffix.lower() == '.pdf':
            return _pdf(path, approved, reader)
        raise _OcrIssue('지원하지 않는 이미지 형식')
    except ImportError:
        return VisualEvidence(error='이미지·PDF 추출 패키지(Pillow, pypdfium2) 미설치')
    except _OcrIssue as exc:
        return VisualEvidence(error=str(exc))
    except OSError:
        return VisualEvidence(error='파일을 읽을 수 없음')
