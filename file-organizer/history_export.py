"""Export a stream of locally persisted activity to a user-selected directory."""
import csv
from datetime import datetime
import errno
import json
import os
from pathlib import Path
import tempfile
import unicodedata
import uuid


def _cell(value):
    # Excel can interpret formulas even inside quoted CSV fields. Inspect folded
    # characters but keep the original Korean, punctuation, spaces and newlines.
    text = '' if value is None else str(value)
    folded = unicodedata.normalize('NFKC', text)
    first = next((c for c in folded if not c.isspace() and unicodedata.category(c) not in ('Cc', 'Cf')), '')
    if first in ('=', '+', '-', '@') or text.startswith(('\t', '\r', '\n')):
        return "'" + text
    return text


def _publish(temporary, destination):
    # Windows rename fails if the destination exists. On POSIX a hard link
    # publishes the finished file without replacing another export.
    if os.name == 'nt':
        temporary.rename(destination)
        return
    try:
        os.link(temporary, destination)
        return
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.ENOSYS):
            raise
    # FAT and some network mounts have no hard links. Reserve an unused name
    # exclusively before replacing our own empty reservation.
    with destination.open('xb'):
        pass
    try:
        temporary.replace(destination)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def export_history(directory, events, *, cancel=None):
    """Write all supplied AppStorage.iter_events rows. Return (CSV path, row count).

    directory is the export destination. The caller independently selects
    the runtime storage and optional source-folder filter. An empty iterator
    produces a header-only CSV. cancel may be a threading.Event.
    """
    directory = Path(directory).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise NotADirectoryError('기록 CSV를 저장할 폴더를 선택하세요.')

    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise InterruptedError('기록 내보내기를 취소했습니다.')

    check_cancel()
    rows = iter(events)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, prefix='.hochi-history-',
                                         suffix='.tmp', delete=False, newline='',
                                         encoding='utf-8-sig') as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
            writer.writerow(('기록 시각', '작업 종류', '작업 폴더', '상세 (JSON)'))
            count = 0
            for event in rows:
                check_cancel()
                detail = json.dumps(event['details'], ensure_ascii=False, separators=(',', ':'), allow_nan=False)
                writer.writerow((_cell(event['created_at']), _cell(event['kind']), _cell(event['source']), detail))
                count += 1
            stream.flush()
            os.fsync(stream.fileno())
        check_cancel()
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        while True:
            target = directory / f'FileNest-기록-{stamp}-{uuid.uuid4().hex}.csv'
            try:
                _publish(temporary, target)
                return target, count
            except FileExistsError:
                check_cancel()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        close = getattr(rows, 'close', None)
        if close:
            close()
