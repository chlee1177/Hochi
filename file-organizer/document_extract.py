"""Read bounded document excerpts locally. No office automation, links or macros run."""
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
import os
import posixpath
import re
import struct
import zipfile
import zlib

TEXT_LIMIT = 12000
MAX_FILE = 32 * 1024 * 1024
MAX_PART = 8 * 1024 * 1024
MAX_PARTS = 64
MAX_TOTAL = 32 * 1024 * 1024
DOCUMENT_EXTENSIONS = frozenset({'.docx', '.xlsx', '.pptx', '.doc', '.xls', '.ppt', '.hwp', '.hwpx'})
OLE_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


class DocumentIssue(ValueError):
    """A user-facing reason to hold this file for review."""


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _nodes(root, name):
    return (node for node in root.iter() if _local(node.tag) == name)


def _append_text(parts, limit=TEXT_LIMIT, separator='\n'):
    out = []
    remaining = limit
    for part in parts:
        if not part:
            continue
        clipped = part[:remaining]
        out.append(clipped)
        remaining -= len(clipped) + len(separator)
        if remaining <= 0:
            break
    return separator.join(out)[:limit]


def _sections(sections, read):
    # Give each of the first 64 sections a share even if the first one is large.
    sections = list(islice(sections, MAX_PARTS))
    budget = TEXT_LIMIT // max(1, len(sections))
    def excerpts():
        for label, ref in sections:
            title = label[:min(80, budget // 2)]
            body = read(ref, budget - len(title) - 2).strip()
            if body:
                yield title + '\n' + body
    return _append_text(excerpts())


@contextmanager
def _open_package(path):
    from archive_review import ArchiveIssue, check_zip_directory
    with path.open('rb') as source:
        try:
            check_zip_directory(source)
        except ArchiveIssue as exc:
            raise DocumentIssue(f'문서 추출 불가 · {exc}') from exc
        with zipfile.ZipFile(source) as archive:
            yield archive


class _Package:
    def __init__(self, archive):
        self.archive = archive
        self.remaining = MAX_TOTAL
        infos = archive.infolist()
        if len(infos) > 4096:
            raise DocumentIssue('문서 내부 항목 수 한도 초과')
        self.names = set(archive.namelist())
        if len(self.names) != len(infos):
            raise DocumentIssue('중복된 문서 내부 경로 · 추출 불가')

    def xml(self, name):
        from defusedxml import ElementTree
        info = self.archive.getinfo(name)
        if info.flag_bits & (1 | 64):
            raise DocumentIssue('암호화 문서')
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise DocumentIssue('문서 내부 압축 방식 미지원')
        if info.file_size > min(MAX_PART, self.remaining):
            raise DocumentIssue('문서 XML 추출 크기 한도 초과')
        self.remaining -= info.file_size
        with self.archive.open(info) as source:
            tree = ElementTree.iterparse(source, events=('start', 'end'), forbid_dtd=True)
            count = depth = 0
            for event, _ in tree:
                if event == 'start':
                    count += 1
                    depth += 1
                    if count > 120000 or depth > 128:
                        raise DocumentIssue('문서 XML 복잡도 한도 초과')
                else:
                    depth -= 1
            return tree.root

    def linked_parts(self, base, root, local_name, rel_type):
        folder, filename = posixpath.split(base)
        rels = self.xml(posixpath.join(folder, '_rels', filename + '.rels'))
        targets = {}
        for rel in _nodes(rels, 'Relationship'):
            if rel.get('TargetMode', '').lower() == 'external' or not rel.get('Type', '').endswith('/' + rel_type):
                continue
            target = rel.get('Target', '')
            if not target or '\\' in target or ':' in target or '\x00' in target:
                continue
            part = posixpath.normpath(posixpath.join(folder, target)).lstrip('/')
            if not part.startswith(folder + '/'):
                continue
            targets[rel.get('Id')] = part
        for node in _nodes(root, local_name):
            rid = next((v for k, v in node.attrib.items() if k.endswith('}id')), None)
            if rid in targets:
                yield node, targets[rid]


def _paragraph_text(root, limit=TEXT_LIMIT):
    # A new run need not start a new word. Visit nested table paragraphs once.
    def tokens():
        for node in root.iter():
            tag = _local(node.tag)
            if tag == 'p':
                yield '\n'
            elif tag == 't':
                yield ''.join(node.itertext())
            elif tag in ('br', 'cr', 'lineBreak'):
                yield '\n'
            elif tag == 'tab':
                yield '\t'
    return _append_text(tokens(), limit, '').strip()


def _xlsx(pkg):
    base = 'xl/workbook.xml'
    root = pkg.xml(base)
    shared = []
    if 'xl/sharedStrings.xml' in pkg.names:
        shared = [_append_text((t.text or '' for t in _nodes(si, 't')), TEXT_LIMIT, '')
                  for si in _nodes(pkg.xml('xl/sharedStrings.xml'), 'si')]

    def sheet(ref, limit):
        def values():
            for cell in _nodes(pkg.xml(ref), 'c'):
                kind = cell.get('t')
                if kind == 'inlineStr':
                    yield _append_text((t.text or '' for t in _nodes(cell, 't')), limit, '')
                    continue
                value = next((n.text for n in _nodes(cell, 'v') if n.text), '')
                if kind == 's':
                    idx = int(value)
                    if idx < 0 or idx >= len(shared):
                        raise DocumentIssue('공유 문자열 인덱스 손상 · XLSX 추출 불가')
                    value = shared[idx]
                # Formula caches are plain values. Never evaluate formulas.
                if value:
                    yield value
        return _append_text(values(), limit, ' | ')

    return _sections((('시트 · ' + node.get('name', ''), ref) for node, ref in
                      pkg.linked_parts(base, root, 'sheet', 'worksheet')), sheet)


def _hwpx(pkg):
    if 'META-INF/encryption.xml' in pkg.names:
        raise DocumentIssue('암호화 HWPX 문서')
    if 'META-INF/manifest.xml' in pkg.names:
        manifest = pkg.xml('META-INF/manifest.xml')
        if any(_local(n.tag) in ('encryption-data', 'EncryptedData') for n in manifest.iter()):
            raise DocumentIssue('암호화 HWPX 문서')
    if 'version.xml' in pkg.names:
        version = pkg.xml('version.xml')
        major = version.get('major', '5')
        xml_version = version.get('xmlVersion', '1')
        if major != '5' or xml_version.split('.')[0] != '1':
            raise DocumentIssue('지원하지 않는 HWPX 버전')
    sections = sorted((int(m[1]), name) for name in pkg.names
                      if (m := re.fullmatch(r'Contents/section([0-9]{1,8})\.xml', name)))
    if not sections:
        raise DocumentIssue('HWPX 본문 구조 손상 또는 미지원 · 추출 불가')
    return _sections(((f'구역 {idx + 1}', name) for idx, name in sections),
                     lambda ref, limit: _paragraph_text(pkg.xml(ref), limit))


def _u16(data, offset):
    return struct.unpack_from('<H', data, offset)[0]


def _u32(data, offset):
    return struct.unpack_from('<I', data, offset)[0]


def _stream(ole, name):
    if ole.get_size(name) > MAX_PART:
        raise DocumentIssue('문서 스트림 추출 크기 한도 초과')
    with ole.openstream(name) as stream:
        return stream.read(MAX_PART + 1)


def _hwp_paragraph(data):
    parts = []
    start = 0
    offset = 0
    while offset + 1 < len(data):
        code = _u16(data, offset)
        if code >= 32:
            offset += 2
            continue
        parts.append(data[start:offset].decode('utf-16-le', 'replace'))
        if code in (9, 10, 13):
            parts.append(' ')
        # Inline and extended Hangul controls occupy eight UTF-16 code units.
        offset += 16 if 1 <= code <= 9 or code in (11, 12) or 14 <= code <= 23 else 2
        start = offset
    parts.append(data[start:].decode('utf-16-le', 'replace'))
    return ''.join(parts)


def _hwp(ole):
    header = _stream(ole, 'FileHeader')
    if len(header) < 40 or not header.startswith(b'HWP Document File\x00'):
        raise DocumentIssue('HWP 헤더 손상 · 추출 불가')
    flags = _u32(header, 36)
    if flags & ((1 << 1) | (1 << 4) | (1 << 8) | (1 << 10)):
        raise DocumentIssue('암호화 또는 DRM 보호 HWP 문서')
    if flags & 4:
        raise DocumentIssue('배포용 보호 HWP 문서')
    if header[35] != 5:
        raise DocumentIssue('지원하지 않는 HWP 버전 (HWP 5.x 지원)')
    sections = sorted((int(m[1]), parts) for parts in ole.listdir() if len(parts) == 2
                      and parts[0] == 'BodyText' and (m := re.fullmatch(r'Section([0-9]{1,8})', parts[1])))
    if not sections:
        raise DocumentIssue('HWP 본문 구조 손상 · 추출 불가')
    remaining = MAX_TOTAL
    def section(name, limit):
        nonlocal remaining
        data = _stream(ole, name)
        bound = min(MAX_PART, remaining)
        if flags & 1:
            inflater = zlib.decompressobj(-15)
            data = inflater.decompress(data, bound + 1)
            if len(data) > bound:
                raise DocumentIssue('HWP 압축 해제 한도 초과')
            if not inflater.eof:
                raise DocumentIssue('HWP 압축 스트림 손상 · 추출 불가')
        elif len(data) > bound:
            raise DocumentIssue('HWP 본문 크기 한도 초과')
        remaining -= len(data)
        def paragraphs():
            offset = 0
            while offset < len(data):
                rec = _u32(data, offset)
                offset += 4
                length = rec >> 20
                if length == 0xfff:
                    length = _u32(data, offset)
                    offset += 4
                if length > len(data) - offset:
                    raise DocumentIssue('HWP 본문 레코드 손상 · 추출 불가')
                if rec & 0x3ff == 67:
                    # At most 8 control code units for each output character.
                    yield _hwp_paragraph(data[offset:offset + min(length, limit * 16)])
                offset += length
        return _append_text(paragraphs(), limit)
    return _sections(((f'구역 {i + 1}', name) for i, name in sections), section)


def _doc(ole):
    """MS-DOC: follow the FIB/CLX piece table and read only the main story."""
    word = _stream(ole, 'WordDocument')
    if _u16(word, 0) != 0xa5ec or not 0x00c1 <= _u16(word, 2) <= 0x0112:
        raise DocumentIssue('지원하지 않는 DOC 버전 (Word 97–2003 지원)')
    flags = _u16(word, 10)
    if flags & 0x8100:
        raise DocumentIssue('암호화 DOC 문서')
    table = _stream(ole, '1Table' if flags & 0x0200 else '0Table')
    at = 34 + 2 * _u16(word, 32)
    count = _u16(word, at)
    if count < 4:
        raise DocumentIssue('DOC FIB 손상 · 추출 불가')
    main_length = _u32(word, at + 2 + 3 * 4)
    at += 2 + 4 * count
    if _u16(word, at) <= 33:
        raise DocumentIssue('DOC 본문 위치 정보 손상 · 추출 불가')
    start, size = struct.unpack_from('<II', word, at + 2 + 33 * 8)
    end = start + size
    if end > len(table):
        raise DocumentIssue('DOC 조각 표 손상 · 추출 불가')
    while start < end and table[start] == 1:  # optional Prc records
        start += 3 + _u16(table, start + 1)
    if start >= end or table[start] != 2:
        raise DocumentIssue('DOC 본문 조각 표 추출 불가')
    length = _u32(table, start + 1)
    base = start + 5
    if length < 4 or (length - 4) % 12 or base + length > end:
        raise DocumentIssue('DOC 조각 표 손상 · 추출 불가')
    pieces = (length - 4) // 12
    descriptors = base + (pieces + 1) * 4
    def texts():
        for i in range(pieces):
            cp, next_cp = struct.unpack_from('<II', table, base + i * 4)
            if cp >= main_length:
                break
            n = min(next_cp, main_length) - cp
            if n < 0:
                raise DocumentIssue('DOC 조각 순서 손상 · 추출 불가')
            fc = _u32(table, descriptors + i * 8 + 2)
            compressed = bool(fc & 0x40000000)
            offset = fc & 0x3fffffff
            if compressed:
                offset //= 2
            width = 1 if compressed else 2
            if offset + n * width > len(word):
                raise DocumentIssue('DOC 본문 범위 손상 · 추출 불가')
            chunk = word[offset:offset + min(n, TEXT_LIMIT) * width]
            yield chunk.decode('cp1252' if compressed else 'utf-16-le', 'replace')
    return re.sub(r'[\x00-\x1f]+', ' ', _append_text(texts(), separator=''))


def _ppt_records(data, start, end):
    while start < end:
        version, kind, length = struct.unpack_from('<HHI', data, start)
        body = start + 8
        stop = body + length
        if stop > end:
            raise DocumentIssue('PPT 레코드 손상 · 추출 불가')
        yield version, kind, body, stop
        start = stop


def _ppt(ole):
    """MS-PPT: resolve live persist references, skipping superseded edit records."""
    user = _stream(ole, 'Current User')
    if _u32(user, 12) == 0xf3d1c4df:
        raise DocumentIssue('암호화 PPT 문서')
    if _u32(user, 12) != 0xe391c05f:
        raise DocumentIssue('지원하지 않는 PPT 버전 (PowerPoint 97–2003 지원)')
    data = _stream(ole, 'PowerPoint Document')
    def record(offset):
        return next(_ppt_records(data, offset, len(data)))

    offset = _u32(user, 16)
    seen = set()
    refs = {}
    doc = None
    while offset:
        if len(seen) >= 1024 or offset in seen:
            raise DocumentIssue('PPT 편집 이력 한도 초과 또는 손상')
        seen.add(offset)
        _, kind, body, stop = record(offset)
        if kind != 4085 or stop - body < 20:
            raise DocumentIssue('PPT 편집 정보 손상 · 추출 불가')
        previous, directory, doc_id = struct.unpack_from('<III', data, body + 8)
        if doc is None:
            doc = doc_id
        _, kind, p, stop = record(directory)
        if kind not in (6001, 6002):
            raise DocumentIssue('PPT 위치 표 손상 · 추출 불가')
        while p < stop:
            entry = _u32(data, p)
            count, first = entry >> 20, entry & 0xfffff
            p += 4
            if not count or p + count * 4 > stop or len(refs) + count > 65536:
                raise DocumentIssue('PPT 위치 표 범위 한도 초과 또는 손상')
            for i in range(count):
                refs.setdefault(first + i, _u32(data, p + 4 * i))
            p += count * 4
        offset = previous
    _, kind, body, end = record(refs[doc])
    if kind != 1000:
        raise DocumentIssue('PPT 문서 구조 손상 · 추출 불가')
    def decode_text(kind, begin, stop):
        raw = data[begin:min(stop, begin + TEXT_LIMIT * (2 if kind == 4000 else 1))]
        # Per MS-PPT, TextBytesAtom stores the low byte of each Unicode character.
        return raw.decode('utf-16-le' if kind == 4000 else 'latin1', 'replace')

    def outline():
        for version, kind, begin, stop in _ppt_records(data, body, end):
            if kind == 4080 and version >> 4 == 0:  # slides only (not masters or notes)
                slide_ref = None
                spans = []
                for _, atom, a, b in _ppt_records(data, begin, stop):
                    if atom == 1011:
                        if slide_ref is not None:
                            yield slide_ref, spans
                        slide_ref, spans = _u32(data, a), []
                    elif atom in (4000, 4008) and len(spans) < 4096:
                        spans.append((atom, a, b))
                if slide_ref is not None:
                    yield slide_ref, spans

    def shape_text(begin, stop, depth=0):
        if depth > 24:
            raise DocumentIssue('PPT 그림 레코드 깊이 한도 초과')
        for version, kind, a, b in _ppt_records(data, begin, stop):
            if kind in (4000, 4008):
                yield decode_text(kind, a, b)
            elif (version & 15) == 15 or kind == 0xf00d:  # OfficeArtClientTextbox
                yield from shape_text(a, b, depth + 1)

    def slide(ref, limit):
        slide_id, spans = ref
        def texts():
            for span in spans:
                yield decode_text(*span)
            _, kind, begin, stop = record(refs[slide_id])
            if kind != 1006:
                raise DocumentIssue('PPT 슬라이드 구조 손상 · 추출 불가')
            yield from shape_text(begin, stop)
        return _append_text(texts(), limit)
    return _sections(((f'슬라이드 {i}', ref) for i, ref in enumerate(outline(), 1)), slide)


def _xls(data):
    import xlrd
    try:
        # Frozen windowed apps do not own a console; xlrd may log BIFF warnings.
        with open(os.devnull, 'w') as log, xlrd.open_workbook(
                file_contents=data, on_demand=True, ragged_rows=True, logfile=log) as book:
            def sheet(i, limit):
                tab = book.sheet_by_index(i)
                text = _append_text((str(value) for row in range(tab.nrows)
                                     for value in tab.row_values(row) if value != ''), limit, ' | ')
                book.unload_sheet(i)
                return text
            return _sections((('시트 · ' + name, i) for i, name in enumerate(book.sheet_names())), sheet)
    except xlrd.XLRDError as exc:
        if 'encrypt' in str(exc).lower():
            raise DocumentIssue('암호화 XLS 문서') from exc
        raise DocumentIssue('XLS 손상 또는 미지원 버전 · 추출 불가') from exc


def extract_document(path):
    """Return up to 12k characters; DocumentIssue gives an actionable review reason."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in DOCUMENT_EXTENSIONS:
        raise DocumentIssue('지원하지 않는 문서 형식')
    if path.stat().st_size > MAX_FILE:
        raise DocumentIssue('문서 추출 크기 한도 초과 (32 MiB)')
    with path.open('rb') as source:
        prefix = source.read(32)
    try:
        if suffix == '.hwp' and prefix.startswith(b'HWP Document File V'):
            raise DocumentIssue('지원하지 않는 HWP 버전 (HWP 5.x 지원)')
        if prefix.startswith(OLE_MAGIC):
            import olefile
            with olefile.OleFileIO(path) as ole:
                if ole.exists('EncryptedPackage') or ole.exists('EncryptionInfo'):
                    raise DocumentIssue('암호화 문서')
                if suffix == '.xls':
                    stream = 'Workbook' if ole.exists('Workbook') else 'Book'
                    result = _xls(_stream(ole, stream))
                elif suffix in ('.hwp', '.doc', '.ppt'):
                    result = {'.hwp': _hwp, '.doc': _doc, '.ppt': _ppt}[suffix](ole)
                else:
                    raise DocumentIssue('문서 컨테이너 형식 불일치 · 추출 불가')
        elif suffix == '.xls':
            # Older raw BIFF workbooks may have no OLE container.
            with path.open('rb') as source:
                data = source.read(MAX_PART + 1)
            if len(data) > MAX_PART:
                raise DocumentIssue('XLS 통합 문서 추출 크기 한도 초과')
            result = _xls(data)
        elif suffix in ('.hwp', '.doc', '.ppt'):
            raise DocumentIssue('문서 헤더 손상 또는 미지원 버전 · 추출 불가')
        else:
            with _open_package(path) as archive:
                pkg = _Package(archive)
                if suffix == '.docx':
                    result = _paragraph_text(pkg.xml('word/document.xml'))
                elif suffix == '.xlsx':
                    result = _xlsx(pkg)
                elif suffix == '.hwpx':
                    result = _hwpx(pkg)
                else:
                    base = 'ppt/presentation.xml'
                    slides = pkg.linked_parts(base, pkg.xml(base), 'sldId', 'slide')
                    result = _sections(((f'슬라이드 {i}', ref) for i, (_, ref) in enumerate(slides, 1)),
                                       lambda ref, limit: _paragraph_text(pkg.xml(ref), limit))
    except DocumentIssue:
        raise
    except ImportError as exc:
        raise DocumentIssue(f'문서 추출 라이브러리 미설치 ({exc.name})') from exc
    except Exception as exc:
        # Malformed third-party containers can raise many parser-specific errors.
        raise DocumentIssue(f'{suffix[1:].upper()} 본문 추출 불가 (손상 또는 미지원 구조)') from exc
    if not result.strip():
        raise DocumentIssue('추출 가능한 본문 텍스트 없음')
    return result.strip()
