"""Freeze FileNest, compile the per-user installer, and verify an isolated installation."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

HERE = Path(__file__).resolve().parent
DIST = HERE / 'dist'
VERSION = '2026.12.3.1'


def smoke(app, report, data_dir, *command):
    env = dict(os.environ, FILENEST_DATA_DIR=str(data_dir))
    result = subprocess.run([app, *(command or ('--check-bundle',)), report], env=env, timeout=150)
    if result.returncode or not report.is_file():
        message = report.read_text(encoding='utf-8') if report.is_file() else 'No report'
        raise RuntimeError(f'{app} failed the packaged smoke test: {message}')
    return json.loads(report.read_text(encoding='utf-8'))


def programs_folder():
    # CSIDL_PROGRAMS follows redirected/localized Start Menu folders.
    path = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 2, None, 0, path):
        raise OSError('Cannot resolve the current user Start Menu')
    return Path(path.value)


def verify_installer(installer):
    import winreg
    test_id = uuid4().hex
    key = r'Software\FileNest-test-' + test_id
    try:
        return _verify_install(installer, test_id, key)
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except FileNotFoundError:
            pass


def _verify_install(installer, test_id, key):
    from datetime import date
    import winreg
    with tempfile.TemporaryDirectory(prefix='FileNest-check-') as temp:
        temp = Path(temp)
        target = temp / '설치 경로'
        data_dir = temp / '데이터'
        sentinel = temp / '보관 문서.txt'
        sentinel.write_bytes(b'keep')
        shortcut = programs_folder() / ('FileNest-test-' + test_id) / 'FileNest.lnk'
        flags = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-']
        log = temp / 'setup.log'
        # A publisher's workstation must not install account-wide CLI tools as
        # part of an ordinary build. Selected-task checks run in a disposable OS.
        subprocess.run([installer, *flags, '/TASKS=', '/LOG=' + str(log),
                        '/DIR=' + str(target), '/FILENESTDATA=' + str(data_dir), '/FILENESTTEST=' + test_id],
                       check=True, timeout=180)
        try:
            setup_log = log.read_text(encoding='utf-8-sig', errors='replace')
            for provider in ('codex', 'claude'):
                if f'FileNest CLI {provider}: skipped' not in setup_log:
                    raise RuntimeError(f'Expected deselected {provider} installer task')
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                registered = Path(winreg.QueryValueEx(handle, 'DataDir')[0])
            if registered != data_dir:
                raise RuntimeError('The installer did not save the selected data directory')
            database = data_dir / 'db' / 'FileNest.sqlite3'
            if not database.is_file():
                raise RuntimeError('No initialized database after installation')
            app = target / 'FileNest.exe'
            checks = smoke(app, temp / 'installed-report.json', data_dir)
            for action in ('save', 'reopen'):
                smoke(app, temp / (action + '.json'), data_dir, '--check-session', action, temp)
            log_path = data_dir / 'temp' / (date.today().isoformat() + '.log')
            if not log_path.is_file() or not log_path.stat().st_size:
                raise RuntimeError('No daily log after restarting the installed app')
            checks['settings_and_history_after_restart'] = True
            # The second installer invocation omits /FILENESTDATA. An upgrade
            # must reuse the saved location and retain the first launch's work.
            subprocess.run([installer, *flags, '/TASKS=', '/DIR=' + str(target),
                            '/FILENESTTEST=' + test_id], check=True, timeout=180)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                if Path(winreg.QueryValueEx(handle, 'DataDir')[0]) != data_dir:
                    raise RuntimeError('Reinstallation changed the data directory')
            smoke(app, temp / 'reinstalled.json', data_dir, '--check-session', 'reopen', temp)
            checks['reinstall_preserved_settings'] = True
            checks['daily_log'] = True
            checks['installer_cli_tasks_deselected'] = True
            if not shortcut.is_file():
                raise RuntimeError('The installer did not create the Start Menu shortcut')
        finally:
            subprocess.run([target / 'unins000.exe', *flags], check=True, timeout=180)
        if (target / 'FileNest.exe').exists() or shortcut.exists() or sentinel.read_bytes() != b'keep':
            raise RuntimeError('Uninstall check failed')
        if not database.is_file() or not log_path.is_file():
            raise RuntimeError('Uninstall removed app data')
        checks['data_retained_after_uninstall'] = True
        return checks


def iscc_path(override):
    if override:
        return Path(override).resolve(strict=True)
    command = shutil.which('ISCC')
    if command:
        return Path(command)
    for var in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        base = Path(os.environ.get(var) or '.')
        if var == 'LOCALAPPDATA':
            base = base / 'Programs'
        for name in ('Inno Setup 7', 'Inno Setup 6'):
            command = base / name / 'ISCC.exe'
            if command.is_file():
                return command
    raise ValueError('Install Inno Setup 6.3+ or 7, or specify --iscc')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iscc', help='Path to the Inno Setup compiler')
    parser.add_argument('--google-client', type=Path, help='Publisher desktop OAuth client JSON')
    parser.add_argument('--allow-unconfigured-google', action='store_true')
    parser.add_argument('--ocr-dir', type=Path, help='Prepared Tesseract x64 runtime and tessdata')
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.maxsize <= 2**32:
        parser.error('Build with Windows x64 Python 3.12 or newer')
    os.chdir(HERE)
    from configure_google_login import configure
    from google_login_config import CONFIG_FILE, desktop_client
    if args.google_client:
        configure(args.google_client)
    if CONFIG_FILE.is_file():
        desktop_client(json.loads(CONFIG_FILE.read_text(encoding='utf-8-sig')))
    elif not args.allow_unconfigured_google:
        parser.error('Configure --google-client, or use --allow-unconfigured-google for an offline build')
    iscc = iscc_path(args.iscc)
    runtime = args.ocr_dir or HERE / 'build' / 'ocr'
    if not args.ocr_dir:
        subprocess.run([sys.executable, HERE / 'installer' / 'prepare_ocr.py', runtime], check=True)
    for name in ('tesseract.exe', 'tessdata/eng.traineddata', 'tessdata/kor.traineddata'):
        if not (runtime / name).is_file():
            parser.error(f'Missing OCR runtime file {name}')
    name = 'FileNest-' + VERSION + ('' if CONFIG_FILE.is_file() else '-GoogleSetupPending')
    installer = DIST / (name + '-Setup.exe')
    report = DIST / (name + '-build.json')
    DIST.mkdir(exist_ok=True)
    report.unlink(missing_ok=True)
    installer.unlink(missing_ok=True)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--clean', '--noconfirm',
                    HERE / 'installer' / 'FileNest.spec'], check=True)
    # Tesseract is a separate process. Copy its own DLLs next to its executable
    # after freezing so PyInstaller never injects those libraries into Python.
    from installer.prepare_ocr import copy_runtime
    copy_runtime(runtime.resolve(), DIST / 'FileNest' / '_internal' / 'ocr')
    with tempfile.TemporaryDirectory() as temp:
        smoke(DIST / 'FileNest' / 'FileNest.exe', Path(temp) / 'frozen-report.json', Path(temp) / 'data')
    subprocess.run([iscc, '/DReleaseName=' + name, HERE / 'installer' / 'FileNest.iss'], check=True)
    checks = verify_installer(installer)
    with installer.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    report.write_text(json.dumps({'installer': installer.name, 'sha256': digest,
                                  'google_configured': CONFIG_FILE.is_file(), 'gui_and_offline_checks': checks,
                                  'shortcut_created': True, 'uninstall_verified': True}, indent=2), encoding='utf-8')
    print(installer)


if __name__ == '__main__':
    main()
