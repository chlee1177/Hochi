"""Shared FileNest settings, draft plans, activity history and daily local logs."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
import uuid

APPLICATION_ID = 0x464e5354  # FNST
SCHEMA_VERSION = 1
WINDOWS_DATA_DIR = r'C:\FileNest'
MAX_DRAFT_BYTES = 32 * 1024 * 1024
COUNT_FIELDS = frozenset(
    'count total files folders held moves scanned analyzed processed skipped created '
    'updated removed renamed unchanged failed bytes uploaded cancelled restored groups '
    'versions selected added modified deleted copied duplicates'.split())
BOOLEAN_FIELDS = frozenset(('automatic', 'recursive', 'success'))
SECRET_FIELD = re.compile(
    r'(^|_)(api_?key|access_?key|secret|pass(word|phrase)?|token|credentials?|cookie|'
    r'authorization|auth|session|prompt|original|raw_?(text|content)|ocr_?preview)($|_)')
SCHEMA = (
    'CREATE TABLE IF NOT EXISTS settings (scope TEXT NOT NULL, name TEXT NOT NULL, '
    'value TEXT NOT NULL, PRIMARY KEY(scope, name)) WITHOUT ROWID',
    'CREATE TABLE IF NOT EXISTS folders (identity TEXT PRIMARY KEY, path TEXT NOT NULL, '
    'sequence INTEGER NOT NULL)',
    'CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, '
    'kind TEXT NOT NULL, source_key TEXT NOT NULL, source TEXT, details TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS events_source ON events(source_key, id)',
    'CREATE TABLE IF NOT EXISTS drafts (source TEXT NOT NULL, destination TEXT NOT NULL, '
    'payload TEXT NOT NULL, PRIMARY KEY(source, destination)) WITHOUT ROWID',
    'CREATE TABLE IF NOT EXISTS pending_logs (id INTEGER PRIMARY KEY, uid TEXT NOT NULL, '
    'day TEXT NOT NULL, entry TEXT NOT NULL)',
)


class StorageError(ValueError):
    """The user can repair or choose their data directory without losing state."""


def default_data_dir():
    override = os.environ.get('FILENEST_DATA_DIR')
    if override:
        return Path(override).expanduser()
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\FileNest') as key:
                value, kind = winreg.QueryValueEx(key, 'DataDir')
        except FileNotFoundError:
            return Path(WINDOWS_DATA_DIR)
        except OSError as exc:
            raise StorageError('FileNest 설치 정보의 데이터 폴더를 읽을 수 없습니다.') from exc
        if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not value:
            raise StorageError('FileNest 설치 정보의 데이터 폴더 값이 올바르지 않습니다.')
        return Path(os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else value)
    base = os.environ.get('XDG_DATA_HOME')
    if base and Path(base).is_absolute():
        return Path(base) / 'FileNest'
    return Path.home() / '.local' / 'share' / 'FileNest'


def _check_path(path, directory=False):
    # These names belong to FileNest. Refuse links or unexpected file types
    # before SQLite or the logger opens an existing user-selected location.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not stat.S_ISDIR(info.st_mode) if directory else
                (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1))):
        raise StorageError(f'FileNest 저장 경로에 링크 또는 다른 종류의 파일이 있습니다 ({path}).')


def _now():
    return datetime.now().astimezone()


def _folder(path):
    if path is None or not str(path).strip() or '\x00' in str(path):
        raise StorageError('작업 폴더 경로를 확인하세요.')
    try:
        full = str(Path(path).expanduser().resolve(strict=False))
    except (ValueError, OSError, RuntimeError) as exc:
        raise StorageError('작업 폴더 경로를 확인하세요.') from exc
    return os.path.normcase(full), full


def _json(value, byte_limit):
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        if len(text.encode('utf-8')) > byte_limit:
            raise StorageError('저장할 데이터가 크기 한도를 초과합니다.')
        return text
    except (TypeError, ValueError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, StorageError):
            raise
        raise StorageError('저장할 데이터 형식이 올바르지 않습니다.') from exc


def _private_field(name):
    # Handle desktop preference names using either snake_case or camelCase.
    split = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', name)
    return bool(SECRET_FIELD.search(split.lower())) or name.lower() == 'key'


def _check_settings(value, depth=0):
    if depth > 8:
        raise StorageError('설정 데이터의 깊이 한도를 초과합니다.')
    if isinstance(value, dict):
        for name, part in value.items():
            if not isinstance(name, str) or not re.fullmatch(r'[\w.-]{1,64}', name) or _private_field(name):
                raise StorageError('인증 정보·원문 또는 지원하지 않는 키는 설정에 저장할 수 없습니다.')
            _check_settings(part, depth + 1)
    elif isinstance(value, (list, tuple)):
        for part in value:
            _check_settings(part, depth + 1)


def _action(kind):
    if not isinstance(kind, str) or not re.fullmatch(r'[\w가-힣][\w가-힣 ·.\-]{0,63}', kind):
        raise StorageError('작업 기록에는 짧은 고정 작업 이름이 필요합니다.')
    return kind


def _details(data):
    # Only record counters, flags and exception *types*. Never persist arbitrary
    # messages, account addresses, prompts, file contents, file names or tokens.
    safe = {}
    if data is not None and not isinstance(data, dict):
        raise StorageError('작업 통계 형식을 확인하세요.')
    for key, value in (data or {}).items():
        if key in COUNT_FIELDS:
            if key == 'moves' and isinstance(value, (list, tuple)):
                value = len(value)
            if type(value) is int and 0 <= value <= 2**63 - 1:
                safe[key] = value
        elif key in BOOLEAN_FIELDS and isinstance(value, bool):
            safe[key] = value
        elif key == 'error_type' and isinstance(value, str) and re.fullmatch(
                r'[A-Za-z][A-Za-z0-9_]{0,59}(?:Error|Exception|Cancelled)|Cancelled', value):
            safe[key] = value
    return safe


class AppStorage:
    def __init__(self, root=None):
        chosen = default_data_dir() if root is None else Path(root).expanduser()
        if not chosen.is_absolute():
            raise StorageError('FileNest 데이터 폴더는 절대 경로로 지정하세요.')
        self.root = Path(os.path.abspath(chosen))
        self.db_path = self.root / 'db' / 'FileNest.sqlite3'
        self.log_dir = self.root / 'temp'
        try:
            for folder in (self.root, self.db_path.parent, self.log_dir):
                _check_path(folder, directory=True)
                folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            self._bootstrap()
            today = self.log_dir / f'{_now():%Y-%m-%d}.log'
            _check_path(today)
            today.open('ab').close()
            self._flush_logs()
        except (OSError, sqlite3.Error) as exc:
            raise self._failure() from exc

    def _failure(self):
        return StorageError(f'FileNest 데이터 폴더를 열거나 기록할 수 없습니다 ({self.root}). '
                            '폴더 접근 권한, 여유 공간과 데이터베이스 상태를 확인하세요.')

    @contextmanager
    def _connection(self, write=False):
        try:
            _check_path(self.db_path.parent, directory=True)
            for suffix in ('', '-journal', '-wal', '-shm'):
                _check_path(Path(str(self.db_path) + suffix))
            connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
            try:
                if write:
                    connection.execute('BEGIN IMMEDIATE')
                yield connection
                if write:
                    connection.commit()
            finally:
                # Closing also rolls back any incomplete transaction.
                connection.close()
        except (sqlite3.Error, OSError) as exc:
            raise self._failure() from exc

    def _bootstrap(self):
        with self._connection(write=True) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            if version > SCHEMA_VERSION and app_id == APPLICATION_ID:
                raise StorageError('데이터베이스가 더 새 버전의 FileNest에서 작성되었습니다. 프로그램을 업데이트하세요.')
            if app_id != APPLICATION_ID:
                sql = {row[0] for row in db.execute("SELECT sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
                expected = {statement.replace(' IF NOT EXISTS', '', 1) for statement in SCHEMA}
                fresh = not sql and version == 0
                known_schema = version == SCHEMA_VERSION and sql == expected
                if app_id or not (fresh or known_schema):
                    raise StorageError('기존 데이터베이스가 FileNest 형식이 아닙니다. 다른 데이터 폴더를 선택하세요.')
            for statement in SCHEMA:
                db.execute(statement)
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        # PRAGMA journal_mode returns BUSY immediately during simultaneous first
        # launches on some SQLite versions. Retry this idempotent setup only.
        deadline = time.monotonic() + 10
        while True:
            try:
                with self._connection() as db:
                    db.execute('PRAGMA journal_mode=WAL').fetchone()
                break
            except StorageError as exc:
                code = getattr(exc.__cause__, 'sqlite_errorcode', 0) & 0xff
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    def _load_settings(self, scope):
        with self._connection() as db:
            rows = db.execute('SELECT name,value FROM settings WHERE scope=?', (scope,))
            try:
                return {name: json.loads(value) for name, value in rows}
            except (ValueError, RecursionError) as exc:
                raise StorageError('FileNest에 저장된 설정을 읽을 수 없습니다. 데이터베이스를 확인하세요.') from exc

    def _save_settings(self, scope, mapping):
        if not isinstance(mapping, dict) or len(mapping) > 128:
            raise StorageError('저장할 설정 목록을 확인하세요.')
        _check_settings(mapping)
        values = [(scope, key, _json(value, 64 * 1024)) for key, value in mapping.items()]
        with self._connection(write=True) as db:
            db.executemany('INSERT INTO settings VALUES(?,?,?) ON CONFLICT(scope,name) '
                           'DO UPDATE SET value=excluded.value', values)

    def load_settings(self):
        return self._load_settings('')

    def save_settings(self, mapping):
        self._save_settings('', mapping)

    def load_project_settings(self, folder):
        return self._load_settings(_folder(folder)[0])

    def save_project_settings(self, folder, mapping):
        self._save_settings(_folder(folder)[0], mapping)

    def save_draft(self, source, destination, payload):
        if not isinstance(payload, dict):
            raise StorageError('검토 초안 형식이 올바르지 않습니다.')
        key = (_folder(source)[0], _folder(destination)[0])
        value = _json(payload, MAX_DRAFT_BYTES)
        with self._connection(write=True) as db:
            db.execute('INSERT INTO drafts VALUES(?,?,?) ON CONFLICT(source,destination) '
                       'DO UPDATE SET payload=excluded.payload', (*key, value))

    def load_draft(self, source, destination):
        with self._connection() as db:
            row = db.execute('SELECT payload FROM drafts WHERE source=? AND destination=?',
                             (_folder(source)[0], _folder(destination)[0])).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row[0])
        except (ValueError, RecursionError) as exc:
            raise StorageError('저장된 검토 초안을 읽을 수 없습니다.') from exc
        if not isinstance(data, dict):
            raise StorageError('저장된 검토 초안 형식이 올바르지 않습니다.')
        return data

    def delete_draft(self, source, destination):
        with self._connection(write=True) as db:
            db.execute('DELETE FROM drafts WHERE source=? AND destination=?',
                       (_folder(source)[0], _folder(destination)[0]))

    @staticmethod
    def _remember(db, key, path):
        db.execute('INSERT INTO folders(identity,path,sequence) '
                   'VALUES(?,?,(SELECT COALESCE(MAX(sequence),0)+1 FROM folders)) '
                   'ON CONFLICT(identity) DO UPDATE SET path=excluded.path, sequence=excluded.sequence',
                   (key, path))
        db.execute('DELETE FROM folders WHERE identity IN '
                   '(SELECT identity FROM folders ORDER BY sequence DESC LIMIT -1 OFFSET 100)')

    def remember_folder(self, path, *, make_current=False):
        key, canonical = _folder(path)
        with self._connection(write=True) as db:
            self._remember(db, key, canonical)
            if make_current:
                db.execute("INSERT INTO settings VALUES('','last_folder',?) "
                           "ON CONFLICT(scope,name) DO UPDATE SET value=excluded.value", (_json(canonical, 65536),))

    def recent_folders(self, limit=20):
        with self._connection() as db:
            rows = db.execute('SELECT path FROM folders ORDER BY sequence DESC LIMIT ?',
                              (max(0, min(100, int(limit))),))
            return [row[0] for row in rows]

    def _emit(self, kind, source, details, history):
        stamp = _now()
        now, day = stamp.isoformat(timespec='milliseconds'), stamp.date().isoformat()
        kind, safe = _action(kind), _details(details)
        key, path = _folder(source) if source is not None else ('', None)
        uid = uuid.uuid4().hex
        # Source paths are retained only in SQLite. The log contains fixed action
        # names and counters so users can share diagnostics without file names.
        entry = _json({'id': uid, 'created_at': now, 'kind': kind, 'details': safe}, 4096)
        with self._connection(write=True) as db:
            if history:
                db.execute('INSERT INTO events(created_at,kind,source_key,source,details) VALUES(?,?,?,?,?)',
                           (now, kind, key, path, _json(safe, 2048)))
                if path:
                    self._remember(db, key, path)
            db.execute('INSERT INTO pending_logs(uid,day,entry) VALUES(?,?,?)', (uid, day, entry))
        self._flush_logs()

    def add_event(self, kind, source=None, details=None):
        self._emit(kind, source, details, history=True)

    def log_event(self, kind, source=None, details=None):
        self._emit(kind, source, details, history=False)

    def _flush_logs(self):
        # Separate durable outbox and delivery. The SQLite write lock orders
        # writers across processes. A crash after append but before DELETE can
        # only leave the oldest row's id as the last line of its daily log.
        while True:
            with self._connection(write=True) as db:
                row = db.execute('SELECT id,uid,day,entry FROM pending_logs ORDER BY id LIMIT 1').fetchone()
                if row is None:
                    return
                identity, uid, day, entry = row
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                    raise StorageError('FileNest 로그 날짜가 손상되었습니다.')
                line = entry.encode('utf-8') + b'\n'
                try:
                    target = self.log_dir / (day + '.log')
                    _check_path(self.log_dir, directory=True)
                    _check_path(target)
                    with target.open('a+b') as output:
                        end = output.seek(0, os.SEEK_END)
                        output.seek(max(0, end - len(line)))
                        tail = output.read()
                        if tail != line:
                            fragment = tail.rsplit(b'\n', 1)[-1]
                            if line.startswith(fragment):
                                output.write(line[len(fragment):])
                            else:
                                output.write(b'\n' + line)
                        output.flush()
                        os.fsync(output.fileno())
                except OSError as exc:
                    raise StorageError(f'작업 기록은 DB에 보관했습니다. 로그 폴더의 권한과 여유 공간을 확인하세요 ({self.log_dir}).') from exc
                db.execute('DELETE FROM pending_logs WHERE id=? AND uid=?', (identity, uid))

    def _iter(self, source, limit):
        sql = 'SELECT created_at,kind,source,details FROM events'
        params = []
        if source is not None:
            sql += ' WHERE source_key=?'
            params.append(_folder(source)[0])
        sql += ' ORDER BY id DESC'
        if limit is not None:
            sql += ' LIMIT ?'
            params.append(limit)
        with self._connection() as db:
            for stamp, kind, path, details in db.execute(sql, params):
                yield {'created_at': stamp, 'kind': kind, 'source': path, 'details': json.loads(details)}

    def iter_events(self, source=None):
        return self._iter(source, None)

    def recent_events(self, source=None, limit=100):
        return list(self._iter(source, max(0, min(1000, int(limit)))))
