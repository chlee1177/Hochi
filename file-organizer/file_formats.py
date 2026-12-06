"""Produce bounded local evidence and identify formats that always need human review."""
import codecs
from dataclasses import dataclass, field
from pathlib import Path

from archive_review import is_archive
from document_extract import DOCUMENT_EXTENSIONS, DocumentIssue, extract_document
from local_ocr import IMAGE_SUFFIXES, extract_visual

TEXT_LIMIT = 12000
TEXT_EXTENSIONS = set((
    'txt text md markdown rst csv tsv log json jsonl ndjson yaml yml toml ini cfg conf '
    'xml html htm css scss less py pyi js mjs cjs ts jsx tsx vue svelte java kt kts '
    'c cc cpp cxx h hpp cs fs fsx rs go sh bash zsh fish ps1 psm1 sql r rmd rtf '
    'cts swift m mm php rb pl lua dart scala groovy gradle cmake asm s tex bib properties '
    'diff patch bat cmd vbs ipynb graphql proto dockerfile'
).split())
TEXT_FILENAMES = {'.gitignore', '.gitattributes', '.editorconfig', 'readme', 'license',
                  'makefile', 'dockerfile', 'jenkinsfile', 'gemfile', 'rakefile', 'procfile'}
AUDIO = set('mp3 wav wave ogg oga opus m4a aac flac aif aiff wma mid midi amr ac3 m4b'.split())
VIDEO = set('mp4 mkv mov avi m4v webm wmv flv mpg mpeg mts m2ts 3gp vob ogv asf m2v'.split())
METADATA_GROUPS = {
    'CAD': set('dwg dxf stp step igs iges stl obj 3mf sldprt sldasm slddrw rvt ifc dwf f3d fbx'.split()),
    '디자인': set('psd psb ai eps indd idml sketch fig xd cdr afdesign afphoto blend svg'.split()),
    '실행·설치': set('exe dll sys scr com msi msp apk appimage deb rpm dmg jar class wasm so dylib elf'.split()),
}


def analysis_kind(path):
    path = Path(path)
    suffix = path.suffix.lower()
    ext = suffix[1:]
    if suffix in DOCUMENT_EXTENSIONS:
        return 'document'
    if suffix == '.pdf' or suffix in IMAGE_SUFFIXES:
        return 'visual'
    if is_archive(path):
        return 'archive'
    if ext in AUDIO:
        return 'audio'
    if ext in VIDEO:
        return 'video'
    if ext in TEXT_EXTENSIONS or path.name.lower() in TEXT_FILENAMES:
        return 'text'
    return 'metadata'


def metadata_group(path):
    return next((group for group, extensions in METADATA_GROUPS.items()
                 if path.suffix.lower()[1:] in extensions), None)


def disk_kind(path):
    kind = analysis_kind(path)
    suffix = path.suffix.lower()
    if suffix in {'.ts', '.mts'}:
        # MPEG transport streams share extensions with TypeScript source modules.
        with path.open('rb') as stream:
            sample = stream.read(580)
        for start, stride in ((0, 188), (4, 192), (0, 204)):
            if len(sample) > start + 2 * stride and sample[start:start + 2 * stride + 1:stride] == b'GGG':
                return 'video'
        if b'\0' not in sample and all(b >= 32 or b in (9, 10, 13) for b in sample):
            return 'text'
    return kind


def file_type(path, kind=None):
    suffix = path.suffix.lower()
    kind = kind or analysis_kind(path)
    labels = {'audio': '오디오', 'video': '영상', 'text': '텍스트/코드', 'archive': '압축 파일',
              'visual': 'PDF 문서' if suffix == '.pdf' else '이미지',
              'document': {'.doc': 'Word 구형 문서', '.docx': 'Word 문서', '.xls': 'Excel 구형 문서',
                           '.xlsx': 'Excel 문서', '.ppt': 'PowerPoint 구형 문서', '.pptx': 'PowerPoint 문서',
                           '.hwp': '한글 문서', '.hwpx': '한글 XML 문서'}.get(suffix)}
    label = labels.get(kind) or metadata_group(path) or '기타 파일'
    return f'{label} ({suffix or "확장자 없음"})'


@dataclass
class FileEvidence:
    parts: list = field(default_factory=list)
    scope: str = ''
    visual: bool = False
    preview: str = ''


def read_text(path):
    with path.open('rb') as stream:
        raw = stream.read(64 * 1024 + 1)
    sample = raw[:64 * 1024]
    if sample.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings = ('utf-32',)
    elif sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ('utf-16',)
    else:
        encodings = ('utf-8-sig', 'cp949')
    for encoding in encodings:
        try:
            text = codecs.getincrementaldecoder(encoding)().decode(sample, final=len(raw) == len(sample))
        except UnicodeError:
            continue
        if any(ord(char) < 32 and char not in '\r\n\t\f' for char in text):
            return FileEvidence(scope='파일명만 분석 (텍스트와 일치하지 않는 바이너리 데이터)')
        if not text.strip():
            return FileEvidence(scope='파일명만 분석 (추출한 글자 없음)')
        return FileEvidence([{'type': 'input_text', 'text': text[:TEXT_LIMIT]}],
                            '텍스트 앞부분 분석 (최대 12,000자)')
    return FileEvidence(scope='파일명만 분석 (문자 인코딩 미지원)')


def local_evidence(path, *, approved=False, cancel=None):
    kind = disk_kind(path)
    if kind == 'text':
        return read_text(path)
    if kind == 'document':
        try:
            text = extract_document(path)
        except DocumentIssue as error:
            return FileEvidence(scope=f'파일명만 분석 ({error})')
        return FileEvidence([{'type': 'input_text', 'text': text}],
                            f'{path.suffix[1:].upper()} 본문 발췌 (최대 12,000자)')
    if kind == 'visual':
        visual = extract_visual(path, approved=approved, cancel=cancel)
        parts = [{'type': 'input_text', 'text': visual.text}] if visual.text.strip() else []
        parts.extend(visual.images)
        scope = ' · '.join(value for value in (visual.scope, visual.error) if value)
        return FileEvidence(parts, scope, visual.visual, visual.text[:TEXT_LIMIT] if visual.visual else '')
    return FileEvidence(scope='파일명만 분석 (내용 분석 대상에서 제외)')


def evidence(path, use_content=True):
    """Text-only local evidence. Only the per-file approval path can request pixels."""
    if not use_content:
        return [], '파일명만 분석'
    result = local_evidence(path)
    return result.parts, result.scope
