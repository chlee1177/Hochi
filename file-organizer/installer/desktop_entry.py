"""Windows GUI entry point and offline installed-bundle smoke check."""
import json
from pathlib import Path
import sys
import tempfile
import traceback


def check_bundle():
    import ctypes
    import hashlib
    import tkinter as tk
    from tkinter import ttk
    from PIL import Image, ImageDraw, ImageFont
    from app import App, PROVIDERS
    from cloud_ui import open_drive_dialog
    from review_actions import recycle
    import send2trash.win.modern
    from drive_upload import preview_upload
    from googleapiclient.discovery_cache import get_static_doc
    from document_extract import extract_document
    from local_ocr import extract_visual
    from zipfile import ZipFile
    import pypdfium2
    import olefile
    import xlrd
    from defusedxml import ElementTree

    checks = {}
    if not getattr(sys, 'frozen', False) or sys.platform != 'win32':
        raise RuntimeError('Run the packaged Windows executable')
    bundle = Path(sys._MEIPASS)
    notices = bundle / 'ocr' / 'doc' / 'third-party'
    sums = (notices / 'SHA256SUMS').read_text(encoding='utf-8').splitlines()
    for line in sums:
        expected, name = line.split('  ', 1)
        with (notices / name).open('rb') as source:
            assert hashlib.file_digest(source, 'sha256').hexdigest() == expected, 'OCR notices'
    checks['verified_ocr_notice_files'] = len(sums)
    pdf_licenses = list(bundle.glob('pypdfium2-*.dist-info/licenses/**/*'))
    assert any(p.name == 'LICENSES' for p in pdf_licenses), 'PDFium notices'
    checks['pdfium_license_files'] = sum(p.is_file() for p in pdf_licenses)
    checks['drive_sdk'] = json.loads(get_static_doc('drive', 'v3'))['name']
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / '정리 결과'
        folder.mkdir()
        (folder / '빈 폴더').mkdir()
        example = folder / '검토.docx'
        with ZipFile(example, 'w') as package:
            package.writestr('word/document.xml',
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>FileNest smoke</w:t></w:r></w:p></w:body></w:document>')
        assert 'FileNest smoke' in extract_document(example), 'DOCX'
        checks['docx'] = True
        plan = preview_upload(folder)
        assert len(plan.files) == 1 and len(plan.directories) == 1, 'Drive tree'
        checks['drive_preview'] = True
        image = Image.new('RGB', (760, 135), 'white')
        ImageDraw.Draw(image).text((25, 20), 'FILENEST REPORT', fill='black', font=ImageFont.load_default(size=76))
        example = folder / '스캔.png'
        image.save(example)
        visual = extract_visual(example)
        assert 'REPORT' in visual.text.upper() and not visual.images, f'Bundled OCR: {visual.error}'
        checks['image_ocr'] = True
        example = folder / 'scanned.pdf'
        image.save(example, 'PDF', resolution=180)
        visual = extract_visual(example)
        assert 'REPORT' in visual.text.upper() and not visual.images, f'Scanned PDF: {visual.error}'
        checks['pdf_ocr'] = True
        kr_font = Path(sys._MEIPASS) / 'assets' / 'fonts' / 'NotoSansKR.ttf'
        font = ImageFont.truetype(str(kr_font), 65)
        font.set_variation_by_axes([650])
        image = Image.new('RGB', (580, 130), 'white')
        ImageDraw.Draw(image).text((15, 9), '파일 정리 보고서', font=font, fill='black')
        example = folder / '한글.png'
        image.save(example)
        result = extract_visual(example)
        assert '보고서' in result.text.replace(' ', ''), 'Korean OCR'
        checks['korean_ocr'] = True
        if hasattr(ctypes.windll.ntdll, 'wine_get_version'):
            checks['runtime'] = 'Wine'
            checks['native_windows_recycle_test'] = 'unavailable on Wine'
        else:
            victim = folder / 'FileNest temporary recycle test.txt'
            victim.write_text('FileNest recycle integration test', encoding='ascii')
            recycle(victim)
            assert not victim.exists(), 'Native Windows recycle operation'
            checks['runtime'] = 'Windows'
            checks['native_windows_recycle_test'] = 'passed'
    root = tk.Tk()
    application = App(root)
    root.update()
    assert 'FileNest' in root.title()
    checks['font_family'] = application.family
    open_drive_dialog(application)
    root.update()
    def labels(parent):
        for child in parent.winfo_children():
            if isinstance(child, ttk.Button):
                yield child.cget('text')
            yield from labels(child)
    assert 'Google로 로그인' in labels(application._drive_dialog)
    application._drive_dialog.destroy()
    checks['drive_login_ui'] = True
    application.open_settings()
    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from widgets(child)
    selector = next(w for w in widgets(application.settings_dialog)
                    if isinstance(w, ttk.Combobox) and PROVIDERS['codex'] in w.cget('values'))
    for provider in ('codex', 'claude'):
        selector.set(PROVIDERS[provider])
        selector.event_generate('<<ComboboxSelected>>')
        root.update()
        title = PROVIDERS[provider].split(' · ')[0] + ' 공식 로그인'
        assert any(isinstance(w, ttk.Button) and w.cget('text') == title and w.winfo_viewable()
                   for w in widgets(application.settings_dialog)), title
    application.settings_dialog.destroy()
    checks['official_cli_login_buttons'] = True
    application.close()
    checks['desktop_start'] = True
    return checks


def check_session(operation, directory):
    """Use the GUI's normal lifecycle in separate processes, with an offline fixture."""
    import time
    import tkinter as tk
    from tkinter import messagebox
    from unittest.mock import patch
    from app import App

    work = Path(directory)
    source = work / '재실행 작업 폴더'
    root = tk.Tk()
    app = App(root)
    def wait_for_operation():
        until = time.monotonic() + 15
        while app.busy and time.monotonic() < until:
            root.update()
            time.sleep(.03)
        assert not app.busy, 'The offline check took too long'

    try:
        if operation == 'save':
            source.mkdir()
            (source / '검증 녹음.mp3').write_bytes(b'FileNest filename-only fixture')
            app.folder.set(str(source))
            app.recursive.set(False)
            app.ollama_model.set('filenest-restart-test')
            app.provider.set('ollama')
            # A media file goes straight to review without model or account access.
            with patch.object(messagebox, 'askyesno', return_value=True):
                app.start(False)
            wait_for_operation()
            assert '검증 녹음.mp3' in app.view_items, 'Analysis did not finish'
            app.engine.edit_item('검증 녹음.mp3', '보관/음성', '편집한 제안.mp3', False)
            app.monitor_enabled.set(True)
            app.toggle_monitor()
            wait_for_operation()
        elif operation == 'reopen':
            root.update()
            assert Path(app.folder.get()) == source, 'Source folder not restored'
            assert not app.recursive.get(), 'Recursion option not restored'
            assert app.ollama_model.get() == 'filenest-restart-test', 'Model not restored'
            item = app.view_items['검증 녹음.mp3']
            assert item['new_name'] == '편집한 제안.mp3' and item['folder'] == '보관/음성', 'Review edits not restored'
            assert not item['selected'] and app.monitor_enabled.get(), 'Selection or monitor setting not restored'
            assert app.new_engine().history(), 'No history for restored project'
            assert app.storage.recent_events(source=str(source)), 'Central event history missing'
        else:
            raise ValueError('Unknown check')
    finally:
        # A restored monitor schedules an immediate scan. Match a normal close
        # after the startup work finishes, including when a slow host starts it
        # during the read-back checks above.
        wait_for_operation()
        app.close()
    return {operation: True}


def initialize_data(directory):
    import sqlite3
    from app_storage import AppStorage
    root = Path(directory)
    if not root.is_absolute():
        return 2
    try:
        AppStorage(root)
    except (OSError, ValueError, sqlite3.Error):
        return 1
    return 0


def setup_cli(provider, report):
    """Installer-only command with a private, single-use outcome file."""
    if provider not in ('codex', 'claude'):
        return 2
    try:
        with Path(report).open('xb') as result:
            try:
                from cli_install import install_or_check
                code, message = install_or_check(provider)
            except Exception:
                code, message = 1, 'CLI 설치를 완료하지 못했습니다. FileNest 설정에서 다시 시도하세요.'
            # Inno displays these helper-authored messages, never installer output.
            result.write(message[:1000].encode('utf-8'))
            return code
    except OSError:
        return 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--init-data-dir']:
        sys.exit(initialize_data(sys.argv[2]) if len(sys.argv) == 3 else 2)
    if sys.argv[1:2] == ['--install-cli']:
        if len(sys.argv) != 4:
            sys.exit(2)
        sys.exit(setup_cli(sys.argv[2], sys.argv[3]))
    bundle_test = len(sys.argv) == 3 and sys.argv[1] == '--check-bundle'
    session_test = len(sys.argv) == 5 and sys.argv[1] == '--check-session'
    if bundle_test or session_test:
        report = Path(sys.argv[-1])
        try:
            checks = check_bundle() if bundle_test else check_session(sys.argv[2], sys.argv[3])
        except Exception:
            report.write_text(traceback.format_exc(), encoding='utf-8')
            sys.exit(1)
        report.write_text(json.dumps(checks, indent=2), encoding='utf-8')
    else:
        from app import run_desktop
        sys.exit(run_desktop())
