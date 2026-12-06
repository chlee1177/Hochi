import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / 'file-organizer'
sys.path.insert(0, str(APP))
from folder_organizer import FolderOrganizer
from review_actions import trash_items

ANSWER = json.dumps({'folder':['문서'], 'summary':'보고서', 'reason':'수업', 'tags':[], 'confidence':0.94})


class RecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.engine = FolderOrganizer(self.root, ai=lambda *_: ANSWER)
        for name in ('a.txt', 'b.bin', 'c.txt'):
            (self.root / name).write_bytes(b'notes' if name != 'b.bin' else b'')
        self.engine.analyze()

    def test_empty_and_normal_multi_selection_updates_plan_and_catalog(self):
        plan = self.engine.plan['id']
        with patch('review_actions.recycle', side_effect=lambda path: path.rename(self.root / ('.hochi-' + path.name))):
            result = trash_items(self.engine, ['b.bin', 'a.txt'])
        self.assertEqual(result, {'removed': ['a.txt','b.bin'], 'warning':''})
        self.assertNotEqual(self.engine.plan['id'], plan)
        self.assertEqual([x['relative'] for x in self.engine.plan['items']], ['c.txt'])
        self.assertEqual(self.engine.history()[0]['kind'], '휴지통 이동')
        catalog = self.engine._catalog().records()
        self.assertEqual({r['relative'] for r in catalog if r['status'] == 'trashed'}, {'a.txt', 'b.bin'})
        self.assertEqual(len(self.engine.apply(self.engine.plan['id'])['moves']), 1)

    def test_whole_batch_preflight_before_os_calls(self):
        with patch('review_actions.recycle') as recycle:
            for chosen in ([], ['missing'], ['a.txt', '../outside.txt']):
                with self.assertRaises(ValueError):
                    trash_items(self.engine, chosen)
            (self.root / 'c.txt').write_bytes(b'new content')
            with self.assertRaises(ValueError):
                trash_items(self.engine, ['a.txt','c.txt'])
            recycle.assert_not_called()

    def test_partial_failures_leave_retryable_files(self):
        def simulated(path):
            if path.name == 'b.bin':
                raise OSError('unavailable')
            path.rename(self.root / ('.hochi-' + path.name))
        with patch('review_actions.recycle', side_effect=simulated):
            result = trash_items(self.engine, ['a.txt','b.bin','c.txt'])
        self.assertEqual(result['removed'], ['a.txt'])
        self.assertIn('b.bin', result['warning'])
        self.assertTrue((self.root / 'b.bin').exists() and (self.root / 'c.txt').exists())

    def test_late_failure_and_catalog_error_cannot_leave_actionable_stale_row(self):
        def simulated(path):
            path.rename(self.root / '.hochi-moved')
            raise OSError('late')
        with patch('review_actions.recycle', side_effect=simulated), patch.object(self.engine, '_catalog', side_effect=OSError('busy')):
            result = trash_items(self.engine, ['a.txt','b.bin'])
        self.assertIn('확인', result['warning'])
        self.assertIn('색인', result['warning'])
        self.assertEqual(result['removed'], ['a.txt'])
        self.assertFalse(any(i['relative']=='a.txt' for i in self.engine.plan['items']))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'XDG trash integration')
    def test_real_os_trash_in_disposable_directory(self):
        # Send2Trash uses the home device to decide whether XDG_DATA_HOME or
        # the device's shared trash is used. Keep fixtures off shared trash.
        home_device = Path.home().stat().st_dev
        base = next((p for p in (Path(tempfile.gettempdir()), Path.cwd())
                     if p.stat().st_dev == home_device and os.access(p, os.W_OK)), None)
        if base is None:
            self.skipTest('disposable trash on the home volume is unavailable')
        with tempfile.TemporaryDirectory(dir=base) as data:
            path = Path(data) / 'sample.txt'
            path.write_bytes(b'notes')
            env = {**os.environ, 'XDG_DATA_HOME': data, 'PYTHONPATH':str(APP)}
            run = subprocess.run([sys.executable,'-c',
                'from review_actions import recycle;from pathlib import Path;import sys;recycle(Path(sys.argv[1]))',
                str(path)], capture_output=True, env=env)
            self.assertEqual(run.returncode, 0, run.stderr.decode(errors='replace'))
            self.assertFalse(path.exists())
            self.assertEqual((Path(data)/'Trash'/'files'/path.name).read_bytes(), b'notes')
            self.assertTrue((Path(data)/'Trash'/'info'/'sample.txt.trashinfo').exists())
