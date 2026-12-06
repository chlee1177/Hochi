"""Persist only the review fields needed to resume a pending local plan."""
import hashlib
import json
import uuid
from pathlib import Path


FIELDS = (
    'id', 'relative', 'current_path', 'sha256', 'snapshot', 'new_name', 'updated_at',
    'sensitive', 'review_reasons', 'approved_move', 'file_type', 'analysis_skipped',
    'skip_reason', 'kind', 'visual', 'category', 'folder', 'reason', 'scope',
    'summary', 'tags', 'confidence', 'review_required', 'selected', 'status',
)


def settings_signature(engine, provider, url, model):
    options = [engine.recursive, engine.use_content, engine.sensitive_terms, provider]
    if provider == 'ollama':
        options.extend((url, model))
    return hashlib.sha256(json.dumps(options, ensure_ascii=False).encode()).hexdigest()


def save_review(storage, engine, signature):
    if not engine.plan or not engine.plan['items']:
        storage.delete_draft(engine.root, engine.output)
        return
    rows = []
    for item in engine.plan['items']:
        row = {key: item[key] for key in FIELDS}
        if 'ai_folder' in item:
            row['ai_folder'] = item['ai_folder']
        rows.append(row)
    storage.save_draft(engine.root, engine.output, {
        'version': 1, 'settings': signature, 'items': rows})


def load_review(storage, engine, signature):
    draft = storage.load_draft(engine.root, engine.output)
    if not draft or draft.get('version') != 1 or draft.get('settings') != signature:
        return None
    items = []
    for row in draft.get('items', []):
        if not isinstance(row, dict) or not all(key in row for key in FIELDS):
            raise ValueError('저장된 검토 내용의 형식을 확인할 수 없습니다.')
        relative = Path(row['relative'])
        if relative.anchor or '..' in relative.parts or not relative.parts or row['current_path'] != row['relative']:
            raise ValueError('저장된 검토 내용에 잘못된 원본 경로가 있습니다.')
        item = {key: row[key] for key in FIELDS}
        if 'ai_folder' in row:
            item['ai_folder'] = row['ai_folder']
        # New external analysis always needs fresh consent and fresh file evidence.
        item.update(external_approved=False, archive_members=(), ocr_preview='')
        items.append(item)
    return {'id': uuid.uuid4().hex, 'items': items} if items else None
