"""Read bounded archive inventories and extract only explicitly selected text evidence."""
import bz2
from collections import Counter
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, replace
import gzip
import io
import lzma
from pathlib import Path, PurePosixPath
import stat
import struct
import tarfile
import tempfile
import unicodedata
import zipfile
import zlib


MIB = 1024 * 1024
MAX_ARCHIVE = 64 * MIB
MAX_TAR_BYTES = 64 * MIB
MAX_DIRECTORY = 2 * MIB
MAX_MEMBERS = 4096
MAX_MEMBER = 8 * MIB
MAX_SELECTED = 12
MAX_SELECTED_BYTES = 24 * MIB
MAX_TEXT = 12000
CHUNK = 64 * 1024

ZIP_SUFFIXES = ('.zip', '.cbz')
TAR_SUFFIXES = ('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tbz', '.tar.xz', '.txz')
OTHER_SUFFIXES = ('.7z', '.rar', '.alz', '.egg', '.cab', '.iso', '.gz', '.bz2', '.xz',
                  '.zst', '.lz4', '.lha', '.lzh', '.arj', '.ace', '.tar.zst')


class ArchiveIssue(ValueError):
    """A single archive or selection needs manual review."""


class ArchiveCancelled(ArchiveIssue):
    """Cancellation reported by the supplied event."""


@dataclass(frozen=True)
class ArchiveMember:
    name: str
    size: int
    reason: str = ''


def can_list_archive(path):
    return Path(path).name.lower().endswith(ZIP_SUFFIXES + TAR_SUFFIXES)


def is_archive(path):
    return Path(path).name.lower().endswith(ZIP_SUFFIXES + TAR_SUFFIXES + OTHER_SUFFIXES)


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ArchiveCancelled('압축 파일 분석을 취소했습니다.')


def _unsafe_name(name):
    # Reject ambiguous paths even though no archive-provided path is used for writing.
    while name.startswith('./'):
        name = name[2:]
    name = name.removesuffix('/')
    return (not name or len(name) > 1024 or '\\' in name or ':' in name
            or any(unicodedata.category(c) in ('Cc', 'Cf', 'Cs') for c in name)
            or any(part in ('', '.', '..') for part in name.split('/')))


def _member(name, size, reason):
    if _unsafe_name(name):
        reason = '안전하지 않은 경로'
    elif size < 0:
        reason = '잘못된 항목 크기'
    elif not reason and size > MAX_MEMBER:
        reason = '항목 크기 8 MiB 초과'
    elif not reason and is_archive(name):
        reason = '중첩 압축 파일'
    if not reason:
        # Shared with the outer-file policy; loaded lazily to avoid a circular import.
        from file_formats import analysis_kind
        if analysis_kind(PurePosixPath(name)) not in ('text', 'document', 'visual'):
            reason = '파일정보 검토 대상 · 본문 분석 제외'
    return ArchiveMember(name, size, reason)


def check_zip_directory(source):
    # ZipFile materializes the whole directory before infolist(); bound it first.
    length = source.seek(0, io.SEEK_END)
    window = min(length, 65535 + 22)
    source.seek(-window, io.SEEK_END)
    tail = source.read(window)
    pos = tail.rfind(b'PK\x05\x06')
    if pos < 0 or len(tail) - pos < 22:
        raise ArchiveIssue('ZIP 목록이 손상되었습니다.')
    disk, central_disk, disk_entries, entries, size, offset, comment = struct.unpack_from(
        '<4H2LH', tail, pos + 4)
    end = length - window + pos
    if disk or central_disk or disk_entries != entries:
        raise ArchiveIssue('분할 ZIP은 목록 분석을 지원하지 않습니다.')
    if end >= 20:
        source.seek(end - 20)
        has_zip64_locator = source.read(4) == b'PK\x06\x07'
    else:
        has_zip64_locator = False
    if has_zip64_locator or entries == 0xffff or size == 0xffffffff or offset == 0xffffffff:
        raise ArchiveIssue('ZIP64 대용량 목록은 분석 범위를 초과합니다.')
    if entries > MAX_MEMBERS or size > MAX_DIRECTORY:
        raise ArchiveIssue('ZIP 내부 목록의 항목 수 또는 크기 제한을 초과했습니다.')
    # The directory length/count in malformed descriptors can differ from the actual
    # contents. Count records before constructing individual Python ZipInfo objects.
    if end < size or end - size != offset or pos + 22 + comment != len(tail):
        raise ArchiveIssue('ZIP 내부 목록 위치가 잘못되었거나 추가 데이터가 있습니다.')
    source.seek(offset)
    raw = source.read(size)
    index = count = 0
    while index < len(raw):
        if index + 46 > len(raw) or raw[index:index + 4] != b'PK\x01\x02':
            raise ArchiveIssue('ZIP 항목 목록이 손상되었습니다.')
        namesize, extra, note = struct.unpack_from('<3H', raw, index + 28)
        index += 46 + namesize + extra + note
        count += 1
        if count > MAX_MEMBERS:
            raise ArchiveIssue('ZIP 내부 목록이 4,096개를 초과했습니다.')
    if index != size or entries != count:
        raise ArchiveIssue('ZIP 내부 목록 개수가 일치하지 않습니다.')
    source.seek(0)


def _zip_record(info):
    mode = info.external_attr >> 16
    reason = ''
    if info.is_dir():
        reason = '폴더'
    elif info.flag_bits & (1 | 64):
        reason = '암호화 항목'
    elif (info.create_system == 3 and stat.S_IFMT(mode) not in (0, stat.S_IFREG)
          or info.external_attr & 0x400):
        reason = '링크 또는 특수 항목'
    elif info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        # ZipFile's LZMA decoder offers no memory limit.
        reason = '미지원 ZIP 압축 방식'
    return _member(info.orig_filename, info.file_size, reason)


class _TarInput:
    """Limit memory requested for PAX, long-name and sparse metadata."""
    def __init__(self, fileobj):
        self.file = fileobj
        self.index_budget = 8 * MIB

    def read(self, size=-1):
        if self.index_budget is not None:
            self.index_budget -= size
            if self.index_budget < 0 or size > CHUNK:
                raise ArchiveIssue('TAR 메타데이터 크기가 분석 제한을 초과했습니다.')
        if not 0 <= size <= MAX_DIRECTORY:
            raise ArchiveIssue('TAR 메타데이터 크기가 분석 제한을 초과했습니다.')
        return self.file.read(size)

    def seek(self, *args):
        return self.file.seek(*args)

    def tell(self):
        return self.file.tell()


def _unpack_tar(source, name, destination, cancel):
    # For solid TAR compression the bounded stream is necessary to reach its index.
    # Write to a private, anonymous spool, never to an archive-controlled location.
    total = 0
    if name.endswith(('.tar.xz', '.txz')):
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=64 * MIB)
        while not decoder.eof:
            _check_cancel(cancel)
            block = source.read(CHUNK) if decoder.needs_input else b''
            if decoder.needs_input and not block:
                raise ArchiveIssue('XZ 데이터가 잘렸습니다.')
            data = decoder.decompress(block, max_length=CHUNK)
            total += len(data)
            if total > MAX_TAR_BYTES:
                raise ArchiveIssue('압축을 푼 TAR 크기가 64 MiB를 초과합니다.')
            destination.write(data)
        if decoder.unused_data or source.read(1):
            raise ArchiveIssue('연결된 XZ 스트림은 지원하지 않습니다.')
    else:
        stream_type = gzip.GzipFile if name.endswith(('.tar.gz', '.tgz')) else bz2.BZ2File
        with (stream_type(fileobj=source) if stream_type is gzip.GzipFile
              else stream_type(source)) as data:
            while True:
                _check_cancel(cancel)
                block = data.read(CHUNK)
                if not block:
                    break
                total += len(block)
                if total > MAX_TAR_BYTES:
                    raise ArchiveIssue('압축을 푼 TAR 크기가 64 MiB를 초과합니다.')
                destination.write(block)
    destination.seek(0)


@contextmanager
def _archive_errors():
    try:
        yield
    except ArchiveIssue:
        raise
    except (OSError, EOFError, tarfile.TarError, zipfile.BadZipFile, RuntimeError, zlib.error,
            lzma.LZMAError, UnicodeError, LookupError, ValueError, OverflowError, struct.error) as error:
        raise ArchiveIssue('압축 파일을 읽을 수 없습니다. 손상 여부와 압축 형식을 확인하세요.') from error


@contextmanager
def _inventory(path, cancel):
    _check_cancel(cancel)
    path = Path(path)
    with ExitStack() as stack:
        with _archive_errors():
            if path.is_symlink() or not path.is_file():
                raise ArchiveIssue('일반 압축 파일을 선택하세요.')
            source = stack.enter_context(path.open('rb'))
            if source.seek(0, io.SEEK_END) > MAX_ARCHIVE:
                raise ArchiveIssue('압축 파일 크기가 64 MiB를 초과합니다.')
            source.seek(0)
            name = path.name.lower()
            records = []
            if name.endswith(ZIP_SUFFIXES):
                check_zip_directory(source)
                archive = stack.enter_context(zipfile.ZipFile(source))
                for info in archive.infolist():
                    _check_cancel(cancel)
                    records.append((_zip_record(info), info))
                opener = archive.open
            elif name.endswith(TAR_SUFFIXES):
                if not name.endswith('.tar'):
                    spool = stack.enter_context(tempfile.TemporaryFile())
                    _unpack_tar(source, name, spool, cancel)
                    source = spool
                tar_input = _TarInput(source)
                archive = stack.enter_context(tarfile.open(fileobj=tar_input, mode='r:'))
                for info in archive:
                    _check_cancel(cancel)
                    if len(records) == MAX_MEMBERS:
                        raise ArchiveIssue('TAR 내부 목록이 4,096개를 초과했습니다.')
                    if info.isdir():
                        reason = '폴더'
                    elif not info.isreg() or info.issparse():
                        reason = '링크 또는 특수 항목'
                    else:
                        reason = ''
                    records.append((_member(info.name, info.size, reason), info))
                tar_input.index_budget = None
                opener = archive.extractfile
            else:
                raise ArchiveIssue('목록 미지원 압축 형식입니다. ZIP 또는 TAR 계열의 목록을 확인할 수 있습니다.')
            counts = Counter(row.name for row, _ in records)
            records = [(replace(row, reason='중복된 항목 이름') if counts[row.name] > 1 else row, info)
                       for row, info in records]
        yield records, opener


def list_archive(path, *, cancel=None):
    """Read local metadata only. No member is extracted for analysis or sent to AI."""
    with _inventory(path, cancel) as (records, _):
        return tuple(row for row, _ in records)


def selected_member_evidence(path, names, extract, *, cancel=None):
    """Call a local extractor on private copies. Only selected text can leave this API."""
    names = tuple(names)
    if not 1 <= len(names) <= MAX_SELECTED or len(names) != len(set(names)):
        raise ArchiveIssue(f'서로 다른 항목을 1~{MAX_SELECTED}개 선택하세요.')
    with _inventory(path, cancel) as (records, opener):
        lookup = {row.name: (row, info) for row, info in records}
        selected = []
        for name in names:
            if name not in lookup:
                raise ArchiveIssue('선택한 항목이 압축 파일에 없습니다.')
            row, info = lookup[name]
            if row.reason:
                raise ArchiveIssue(f'선택한 항목을 분석할 수 없습니다 ({row.reason}).')
            selected.append((row, info))
        if sum(row.size for row, _ in selected) > MAX_SELECTED_BYTES:
            raise ArchiveIssue('선택한 항목의 총 크기가 24 MiB를 초과합니다.')
        excerpts = []
        allowance = MAX_TEXT // len(selected)
        with tempfile.TemporaryDirectory(prefix='filenest-archive-') as directory:
            for index, (row, info) in enumerate(selected):
                _check_cancel(cancel)
                # Use a generated basename to avoid device names, alternate streams,
                # traversal, and collisions across members on Windows.
                basename = PurePosixPath(row.name).name
                subdir = Path(directory) / str(index)
                subdir.mkdir()
                suffix = PurePosixPath(basename).suffix
                safe_suffix = suffix if len(suffix) <= 16 and suffix[1:].isascii() and suffix[1:].isalnum() else ''
                from file_formats import TEXT_FILENAMES
                filename = basename.lower() if basename.lower() in TEXT_FILENAMES else 'item' + safe_suffix.lower()
                target = subdir / filename
                copied = 0
                with _archive_errors(), opener(info) as stream, target.open('xb') as out:
                    while True:
                        _check_cancel(cancel)
                        block = stream.read(min(CHUNK, row.size - copied + 1))
                        if not block:
                            break
                        copied += len(block)
                        if copied > row.size:
                            raise ArchiveIssue('압축 항목의 실제 크기가 목록과 다릅니다.')
                        out.write(block)
                if copied != row.size:
                    raise ArchiveIssue('압축 항목 데이터가 잘렸습니다.')
                parts, scope = extract(target)
                text = '\n'.join(part['text'] for part in parts
                                 if part.get('type') == 'input_text' and part.get('text'))
                if not text.strip():
                    raise ArchiveIssue(f'{row.name}에서 분석할 글자를 추출하지 못했습니다 ({scope}).')
                # Limit each member independently so a long first item cannot hide the rest.
                excerpts.append({'type': 'input_text', 'text': f'[{row.name}]\n{text[:allowance]}'})
                target.unlink()
        return excerpts, f'압축 내부 선택 항목 {len(selected)}개 · 글자 일부 분석'
