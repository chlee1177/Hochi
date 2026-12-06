import csv
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))


@unittest.skipUnless(os.name == 'nt' or os.environ.get('DISPLAY') or sys.platform == 'darwin', 'Tk display required')
class HistoryScreenTests(unittest.TestCase):
    def test_offline_folder_history_and_filtered_export_after_restart(self):
        import tkinter as tk
        from app import App
        from app_storage import AppStorage

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            data = base / 'FileNest'
            offline = base / '외장 드라이브'
            other = base / '문서'
            storage = AppStorage(data)
            storage.add_event('감시 켜기', offline, {})
            storage.add_event('폴더 검사', other, {'files': 10})
            root = tk.Tk()
            root.withdraw()
            app = App(root, data_dir=data)

            def wait():
                deadline = time.monotonic() + 8
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(app.busy)

            try:
                app.refresh_history_folders()
                self.assertIn(str(offline), app.history_filter['values'])
                app.history_scope.set(str(offline))
                app.history()
                wait()
                row, = app.history_table.get_children()
                self.assertIn('감시 켜기', app.history_table.item(row)['values'])
                app.history_scope.set('모든 폴더')
                app.history()
                wait()
                self.assertEqual(len(app.history_table.get_children()), 2)
                app.history_scope.set(str(offline))
                with patch('app.filedialog.askdirectory', return_value=directory):
                    app.export_event_history()
                    wait()
                exported, = base.glob('*.csv')
                with exported.open(encoding='utf-8-sig', newline='') as stream:
                    _, entry = csv.reader(stream)
                self.assertEqual(entry[1:3], ['감시 켜기', str(offline)])
                app.history_scope.set('현재 원본 폴더')
                with patch('app.filedialog.askdirectory') as choose:
                    app.export_event_history()
                    choose.assert_not_called()
            finally:
                app.close()
