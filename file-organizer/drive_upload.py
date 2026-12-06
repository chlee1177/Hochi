"""Preview a local output tree and explicitly upload its approved bytes to Drive."""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import mimetypes
import os
from pathlib import Path, PurePosixPath
import sqlite3
import stat
import tempfile

from google_login_config import load_google_config


FOLDER_MIME = 'application/vnd.google-apps.folder'
DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
BLOCK = 1024 * 1024
FIELDS = 'id,name,mimeType,parents,trashed,appProperties,size,md5Checksum,sha256Checksum'


class DriveProblem(ValueError):
    """A short message safe to display in the desktop window."""


@dataclass(frozen=True)
class UploadFile:
    relative: str
    size: int
    sha256: str
    md5: str


@dataclass(frozen=True)
class UploadPlan:
    root: Path
    directories: tuple
    files: tuple


@dataclass
class DriveSession:
    service: object
    account: str
    account_id: str


def connect_drive():
    config = load_google_config()
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    import google_auth_httplib2
    import httplib2

    flow = InstalledAppFlow.from_client_config(config, [DRIVE_SCOPE], autogenerate_code_verifier=True)
    try:
        credentials = flow.run_local_server(host='127.0.0.1', port=0, timeout_seconds=180,
                                            prompt='select_account consent', access_type='offline',
                                            authorization_prompt_message=None,
                                            success_message='FileNest: You can close this window.')
        http = google_auth_httplib2.AuthorizedHttp(credentials, http=httplib2.Http(timeout=60))
        service = build('drive', 'v3', http=http, cache_discovery=False, static_discovery=True)
        user = service.about().get(fields='user(displayName,emailAddress,permissionId)').execute()['user']
        if not user.get('permissionId'):
            raise DriveProblem('Google 계정 식별 정보를 확인할 수 없습니다.')
        return DriveSession(service, user.get('emailAddress') or user.get('displayName') or 'Google 계정',
                            user['permissionId'])
    except Exception:
        # OAuth exceptions can contain a callback URI, authorization code or server response.
        raise DriveProblem('Google 로그인을 완료하지 못했습니다. 브라우저 승인, Drive API 설정과 네트워크를 확인하세요.') from None


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise DriveProblem('작업을 취소했습니다. 이미 업로드된 항목은 Drive에 남습니다.')


def _linked(path):
    entry = path.lstat()
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _safe_path(path):
    if '..' in path.parts or any(_linked(p) for p in (*reversed(path.parents), path)):
        raise DriveProblem('링크 또는 상위 경유 경로는 업로드할 수 없습니다.')


def _internal(name):
    name = name.casefold()
    return (name.startswith(('.hochi-', '.hochi.')) or name in ('.git', '.venv', '__pycache__')
            or name.startswith('.journal-') and name.endswith('.tmp'))


def _read_file(root, relative, cancel, output=None):
    path = root / relative
    _safe_path(path)
    initial = path.lstat()
    if not stat.S_ISREG(initial.st_mode):
        raise DriveProblem(f'일반 파일이 아닙니다: {relative}')
    # Nonblocking open avoids waiting on a FIFO that replaced the approved file.
    flags = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
             | getattr(os, 'O_NONBLOCK', 0))
    sha = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    size = 0
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        _safe_path(path)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(initial, opened):
            raise DriveProblem(f'파일이 바뀌었습니다. 미리보기를 갱신하세요: {relative}')
        while True:
            _check(cancel)
            block = stream.read(BLOCK)
            if not block:
                break
            size += len(block)
            if size > opened.st_size:
                raise DriveProblem(f'읽는 중 파일이 바뀌었습니다: {relative}')
            sha.update(block)
            md5.update(block)
            if output is not None:
                output.write(block)
        final = os.fstat(stream.fileno())
        if size != opened.st_size or final.st_mtime_ns != opened.st_mtime_ns:
            raise DriveProblem(f'읽는 중 파일이 바뀌었습니다: {relative}')
    return UploadFile(relative, size, sha.hexdigest(), md5.hexdigest())


def preview_upload(root, cancel=None, *, exclude=None):
    root = Path(root).expanduser().absolute()
    private = Path(exclude).resolve() if exclude is not None else None
    if private is not None and root.is_relative_to(private):
        raise DriveProblem('FileNest 데이터 폴더 외부의 정리 결과를 선택하세요.')
    if not root.is_dir() or not root.name:
        raise DriveProblem('정리 결과 폴더가 없습니다. 파일 이동과 저장 위치를 확인하세요.')
    _safe_path(root)
    files, directories = [], []

    def failed(error):
        raise error

    for directory, dirs, names in os.walk(root, followlinks=False, onerror=failed):
        _check(cancel)
        base = Path(directory)
        _safe_path(base)
        dirs[:] = sorted(n for n in dirs if base / n != private and not _internal(n) and not _linked(base / n))
        if base != root:
            directories.append(base.relative_to(root).as_posix())
        for name in sorted(names):
            _check(cancel)
            path = base / name
            if not _internal(name) and not _linked(path) and stat.S_ISREG(path.lstat().st_mode):
                files.append(_read_file(root, path.relative_to(root).as_posix(), cancel))
    return UploadPlan(root, tuple(directories), tuple(files))


def _state_file():
    if os.name == 'nt':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    else:
        base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
    return base / 'FileNest' / 'drive-ids.sqlite3'


def _key(*parts):
    return hashlib.sha256('\0'.join(parts).encode('utf-8')).hexdigest()


def _owned_children(files, key, parent):
    query = f"'{parent}' in parents and trashed = false and appProperties has {{ key='filenestKey' and value='{key}' }}"
    result = files.list(q=query, spaces='drive', fields='files(id)', pageSize=2).execute(num_retries=2)
    return [row['id'] for row in result.get('files', ())]


def _id_for(files, db, key, parent):
    row = db.execute('SELECT remote_id FROM items WHERE item_key=?', (key,)).fetchone()
    if row:
        return row[0]
    # Reserve the ID durably before POST, so even a lost create response can be retried.
    matches = _owned_children(files, key, parent)
    if len(matches) > 1:
        raise DriveProblem('같은 경로에 대응하는 Drive 항목이 여러 개입니다. 중복 항목을 확인하세요.')
    proposed = matches[0] if matches else files.generateIds(count=1, space='drive', type='files').execute(num_retries=2)['ids'][0]
    with db:
        db.execute('INSERT OR IGNORE INTO items VALUES (?,?)', (key, proposed))
    return db.execute('SELECT remote_id FROM items WHERE item_key=?', (key,)).fetchone()[0]


def _get(files, remote_id):
    try:
        return files.get(fileId=remote_id, fields=FIELDS).execute(num_retries=2)
    except Exception as error:
        if getattr(getattr(error, 'resp', None), 'status', None) == 404:
            return None
        raise


def _matches(item, local):
    return (str(item.get('size')) == str(local.size) and item.get('md5Checksum') == local.md5
            and (not item.get('sha256Checksum') or item['sha256Checksum'] == local.sha256))


def _check_location(item, parent, name, key, folder, files, check_root=False):
    parents = item.get('parents', ())
    correct_parent = parent in parents
    if parent == 'root':
        # Google returns the real root ID in metadata. The limited drive.file scope
        # allows listing our root folder without reading the user's root metadata.
        correct_parent = bool(parents)
        if check_root and correct_parent:
            correct_parent = item['id'] in _owned_children(files, key, parent)
    if (item.get('trashed') or item.get('name') != name or not correct_parent
            or item.get('appProperties', {}).get('filenestKey') != key
            or (item.get('mimeType') == FOLDER_MIME) != folder):
        raise DriveProblem(f'Drive의 «{name}» 위치, 이름 또는 상태가 바뀌었습니다. 원래 위치로 복원한 뒤 다시 시도하세요.')


def _write_item(files, db, key, parent, name, local, stream, cancel):
    folder = local is None
    remote_id = _id_for(files, db, key, parent)
    remote = _get(files, remote_id)
    if remote is not None:
        _check_location(remote, parent, name, key, folder, files, check_root=True)
        if folder or _matches(remote, local):
            return remote_id, 'skipped'

    mime = FOLDER_MIME if folder else (mimetypes.guess_type(name)[0] or 'application/octet-stream')
    body = {'id': remote_id, 'name': name, 'mimeType': mime,
            'parents': [parent], 'appProperties': {'filenestKey': key}}
    kwargs = {'fields': FIELDS}
    resumable = not folder and local.size > 8 * BLOCK
    if not folder:
        from googleapiclient.http import MediaIoBaseUpload
        stream.seek(0)
        kwargs['media_body'] = MediaIoBaseUpload(stream, mimetype=mime, chunksize=8 * BLOCK, resumable=resumable)
    request = (files.create(body=body, **kwargs) if remote is None
               else files.update(fileId=remote_id, body={}, **kwargs))
    _check(cancel)
    conflicted = False
    try:
        if resumable:
            result = None
            while result is None:
                _check(cancel)
                _, result = request.next_chunk(num_retries=2)
        else:
            result = request.execute(num_retries=0)
    except Exception as error:
        # Another run may have just created exactly the same pre-generated Drive ID.
        if getattr(getattr(error, 'resp', None), 'status', None) != 409:
            raise
        conflicted = True
        result = _get(files, remote_id)
        if result is None:
            raise
    _check_location(result, parent, name, key, folder, files, check_root=conflicted)
    if result.get('id') != remote_id or (not folder and not _matches(result, local)):
        raise DriveProblem(f'Drive에 저장된 항목을 확인할 수 없습니다. 미리보기 후 재시도하세요: {name}')
    return remote_id, 'updated' if remote is not None else 'created'


def upload_plan(session, plan, cancel=None, progress=None, *, state_path=None):
    """Only upload listed paths, checking each approved checksum against a private copy."""
    _check(cancel)
    files = session.service.files()
    state = Path(state_path) if state_path is not None else _state_file()
    state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    totals = dict(created=0, updated=0, skipped=0)
    namespace = _key(session.account_id, os.path.normcase(str(plan.root)))
    folders = {}
    with closing(sqlite3.connect(state, timeout=30)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS items (item_key TEXT PRIMARY KEY, remote_id TEXT NOT NULL)')
        for relative in ('', *plan.directories):
            _check(cancel)
            where = plan.root / relative
            _safe_path(where)
            if not where.is_dir():
                raise DriveProblem('폴더가 바뀌었습니다. 미리보기를 갱신하세요.')
            rel = PurePosixPath(relative)
            parent = folders[rel.parent.as_posix()] if relative else 'root'
            key = _key(namespace, 'folder', relative)
            folder_id, _ = _write_item(files, db, key, parent, where.name, None, None, cancel)
            folders[rel.as_posix()] = folder_id
        for index, local in enumerate(plan.files, 1):
            _check(cancel)
            if progress:
                progress(index, len(plan.files), local.relative)
            rel = PurePosixPath(local.relative)
            with tempfile.TemporaryFile() as stream:
                if _read_file(plan.root, local.relative, cancel, stream) != local:
                    raise DriveProblem(f'미리보기 이후 파일이 바뀌었습니다: {local.relative}')
                key = _key(namespace, 'file', local.relative)
                _, action = _write_item(files, db, key, folders[rel.parent.as_posix()],
                                        rel.name, local, stream, cancel)
                totals[action] += 1
    return totals
