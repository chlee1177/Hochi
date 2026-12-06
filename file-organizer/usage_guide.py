"""Short in-app instructions; opening help does not start a task."""
import tkinter as tk
from tkinter import ttk


def show_guide(app):
    existing = getattr(app, 'help_dialog', None)
    if existing and existing.winfo_exists():
        existing.lift()
        return
    if app.root.grab_current():
        return
    dialog = app.help_dialog = tk.Toplevel(app.root)
    dialog.title('FileNest 사용 안내')
    dialog.transient(app.root)
    dialog.resizable(False, False)
    dialog.grab_set()
    frame = ttk.Frame(dialog, padding=22)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='처음이라면 이 순서로', style='Title.TLabel').pack(anchor='w', pady=(0, 14))
    steps = [
        ('1. 저장 위치 설정', '저장·감시 설정에서 원본과 보관 폴더를 고른 뒤 설정 저장을 누르세요. 다시 실행하면 연결된 마지막 원본 폴더를 엽니다.'),
        ('2. AI 연결 확인', '파일 정리 → AI 연결·분석 설정에서 제공자를 고르세요. Codex·Claude는 공식 로그인, Ollama는 연결 확인을 누른 뒤 저장하세요.'),
        ('3. 분석하고 확인한 파일만 이동', 'AI 분석 시작은 제안만 만듭니다. 목록에서 분류를 수정한 뒤 N개 파일 이동을 누르세요.'),
        ('4. 정리 결과를 Drive에 올리기', '저장·감시 설정 → Google Drive에 업로드에서 로그인하고, 미리본 폴더와 파일을 확인해 업로드하세요.'),
        ('5. 폴더별 기록 보관', '작업 기록에서 원본 폴더 범위를 고른 뒤 기록 CSV 내보내기로 저장하세요. DB·로그 폴더 열기를 누르면 앱 데이터 위치가 열립니다.'),
    ]
    for title, copy in steps:
        card = ttk.Frame(frame, style='Card.TFrame', padding=(14, 7))
        card.pack(fill='x', pady=(0, 8))
        ttk.Label(card, text=title, style='Section.TLabel').pack(anchor='w')
        ttk.Label(card, text=copy, style='CardMuted.TLabel', wraplength=480).pack(anchor='w', pady=(4, 0))
    ttk.Label(frame, text='검토 대기 파일은 직접 확인하세요. 건너뛴 파일은 원래 위치에 남습니다.\n'
              '최종본 후보는 추천입니다. 잘못 이동했다면 작업 기록에서 되돌릴 수 있습니다.',
              style='Muted.TLabel', wraplength=510).pack(anchor='w', pady=(6, 12))
    ttk.Button(frame, text='닫기', command=dialog.destroy).pack(anchor='e')
    dialog.bind('<Escape>', lambda _: dialog.destroy())
