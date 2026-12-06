"""Restart checks against the desktop entry point and an isolated user database."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / 'file-organizer'
sys.path.insert(0, str(APP))


def controls(parent):
    for child in parent.winfo_children():
        yield child
        yield from controls(child)


def scenario(phase, base):
    import tkinter as tk
    from tkinter import ttk
    from app import App
    from app_storage import AppStorage
    from project import atomic_json

    source = base / '원본 자료'
    output = base / '보관 장소'
    profile = base / '프로그램 데이터'
    secret = 'mock-API-credential-never-on-disk'
    root = tk.Tk()
    errors = []
    root.report_callback_exception = lambda *error: errors.append(error)
    if phase == 'first':
        source.mkdir()
        (source / '녹음.mp3').write_bytes(b'fixture')
        old_output = base / '기존 보관'
        old_output.mkdir()
        atomic_json(source / '.hochi-project.json', {'output': str(old_output), 'quiet_days': 13})
    app = App(root, data_dir=profile)
    root.update()
    if phase == 'first':
        assert not app.folder.get() and not app.monitor_enabled.get()
        app.folder.set(str(source))
        root.update()
        assert app.output_folder.get() == str(old_output)
        assert app.quiet_days.get() == 13
        assert app.storage.load_project_settings(source)['quiet_days'] == 13
        app.project_output_draft.set(str(output))
        app.project_days_draft.set('16')
        app.project_save_button.invoke()
        app.open_settings()
        dialog = app.settings_dialog
        children = list(controls(dialog))
        chooser = next(w for w in children if isinstance(w, ttk.Combobox))
        chooser.set('Codex CLI · ChatGPT')
        chooser.event_generate('<<ComboboxSelected>>')
        key = next(w for w in children if isinstance(w, ttk.Entry) and w.cget('show'))
        key.insert(0, secret)
        for label in ('하위 폴더 포함', '지원되는 파일 내용도 분석'):
            next(w for w in children if isinstance(w, ttk.Checkbutton) and w.cget('text') == label).invoke()
        entries = [w for w in children if w.winfo_class() == 'TEntry' and w is not chooser]
        entries[-1].insert(0, '프로젝트 키워드')
        next(w for w in children if isinstance(w, ttk.Button) and w.cget('text') == '저장').invoke()
        assert app.key.get() == secret
        app.ollama_model.set('sample-local:latest')
        app.ollama_url.set('http://127.0.0.1:18462')
        app.monitor_enabled.set(True)
        app.toggle_monitor()
        deadline = time.monotonic() + 8
        while app.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.015)
        assert not app.busy and app.monitor_enabled.get()
        app.close()
    elif phase == 'reopen':
        assert app.folder.get() == str(source)
        assert app.output_folder.get() == str(output)
        assert app.quiet_days.get() == 16
        assert app.provider.get() == 'codex'
        assert app.ollama_model.get() == 'sample-local:latest'
        assert app.ollama_url.get() == 'http://127.0.0.1:18462'
        assert not app.recursive.get() and not app.use_content.get()
        assert app.sensitive_terms.get() == '프로젝트 키워드'
        assert not app.key.get() and app.monitor_enabled.get()
        deadline = time.monotonic() + 8
        while not app.version_items and time.monotonic() < deadline:
            root.update()
            time.sleep(.02)
        assert app.version_items and not app.busy
        app.open_settings()
        for w in controls(app.settings_dialog):
            if isinstance(w, ttk.Checkbutton) and w.cget('text') == '하위 폴더 포함':
                w.invoke()
        app.settings_dialog.destroy()  # Closing a draft must not write preferences.
        assert not app.recursive.get()
        app.close()
    elif phase == 'missing-output':
        assert app.folder.get() == str(source) and not app.monitor_enabled.get()
        assert '일시 중지' in app.monitor_hint.get() and not output.exists()
        app.close()
        assert AppStorage(profile).load_project_settings(source)['monitor_enabled']
    elif phase == 'missing':
        assert not app.folder.get() and not app.monitor_enabled.get() and app.engine is None
        assert '찾을 수 없' in app.status.get()
        app.close()
        assert not source.exists()
        assert AppStorage(profile).load_settings()['last_folder'] == str(source)
    assert not errors, errors


@unittest.skipUnless(os.name == 'nt' or sys.platform == 'darwin' or os.environ.get('DISPLAY'),
                     'requires Tk desktop or Xvfb')
class DesktopPersistence(unittest.TestCase):
    def test_storage_failure_has_an_actionable_startup_dialog(self):
        from app import run_desktop
        from app_storage import StorageError
        with (patch('app.AppStorage', side_effect=StorageError('데이터 폴더 권한 부족')),
              patch('app.messagebox.showerror') as show):
            self.assertEqual(run_desktop(), 1)
            self.assertIn('접근 권한', show.call_args.args[1])

    def test_reopen_and_missing_workspace_across_processes(self):
        from app_storage import AppStorage
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            env = dict(os.environ, HOCHI_AI_KEY='')
            for phase in ('first', 'reopen', 'missing-output', 'missing'):
                if phase == 'missing-output':
                    (base / '보관 장소').rename(base / '보관 디스크 분리')
                if phase == 'missing':
                    (base / '원본 자료').rename(base / '외장 디스크 분리')
                proc = subprocess.run([sys.executable, __file__, phase, str(base)], env=env,
                                      capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            st = AppStorage(base / '프로그램 데이터')
            self.assertNotIn('key', st.load_settings())
            raw = b''.join(p.read_bytes() for p in st.root.rglob('*') if p.is_file())
            self.assertNotIn(b'mock-API-credential-never-on-disk', raw)
            logs = [p.read_text(encoding='utf-8') for p in st.log_dir.glob('*.log')]
            self.assertTrue(any('앱 종료' in log and '앱 시작' in log for log in logs))
            self.assertFalse(any('프로젝트 키워드' in log for log in logs))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] in ('first', 'reopen', 'missing-output', 'missing'):
        scenario(sys.argv[1], Path(sys.argv[2]))
    else:
        unittest.main()
