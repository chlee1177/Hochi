"""Local-only archive inventory and explicit member selection for FileNest."""
import tkinter as tk
from tkinter import ttk
import unicodedata

from archive_review import MAX_SELECTED, MAX_SELECTED_BYTES


def _visible(name):
    return ''.join(f'\\u{ord(ch):04x}' if unicodedata.category(ch) in ('Cc', 'Cf', 'Cs') else ch
                   for ch in name)


def choose_archive_members(parent, members, archive_name):
    """Modal; return only positively selected member names, or None on close."""
    result = None
    dialog = tk.Toplevel(parent)
    dialog.title('압축 내부 항목 선택')
    dialog.transient(parent)
    dialog.geometry('720x450')
    dialog.minsize(480, 320)
    frame = ttk.Frame(dialog, padding=14)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(2, weight=1)
    ttk.Label(frame, text=_visible(archive_name), wraplength=570).grid(row=0, column=0, sticky='w')
    ttk.Label(frame, text='분석할 파일을 선택하세요. Ctrl 또는 Shift 키로 여러 항목을 선택할 수 있습니다.',
              wraplength=570).grid(row=1, column=0, sticky='w', pady=(3, 8))
    tree = ttk.Treeview(frame, columns=('name', 'size', 'status'), show='headings', selectmode='extended')
    for key, title, width in (('name', '내부 경로', 260), ('size', '크기', 110), ('status', '선택 상태', 145)):
        tree.heading(key, text=title)
        tree.column(key, width=width, stretch=(key == 'name'), anchor='e' if key == 'size' else 'w')
    tree.grid(row=2, column=0, sticky='nsew')
    vbar = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
    vbar.grid(row=2, column=1, sticky='ns')
    hbar = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
    hbar.grid(row=3, column=0, sticky='ew')
    tree.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
    for index, member in enumerate(members):
        tree.insert('', 'end', iid=str(index), values=(_visible(member.name), f'{member.size:,} B',
                                                       member.reason or '선택 가능'))
    footer = ttk.Frame(frame)
    footer.grid(row=4, column=0, sticky='ew', pady=(12, 0))
    status = tk.StringVar(master=dialog)
    ttk.Label(footer, textvariable=status, wraplength=290).pack(side='left', fill='x', expand=True)

    def update(_=None):
        rows = [members[int(index)] for index in tree.selection()]
        reason = next((row.reason for row in rows if row.reason), '')
        if reason:
            msg = '분석할 수 없는 항목 포함 (' + reason + ')'
        elif len(rows) > MAX_SELECTED or sum(row.size for row in rows) > MAX_SELECTED_BYTES:
            msg = f'한 번에 {MAX_SELECTED}개, 합계 24 MiB까지 선택하세요.'
        elif rows:
            msg = f'{len(rows)}개 선택'
        else:
            msg = '선택한 항목 없음' if members else '압축 파일에 항목이 없습니다.'
        status.set(msg)
        enabled = bool(rows and not reason and len(rows) <= MAX_SELECTED
                       and sum(row.size for row in rows) <= MAX_SELECTED_BYTES)
        confirm.state(['!disabled'] if enabled else ['disabled'])
        return enabled

    def submit():
        nonlocal result
        if update():
            result = tuple(members[int(index)].name for index in tree.selection())
            dialog.destroy()

    confirm = ttk.Button(footer, text='선택 항목 분석', command=submit)
    confirm.pack(side='right', padx=(8, 0))
    ttk.Button(footer, text='닫기', command=dialog.destroy).pack(side='right')
    tree.bind('<<TreeviewSelect>>', update)
    dialog.bind('<Escape>', lambda _: dialog.destroy())
    update()
    dialog.wait_visibility()
    dialog.grab_set()
    tree.focus_set()
    parent.wait_window(dialog)
    return result
