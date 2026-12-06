"""Manual, account-bound Drive uploads from the saved FileNest output directory."""
import tkinter as tk
from pathlib import PurePosixPath
from tkinter import messagebox, ttk

from drive_upload import DriveProblem, connect_drive, preview_upload, upload_plan
from google_login_config import GoogleConfigError, load_google_config


def open_drive_dialog(app):
    if app.busy:
        return
    previous = getattr(app, '_drive_dialog', None)
    if previous is not None and previous.winfo_exists():
        previous.lift()
        return
    dialog = app._drive_dialog = tk.Toplevel(app.root)
    dialog.title('정리 결과를 Google Drive에 업로드')
    dialog.transient(app.root)
    dialog.geometry('710x580')
    dialog.minsize(560, 450)
    dialog.grab_set()
    frame = ttk.Frame(dialog, padding=16)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(3, weight=1)
    account = tk.StringVar(dialog)
    hint = tk.StringVar(dialog)
    notice = tk.StringVar(dialog)
    session = getattr(app, '_drive_session', None)
    plan = None
    working = False
    cancellable = False
    try:
        load_google_config()
        config_issue = ''
    except GoogleConfigError as error:
        config_issue = str(error)

    header = ttk.Frame(frame)
    header.grid(row=0, column=0, sticky='ew')
    ttk.Label(header, textvariable=account).pack(side='left')
    login = ttk.Button(header, text='Google로 로그인')
    login.pack(side='right')
    disconnect = ttk.Button(header, text='연결 해제')
    disconnect.pack(side='right', padx=6)
    ttk.Label(frame, textvariable=hint, wraplength=640, style='Muted.TLabel').grid(row=1, column=0, sticky='w', pady=8)
    tools = ttk.Frame(frame)
    tools.grid(row=2, column=0, sticky='ew', pady=(4, 6))
    preview = ttk.Button(tools, text='정리 결과 미리보기')
    preview.pack(side='left')

    listing = ttk.Frame(frame)
    listing.grid(row=3, column=0, sticky='nsew')
    listing.rowconfigure(0, weight=1)
    listing.columnconfigure(0, weight=1)
    tree = ttk.Treeview(listing, columns=('size',), selectmode='none')
    tree.heading('#0', text='내 드라이브에 만들 폴더와 파일')
    tree.heading('size', text='바이트')
    tree.column('size', width=105, stretch=False, anchor='e')
    tree.grid(row=0, column=0, sticky='nsew')
    scroll = ttk.Scrollbar(listing, command=tree.yview)
    scroll.grid(row=0, column=1, sticky='ns')
    tree.configure(yscrollcommand=scroll.set)
    ttk.Label(frame, textvariable=notice, wraplength=640).grid(row=4, column=0, sticky='w', pady=12)
    actions = ttk.Frame(frame)
    actions.grid(row=5, column=0, sticky='ew')
    upload = ttk.Button(actions, text='미리본 구조 업로드', style='Primary.TButton')
    upload.pack(side='right')
    cancel = ttk.Button(actions, text='작업 취소', command=lambda: app.cancel_event.set())
    cancel.pack(side='right', padx=6)
    close = ttk.Button(actions, text='닫기')
    close.pack(side='left')

    def refresh():
        for button, enabled in ((login, not config_issue and not working),
                                (disconnect, session is not None and not working),
                                (preview, not working), (upload, plan is not None and session is not None and not working),
                                (cancel, working and cancellable), (close, not working)):
            button.state(['!disabled'] if enabled else ['disabled'])
        login.configure(text='Google 계정 변경' if session else 'Google로 로그인')
        account.set(session.account if session else 'Google 계정 연결 전')
        hint.set(config_issue or '계정을 연결하고 저장된 정리 결과를 미리보세요. 아래에 표시된 전체 폴더와 파일이 전송됩니다.')

    def run(label, task, success, can_cancel=True):
        nonlocal working, cancellable
        if working or app.busy:
            notice.set('진행 중인 작업이 끝난 뒤 다시 시도하세요.')
            return
        working, cancellable = True, can_cancel
        notice.set(label)
        refresh()

        def task_result():
            try:
                return True, task()
            except (DriveProblem, GoogleConfigError, FileNotFoundError, PermissionError) as error:
                return False, str(error)
            except ImportError:
                return False, 'Google Drive 연결에 필요한 라이브러리가 없습니다. FileNest 설치를 확인하세요.'
            except Exception:
                return False, '작업을 완료하지 못했습니다. 저장 공간, Google 계정 권한과 네트워크를 확인하고 다시 시도하세요.'

        def done(result):
            nonlocal working
            working = False
            ok, value = result
            if ok:
                success(value)
            else:
                notice.set(value)
            refresh()
            app.status.set(notice.get())

        app.run(task_result, done, cancellable=False)

    def logged_in(value):
        nonlocal session
        session = app._drive_session = value
        notice.set('Google Drive 연결 완료')

    def logout():
        nonlocal session
        session = app._drive_session = None
        notice.set('이 앱의 Google 연결을 해제했습니다.')
        refresh()

    def show_plan(value):
        nonlocal plan
        plan = value
        tree.delete(*tree.get_children())
        top = tree.insert('', 'end', text=value.root.name, open=True)
        nodes = {'.': top}
        for directory in value.directories:
            path = PurePosixPath(directory)
            nodes[directory] = tree.insert(nodes[path.parent.as_posix()], 'end', text=path.name, open=True)
        for item in value.files:
            path = PurePosixPath(item.relative)
            tree.insert(nodes[path.parent.as_posix()], 'end', text=path.name, values=(f'{item.size:,}',))
        notice.set(f'{value.root}\n하위 폴더 {len(value.directories):,}개 · 파일 {len(value.files):,}개')

    def start_preview():
        nonlocal plan
        plan = None
        tree.delete(*tree.get_children())
        refresh()
        try:
            engine = app.new_engine()
        except (ValueError, OSError) as error:
            notice.set(str(error))
            return
        run('정리 결과의 폴더 구조와 파일 내용을 로컬에서 확인하고 있습니다.',
            lambda: preview_upload(engine.output, app.cancel_event, exclude=engine.data_root), show_plan)

    def finish(totals):
        notice.set(f"업로드 확인 완료 · 새 파일 {totals['created']}개 · 갱신 {totals['updated']}개 · 동일 {totals['skipped']}개")

    def start_upload():
        approved, target = plan, session
        if approved is None or target is None:
            return
        size = sum(f.size for f in approved.files)
        if messagebox.askyesno('Drive 업로드 확인',
                               f'Google 계정  {target.account}\n로컬 폴더  {approved.root}\n'
                               f'업로드 위치  내 드라이브 / {approved.root.name}\n\n'
                               f'미리본 하위 폴더 {len(approved.directories):,}개와 파일 {len(approved.files):,}개 '
                               f'({size:,}바이트)를 전송합니다. 기존에 업로드한 같은 경로의 파일은 갱신합니다.\n계속할까요?',
                               parent=dialog):
            run('Drive에 폴더와 파일을 저장하고 내용을 확인하고 있습니다. 취소하면 완료된 항목은 남습니다.',
                lambda: upload_plan(target, approved, app.cancel_event), finish)

    def dismiss():
        if not working:
            dialog.destroy()

    login.configure(command=lambda: run('기본 브라우저에서 Google 로그인을 완료하세요. 최대 3분 기다립니다.',
                                        connect_drive, logged_in, can_cancel=False))
    disconnect.configure(command=logout)
    preview.configure(command=start_preview)
    upload.configure(command=start_upload)
    close.configure(command=dismiss)
    dialog.protocol('WM_DELETE_WINDOW', dismiss)
    notice.set('저장·감시 설정에서 지정한 정리 결과 폴더를 사용합니다.')
    refresh()
