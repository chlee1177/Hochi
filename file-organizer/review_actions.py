"""Recycle explicitly selected, still-pending originals through the OS."""
from datetime import datetime, timezone
import os
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import uuid


def recycle(path):
    try:
        if sys.platform == 'win32':
            if sys.getwindowsversion().major < 10:
                raise ValueError('휴지통 이동에는 Windows 10 이상이 필요합니다.')
            # Select IFileOperation explicitly. A missing pywin32 installation
            # must not switch the operation to the legacy delete API.
            from send2trash.win.modern import send2trash
        else:
            from send2trash import send2trash
    except ImportError:
        raise ValueError('운영체제 휴지통 구성 요소가 필요합니다. FileNest 설치를 확인하세요.') from None
    send2trash(str(path))


def trash_items(engine, relatives):
    from folder_organizer import digest, snapshot

    def verified_source(item):
        source = engine._safe(engine.root / item['relative'], engine.root)
        if source.is_relative_to(engine.output) or item['current_path'] != item['relative']:
            raise ValueError('원본 폴더에 남아 있는 파일만 선택할 수 있습니다.')
        if snapshot(source) != item['snapshot'] or digest(source) != item['sha256'] or snapshot(source) != item['snapshot']:
            raise ValueError(f"분석 후 파일이 바뀌었습니다. 다시 분석하세요. {item['relative']}")
        return source

    selected = set(relatives)
    removed, records, warnings = [], [], []
    with engine._locked():
        pending = engine.plan['items'] if engine.plan else []
        items = [item for item in pending if item['relative'] in selected]
        if not items or len(items) != len(selected):
            raise ValueError('현재 계획에서 휴지통으로 보낼 원본 파일을 선택하세요.')
        for item in items:
            verified_source(item)
        for item in items:
            try:
                path = verified_source(item)
            except (ValueError, OSError) as error:
                warnings.append(str(error))
                break
            try:
                recycle(path)
                if os.path.lexists(path):
                    raise OSError('원본 파일이 그대로 남아 있습니다.')
            except Exception as error:
                if os.path.lexists(path):
                    warnings.append(f"{item['relative']} 휴지통 이동 실패 · {error}")
                    break
                # A late shell error can occur after moving the source. Remove
                # its stale pending row but leave the uncertain outcome visible.
                warnings.append(f"{item['relative']} 원래 위치에서 찾을 수 없습니다. 운영체제 휴지통을 확인하세요.")
            removed.append(item['relative'])
            record = engine._record(item)
            record.update(status='trashed', updated_at=datetime.now(timezone.utc).isoformat())
            records.append(record)
            if warnings:
                break
        if removed:
            removed_paths = set(removed)
            remaining = [item for item in pending if item['relative'] not in removed_paths]
            engine.plan = {'id': uuid.uuid4().hex, 'items': remaining} if remaining else None
            try:
                engine._catalog().upsert(records, event={'kind': '휴지통 이동', 'detail': {'files': len(removed)}})
            except Exception as error:
                warnings.append(f'로컬 색인 갱신 실패 · {error}')
    return {'removed': removed, 'warning': '\n'.join(warnings)}


def confirm_trash(app):
    if app.busy:
        return
    paths = app.selected_paths()
    if not paths:
        return
    try:
        items = [app.plan_item(path) for path in paths]
    except ValueError as error:
        messagebox.showinfo('휴지통 이동', str(error), parent=app.root)
        return
    engine = app.engine
    plan_id = engine.plan['id']
    dialog = tk.Toplevel(app.root)
    dialog.title('선택한 원본을 휴지통으로 이동')
    dialog.transient(app.root)
    dialog.grab_set()
    frame = ttk.Frame(dialog, padding=16)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text=f'선택한 원본 {len(items)}개를 운영체제 휴지통으로 보낼까요?').pack(anchor='w')
    list_frame = ttk.Frame(frame)
    list_frame.pack(fill='both', expand=True, pady=10)
    listing = tk.Text(list_frame, width=66, height=min(12, max(3, 3 * len(items))), wrap='word')
    scroll = ttk.Scrollbar(list_frame, command=listing.yview)
    listing.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    listing.pack(side='left', fill='both', expand=True)
    for item in items:
        listing.insert('end', f"{engine.root / item['relative']}\n{item['snapshot'][0]:,}바이트 · {item['reason']}\n\n")
    listing.configure(state='disabled')
    ttk.Label(frame, text='0바이트는 실제 빈 파일입니다. 요약이 비어 있어도 원본에 내용이 있을 수 있습니다.\n복원은 운영체제 휴지통에서 할 수 있습니다. 이미 업로드한 Drive 사본은 유지됩니다.',
              wraplength=500).pack(anchor='w')
    actions = ttk.Frame(frame)
    actions.pack(fill='x', pady=(12, 0))

    def approved():
        dialog.destroy()
        if app.engine is not engine or not engine.plan or engine.plan['id'] != plan_id:
            app.status.set('계획이 변경되었습니다. 보낼 파일을 다시 선택하세요.')
            return

        def done(result):
            for relative in result['removed']:
                app.view_items.pop(relative, None)
            app.clear_library()
            app.status.set(f"원본 {len(result['removed'])}개가 원래 위치에서 제거되었습니다.")
            if result['warning']:
                app.status.set(result['warning'])
                messagebox.showwarning('휴지통 이동 확인', result['warning'], parent=app.root)

        app.run(lambda: engine.trash_items(paths), done, cancellable=False)

    ttk.Button(actions, text='휴지통으로 이동', command=approved).pack(side='right')
    cancel = ttk.Button(actions, text='취소', command=dialog.destroy)
    cancel.pack(side='right', padx=8)
    cancel.focus_set()
    dialog.bind('<Escape>', lambda _: dialog.destroy())
