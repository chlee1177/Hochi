import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'file-organizer'))
from app_storage import AppStorage
from folder_organizer import FolderOrganizer
from review_drafts import load_review, save_review, settings_signature


class ReviewDraftTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.source = base / '원본'
        self.source.mkdir()
        self.audio = self.source / '녹음.mp3'
        self.audio.write_bytes(b'audio')
        self.data = base / 'FileNest'
        self.storage = AppStorage(self.data)
        self.engine = self.open_engine()
        self.engine.analyze()

    def open_engine(self):
        engine = FolderOrganizer(self.source, storage=self.storage)
        self.signature = settings_signature(engine, 'ollama', 'http://localhost:11434', 'local')
        engine.on_plan_changed = lambda e: save_review(self.storage, e, self.signature)
        return engine

    def test_edited_filename_survives_restart_and_completed_move_clears_draft(self):
        self.engine.edit_item(self.audio.name, '회의/주간', '수정한 녹음.mp3', True, approve_review=True)
        self.storage = AppStorage(self.data)
        engine = self.open_engine()
        engine.plan = load_review(self.storage, engine, self.signature)
        item, = engine.plan['items']
        self.assertEqual((item['new_name'], item['folder']), ('수정한 녹음.mp3', '회의/주간'))
        self.assertTrue(item['selected'])
        self.assertTrue(self.audio.exists())
        engine.apply(engine.plan['id'])
        self.assertTrue((engine.output / '회의/주간/수정한 녹음.mp3').exists())
        self.assertIsNone(load_review(self.storage, engine, self.signature))

    def test_changed_file_after_restart_cannot_move(self):
        self.engine.edit_item(self.audio.name, '녹음', self.audio.name, True, approve_review=True)
        self.audio.write_bytes(b'recorded again')
        engine = self.open_engine()
        engine.plan = load_review(self.storage, engine, self.signature)
        with self.assertRaises(ValueError):
            engine.apply(engine.plan['id'])
        self.assertEqual(self.audio.read_bytes(), b'recorded again')

    def test_context_and_external_evidence_are_excluded(self):
        item, = self.engine.plan['items']
        item.update(ocr_preview='PRIVATE OCR', archive_members=('PRIVATE NAME',), external_approved=True)
        save_review(self.storage, self.engine, self.signature)
        self.assertIsNone(load_review(self.storage, self.engine, 'other-provider'))
        self.assertIsNone(self.storage.load_draft(self.source, self.source / 'other-output'))
        draft = self.storage.load_draft(self.source, self.engine.output)
        self.assertNotIn('PRIVATE', json.dumps(draft))
        restored, = load_review(self.storage, self.engine, self.signature)['items']
        self.assertFalse(restored['external_approved'])
        self.assertFalse(restored['archive_members'])

    def test_failed_analysis_preserves_previous_edits(self):
        self.engine.edit_item(self.audio.name, '보관', '내가 정한 이름.mp3', False)
        (self.source / '파일.txt').write_text('sample')
        def fail(*args):
            raise ValueError('offline')
        self.engine.ai = fail
        with self.assertRaises(ValueError):
            self.engine.analyze()
        restored, = load_review(self.storage, self.engine, self.signature)['items']
        self.assertEqual(restored['new_name'], '내가 정한 이름.mp3')
