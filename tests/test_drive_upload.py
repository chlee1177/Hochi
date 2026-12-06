import hashlib
import json
from pathlib import Path
import os
import re
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
import configure_google_login
import drive_upload
from drive_upload import DriveProblem, DriveSession, preview_upload, upload_plan
import google_login_config


class ResponseError(Exception):
    def __init__(self, status):
        self.resp = SimpleNamespace(status=status)


class Request:
    def __init__(self, execute):
        self.method = execute

    def execute(self, **kwargs):
        return self.method()

    def next_chunk(self, **kwargs):
        return None, self.method()


class Files:
    """Small in-memory Drive including generated IDs, actual media bytes and parent metadata."""
    def __init__(self):
        self.data = {}
        self.serial = 0
        self.lose_file_response = False
        self.bad_checksum = False

    def generateIds(self, **kwargs):
        self.serial += 1
        return Request(lambda: {'ids': [f'id{self.serial}']})

    def get(self, fileId, **kwargs):
        def get_result():
            if fileId not in self.data:
                raise ResponseError(404)
            return self.data[fileId]
        return Request(get_result)

    def list(self, q, **kwargs):
        key = re.search(r"value='([0-9a-f]+)'", q)[1]
        parent = re.search(r"^'([^']+)' in parents", q)[1]
        parent = 'real-root' if parent == 'root' else parent
        return Request(lambda: {'files': [x for x in self.data.values() if x['parents'] == [parent]
                                           and not x.get('trashed') and x.get('appProperties', {}).get('filenestKey') == key]})

    def _media(self, item, media):
        if media is not None:
            content = media.getbytes(0, media.size())
            item.update(content=content, size=str(len(content)), md5Checksum=hashlib.md5(content).hexdigest(),
                        sha256Checksum=hashlib.sha256(content).hexdigest())
            if self.bad_checksum:
                item['sha256Checksum'] = 'wrong'
            if self.lose_file_response:
                self.lose_file_response = False
                raise ConnectionError('lost response')
        return item

    def create(self, body, media_body=None, **kwargs):
        def create_result():
            if body['id'] in self.data:
                raise ResponseError(409)
            item = self.data[body['id']] = dict(body, trashed=False)
            if item['parents'] == ['root']:
                item['parents'] = ['real-root']
            return self._media(item, media_body)
        return Request(create_result)

    def update(self, fileId, body, media_body, **kwargs):
        return Request(lambda: self._media(self.data[fileId], media_body))


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / '한글 정리'
        self.root.mkdir()
        self.ledger = self.base / 'ids.sqlite3'
        self.files = Files()
        self.google = DriveSession(SimpleNamespace(files=lambda: self.files), 'example account', 'account1')

    def put(self, path, content):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def upload(self, plan, **kwargs):
        return upload_plan(self.google, plan, state_path=self.ledger, **kwargs)

    def test_preview_and_idempotent_upload(self):
        self.put('보고서/초안.txt', b'v1')
        self.put('비어있는 파일', b'')
        (self.root / '빈 폴더').mkdir()
        self.put('.hochi-journal.json', b'journal')
        self.put('nested/.git/secret', b'token')
        self.put('nested/.hochi-index.sqlite3-wal', b'secret')
        self.put('.journal-abcdef.tmp', b'secret')
        plan = preview_upload(self.root)
        self.assertEqual(set(plan.directories), {'보고서', '빈 폴더', 'nested'})
        self.assertEqual({f.relative for f in plan.files}, {'보고서/초안.txt', '비어있는 파일'})
        self.assertFalse(self.files.data)
        self.assertEqual(self.upload(plan), dict(created=2, updated=0, skipped=0))
        self.assertEqual(self.upload(plan), dict(created=0, updated=0, skipped=2))
        self.ledger.unlink()
        self.assertEqual(self.upload(plan), dict(created=0, updated=0, skipped=2))
        data = {v['name']: v for v in self.files.data.values()}
        self.assertEqual(data['초안.txt']['parents'], [data['보고서']['id']])
        self.assertEqual(data['빈 폴더']['parents'], [data[self.root.name]['id']])
        self.put('보고서/초안.txt', b'new')
        self.assertEqual(self.upload(preview_upload(self.root)), dict(created=0, updated=1, skipped=1))
        self.assertEqual(self.files.data[data['초안.txt']['id']]['content'], b'new')

    def test_tampered_or_unapproved_files_never_sent(self):
        self.put('approved', b'old')
        plan = preview_upload(self.root)
        self.put('approved', b'changed')
        self.put('new', b'unapproved')
        with self.assertRaisesRegex(DriveProblem, '바뀌'):
            self.upload(plan)
        self.assertFalse(any('content' in x for x in self.files.data.values()))

    def test_links_and_link_swaps(self):
        self.put('folder/a', b'approved')
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'a').write_bytes(b'sensitive')
        try:
            (self.root / 'link').symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        plan = preview_upload(self.root)
        self.assertEqual(plan.directories, ('folder',))
        (self.root / 'folder').rename(self.root / 'was-folder')
        (self.root / 'folder').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(DriveProblem, '링크'):
            self.upload(plan)
        self.assertFalse(any('content' in x for x in self.files.data.values()))

    def test_lost_response_reuses_remote_id(self):
        self.put('sample.bin', b'payload')
        self.files.lose_file_response = True
        plan = preview_upload(self.root)
        with self.assertRaises(ConnectionError):
            self.upload(plan)
        self.assertEqual(self.upload(plan)['skipped'], 1)
        self.assertEqual(len(self.files.data), 2)

    def test_foreign_file_same_name_and_moved_filenest_files(self):
        self.put('same', b'ours')
        self.files.data['other'] = {'id': 'other', 'name': 'same', 'parents': ['real-root'], 'content': b'foreign'}
        plan = preview_upload(self.root)
        self.upload(plan)
        self.assertEqual(self.files.data['other']['content'], b'foreign')
        owned = next(v for k,v in self.files.data.items() if k != 'other' and v['name'] == 'same')
        original_parent = owned['parents']
        owned['parents'] = ['moved']
        with self.assertRaisesRegex(DriveProblem, '위치'):
            self.upload(plan)
        owned['parents'] = original_parent
        root = next(v for v in self.files.data.values() if v['name'] == self.root.name)
        root['parents'] = ['moved']
        with self.assertRaisesRegex(DriveProblem, '위치'):
            self.upload(plan)

    def test_cancel_and_invalid_remote_checksum(self):
        self.put('file', b'abc')
        cancel = threading.Event()
        cancel.set()
        with self.assertRaisesRegex(DriveProblem, '취소'):
            self.upload(preview_upload(self.root), cancel=cancel)
        self.assertFalse(self.files.data)
        self.files.bad_checksum = True
        with self.assertRaisesRegex(DriveProblem, '확인'):
            self.upload(preview_upload(self.root))

    def test_service_reads_immutable_approved_copy(self):
        file = self.put('archive.bin', os.urandom(16))
        approved = file.read_bytes()
        original = self.files.create
        def modifying(**kwargs):
            if kwargs.get('media_body'):
                file.write_bytes(b'replaced before media read')
            return original(**kwargs)
        self.files.create = modifying
        self.upload(preview_upload(self.root))
        data = next(v for v in self.files.data.values() if v['name'] == file.name)
        self.assertEqual(data['content'], approved)

    def test_large_resumable_upload(self):
        self.put('large.bin', b'A' * (8 * drive_upload.BLOCK + 1))
        self.assertEqual(self.upload(preview_upload(self.root))['created'], 1)


class GoogleLoginTests(unittest.TestCase):
    def test_config_roundtrip_and_wrong_client_type(self):
        source_config = {'installed': {'client_id': '123-abc.apps.googleusercontent.com', 'client_secret': 'sample',
                                       'private_key': 'never copy', 'refresh_token': 'never copy'}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'source.json'
            output = Path(tmp) / 'app.json'
            path.write_text(json.dumps(source_config), encoding='utf-8')
            with patch.object(configure_google_login, 'CONFIG_FILE', output):
                configure_google_login.configure(path)
            path.unlink()
            with patch.dict(os.environ, {}, clear=True), patch.object(google_login_config, 'CONFIG_FILE', output):
                config = google_login_config.load_google_config()
                output.unlink()
                with self.assertRaises(google_login_config.GoogleConfigError):
                    google_login_config.load_google_config()
            self.assertNotIn('private_key', config['installed'])
            self.assertNotIn('refresh_token', config['installed'])
            self.assertEqual(config['installed']['auth_uri'], google_login_config.GOOGLE_AUTH)
        for value in ({'web': source_config['installed']}, {'installed': dict(source_config['installed'], token_uri='https://other/')},
                      {'installed': {'client_id': '123-abc.apps.googleusercontent.com'}}):
            with self.assertRaises(google_login_config.GoogleConfigError):
                google_login_config.desktop_client(value)

    def test_flow_scope_pkce_loopback_and_in_memory_credentials(self):
        config = {'installed': {'client_id': 'id', 'client_secret': 'test'}}
        with patch.object(drive_upload, 'load_google_config', return_value=config), \
                patch('google_auth_oauthlib.flow.InstalledAppFlow.from_client_config') as create, \
                patch('google_auth_httplib2.AuthorizedHttp'), patch('googleapiclient.discovery.build') as build:
            build.return_value.about.return_value.get.return_value.execute.return_value = {
                'user': {'emailAddress': 'user@example.test', 'permissionId': 'user123'}}
            session = drive_upload.connect_drive()
            create.assert_called_once_with(config, [drive_upload.DRIVE_SCOPE], autogenerate_code_verifier=True)
            params = create.return_value.run_local_server.call_args.kwargs
            self.assertEqual((params['host'], params['port'], params['access_type']), ('127.0.0.1', 0, 'offline'))
            self.assertEqual(session.account, 'user@example.test')
            self.assertIs(session.service, build.return_value)

    def test_oauth_error_never_displays_callback(self):
        with patch.object(drive_upload, 'load_google_config', return_value={}), \
                patch('google_auth_oauthlib.flow.InstalledAppFlow.from_client_config') as create:
            create.return_value.run_local_server.side_effect = ValueError('private-oauth-code')
            with self.assertRaises(DriveProblem) as failure:
                drive_upload.connect_drive()
            self.assertNotIn('private-oauth-code', str(failure.exception))


class DriveDialogTests(unittest.TestCase):
    def test_preview_and_confirm_the_saved_output(self):
        import tkinter as tk
        from tkinter import ttk
        import cloud_ui

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display unavailable')
        self.addCleanup(root.destroy)
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'saved'
            (output / 'empty').mkdir(parents=True)
            (output / 'file.txt').write_text('local')
            app = SimpleNamespace(root=root, busy=False, cancel_event=threading.Event(), status=tk.StringVar(root),
                                  new_engine=lambda: SimpleNamespace(output=output, data_root=None),
                                  run=lambda task, done, cancellable: done(task()))
            fake = DriveSession(None, 'selected@example.test', 'account')
            with patch.object(cloud_ui, 'load_google_config', return_value={}), \
                    patch.object(cloud_ui, 'connect_drive', return_value=fake), \
                    patch.object(cloud_ui, 'upload_plan', return_value=dict(created=1, updated=0, skipped=0)) as upload, \
                    patch.object(cloud_ui.messagebox, 'askyesno', side_effect=(False, True)) as confirm:
                cloud_ui.open_drive_dialog(app)
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child
                        yield from descendants(child)
                widgets = list(descendants(app._drive_dialog))
                buttons = {w.cget('text'): w for w in widgets if isinstance(w, ttk.Button)}
                buttons['정리 결과 미리보기'].invoke()
                buttons['미리본 구조 업로드'].invoke()
                upload.assert_not_called()
                confirm.assert_not_called()
                buttons['Google로 로그인'].invoke()
                buttons['미리본 구조 업로드'].invoke()
                upload.assert_not_called()
                buttons['미리본 구조 업로드'].invoke()
                upload.assert_called_once()
                session, plan, _ = upload.call_args.args
                self.assertIs(session, fake)
                self.assertEqual(plan.root, output)
                self.assertEqual(plan.directories, ('empty',))
                self.assertEqual([f.relative for f in plan.files], ['file.txt'])
                self.assertIn(fake.account, confirm.call_args.args[1])
                buttons['연결 해제'].invoke()
                self.assertIsNone(app._drive_session)
                self.assertIn('disabled', buttons['미리본 구조 업로드'].state())


if __name__ == '__main__':
    unittest.main()
