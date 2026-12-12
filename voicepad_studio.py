"""Standalone file workspace, including keyboard-accessible timeline edits."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from codex_dictation_settings import (
    LANGUAGE_UI_LABELS,
    language_label,
    normalize_language_value,
)
from voicepad_captions import (
    Cancelled,
    Cue,
    export,
    parse_time,
    read_project,
    split,
    timestamp,
    transcribe,
    validate,
)

INK = "#142e3f"
MUTED = "#506575"
GREEN = "#006d5c"
PAPER = "#f3f6f7"
FAMILY = "맑은 고딕" if os.name == "nt" else "Noto Sans CJK KR"
FONT = (FAMILY, -15)
HEAVY = (FAMILY, -15, "bold")
CLOCK = ("Consolas" if os.name == "nt" else "DejaVu Sans Mono", -14)


def theme(root):
    root.configure(background=PAPER)
    root.option_add("*Font", FONT)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".", background=PAPER, foreground=INK, font=FONT, bordercolor="#cbd6dc"
    )
    style.configure(
        "TButton",
        font=HEAVY,
        padding=(11, 7),
        background="white",
        relief="flat",
        width=0,
    )
    style.map(
        "TButton",
        background=[("active", "#e3eeee")],
        foreground=[("disabled", "#70818b")],
    )
    style.configure(
        "Go.TButton",
        background=GREEN,
        foreground="white",
        bordercolor=GREEN,
        lightcolor=GREEN,
        darkcolor=GREEN,
    )
    style.map(
        "Go.TButton",
        background=[("disabled", "#557b75"), ("active", "#005044")],
        foreground=[("disabled", "white")],
    )
    style.configure(
        "Treeview", rowheight=42, fieldbackground="white", background="white"
    )
    style.configure(
        "Treeview.Heading", font=HEAVY, background="#eff4f6", padding=(5, 7)
    )
    style.map(
        "Treeview",
        background=[("selected", "#d5f3ea")],
        foreground=[("selected", "#005346")],
    )
    style.configure("TEntry", padding=6)
    style.configure("TCombobox", padding=5, arrowsize=16)
    style.configure(
        "Horizontal.TProgressbar", background=GREEN, troughcolor="#dde5e9", thickness=4
    )


class Studio:
    def __init__(self, root, model="small", language="auto", *, force_offline=False):
        self.root = root
        root.title("Voicepad   /   파일 전사와 자막")
        root.geometry(
            f"{min(1080, root.winfo_screenwidth() - 32)}x{min(780, root.winfo_screenheight() - 66)}"
        )
        root.minsize(800, 620)
        theme(root)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        self.cues = ()
        self.undo_stack = []
        self.saved = ()
        self.source = self.project = None
        self.current = None
        self.busy = False
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.status = tk.StringVar(
            value="오디오나 영상을 선택하세요. 처음 전사할 때 모델을 한 번 내려받습니다."
        )
        self.file_label = tk.StringVar(value="새 자막 프로젝트")
        self.counter = tk.StringVar(value="0개 구간")
        self.model = tk.StringVar(value=model)
        self.language = tk.StringVar(value=language_label(language))
        self.offline = tk.BooleanVar(value=force_offline)
        self.begin = tk.StringVar()
        self.end = tk.StringVar()
        self.progress = tk.DoubleVar()
        self.controls = []
        self.edit_controls = []

        bar = tk.Frame(root, bg=INK, padx=24, pady=14)
        bar.grid(row=0, column=0, sticky="ew")
        tk.Label(
            bar, text="Voicepad", font=(FAMILY, -24, "bold"), bg=INK, fg="white"
        ).pack(side="left")
        tk.Label(bar, text="  /   파일 전사와 자막", bg=INK, fg="#b2dedb").pack(
            side="left"
        )
        self._button(bar, "프로젝트 열기", self.open_project).pack(side="right")
        self._button(bar, "녹음 · 영상 선택", self.choose, primary=True).pack(
            side="right", padx=10
        )
        source = ttk.Frame(root)
        source.grid(row=1, column=0, sticky="ew", padx=24, pady=(16, 12))
        source.columnconfigure(1, weight=1)
        ttk.Label(source, text="모델", foreground=MUTED).grid(
            row=0, column=0, padx=(0, 8)
        )
        selector = ttk.Combobox(
            source,
            textvariable=self.model,
            values=("tiny", "base", "small", "medium", "large-v3-turbo"),
            width=12,
        )
        selector.grid(row=0, column=1, sticky="ew")
        self.controls.append(selector)
        self._button(source, "폴더", self.choose_model).grid(
            row=0, column=2, padx=(4, 15)
        )
        langs = ttk.Combobox(
            source,
            state="readonly",
            textvariable=self.language,
            values=list(LANGUAGE_UI_LABELS.values()),
            width=7,
        )
        langs.grid(row=0, column=3)
        self.langs = langs
        toggle = ttk.Checkbutton(source, text="오프라인", variable=self.offline)
        toggle.grid(row=0, column=4, padx=12)
        if force_offline:
            toggle.state(["disabled"])
        else:
            self.controls.append(toggle)
        self.run = self._button(source, "전사 시작", self.start, primary=True)
        self.run.grid(row=0, column=5)
        self.cancel = ttk.Button(source, text="취소", command=self.request_stop)
        self.cancel.grid(row=0, column=6, padx=(5, 0))

        note = ttk.Frame(root)
        note.grid(row=2, column=0, sticky="ew", padx=24)
        note.columnconfigure(0, weight=1)
        ttk.Label(note, textvariable=self.status, foreground=MUTED, width=1).grid(
            row=0, column=0, sticky="ew", pady=(0, 8)
        )
        ttk.Progressbar(note, variable=self.progress).grid(
            row=1, column=0, columnspan=2, sticky="ew"
        )
        ttk.Label(
            note, textvariable=self.file_label, font=(FAMILY, -18, "bold"), width=1
        ).grid(row=2, column=0, sticky="ew", pady=(16, 8))
        ttk.Label(note, textvariable=self.counter, foreground=GREEN, font=HEAVY).grid(
            row=2, column=1, sticky="e", pady=(16, 8)
        )
        area = ttk.Frame(root)
        area.grid(row=3, column=0, sticky="nsew", padx=24)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            area,
            columns=("n", "begin", "end", "text"),
            show="headings",
            selectmode="browse",
            height=3,
        )
        for key, name, w in (
            ("n", "번호", 65),
            ("begin", "시작", 135),
            ("end", "끝", 135),
            ("text", "  자막 내용", 320),
        ):
            align = "w" if key == "text" else "center"
            self.tree.column(key, width=w, anchor=align, stretch=key == "text")
            self.tree.heading(key, text=name, anchor=align)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self.select)
        scroll = ttk.Scrollbar(area, command=self.tree.yview, orient="vertical")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.blank = tk.Label(
            area,
            bg="white",
            fg=MUTED,
            justify="center",
            text="녹음 파일을 열고 전사를 시작하세요.\nWAV · MP3 · M4A · FLAC · MP4\n\n음성과 자막은 이 컴퓨터에서만 처리합니다.",
            font=FONT,
        )
        self.blank.place(relx=0.5, rely=0.57, anchor="center")

        edit = ttk.Frame(root)
        edit.grid(row=4, column=0, sticky="ew", padx=24, pady=(14, 12))
        for text, var in (("시작", self.begin), ("끝", self.end)):
            ttk.Label(edit, text=text, foreground=MUTED).pack(side="left", padx=(0, 6))
            entry = ttk.Entry(edit, textvariable=var, font=CLOCK, width=13)
            entry.pack(side="left", padx=(0, 14))
            self.edit_controls.append(entry)
        for label, action in (
            ("되돌리기", self.undo),
            ("삭제", self.remove),
            ("다음과 합치기", self.merge),
            ("나누기", self.divide),
        ):
            self._button(edit, label, action, edit=True).pack(side="right", padx=(5, 0))
        self.editor = tk.Text(
            root,
            wrap="word",
            height=3,
            font=(FAMILY, -16),
            relief="flat",
            padx=12,
            pady=8,
            bg="white",
            fg=INK,
            highlightcolor=GREEN,
            highlightthickness=1,
            highlightbackground="#cbd6dc",
            undo=True,
        )
        self.editor.grid(row=5, column=0, sticky="ew", padx=24)
        self.edit_controls.append(self.editor)
        footer = ttk.Frame(root)
        footer.grid(row=6, column=0, sticky="ew", padx=24, pady=(12, 18))
        self._button(footer, "수정 적용", self.apply, edit=True).pack(side="left")
        for kind, title in (
            ("json", "프로젝트 저장"),
            ("vtt", "WebVTT"),
            ("srt", "SRT"),
            ("txt", "TXT"),
        ):
            self._button(
                footer,
                title,
                lambda fmt=kind: self.save(fmt),
                edit=True,
                primary=kind == "json",
            ).pack(side="right", padx=(5, 0))
        ttk.Label(footer, text="내보내기", foreground=MUTED).pack(side="right", padx=7)
        root.bind("<Control-s>", lambda _: self.save("json"))
        root.bind("<Control-Return>", lambda _: self.apply())
        root.bind("<Control-o>", lambda _: self.choose())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.state()

    def _button(self, parent, title, callback, *, primary=False, edit=False):
        button = ttk.Button(
            parent,
            text=title,
            command=callback,
            style="Go.TButton" if primary else "TButton",
        )
        (self.edit_controls if edit else self.controls).append(button)
        return button

    def state(self):
        for w in self.controls:
            w.configure(state="disabled" if self.busy else "normal")
        self.langs.configure(state="disabled" if self.busy else "readonly")
        for w in self.edit_controls:
            w.configure(state="disabled" if self.busy or not self.cues else "normal")
        self.cancel.configure(state="normal" if self.busy else "disabled")
        self.run.configure(
            state="disabled" if self.busy or not self.source else "normal"
        )
        self.tree.configure(selectmode="none" if self.busy else "browse")

    def warn(self, message):
        messagebox.showerror("Voicepad", str(message), parent=self.root)
        return False

    def confirm_discard(self):
        if self.current is None:
            return True
        try:
            changed = self.cues != self.saved or self.draft() != self.cues[self.current]
        except ValueError:
            changed = True
        return not changed or messagebox.askyesno(
            "저장하지 않은 변경",
            "현재 프로젝트의 저장하지 않은 변경을 버릴까요?",
            parent=self.root,
            default="no",
        )

    def choose_model(self):
        folder = filedialog.askdirectory(
            parent=self.root, title="Whisper 모델 폴더", mustexist=True
        )
        if folder:
            self.model.set(folder)
            self.offline.set(True)

    def choose(self):
        if self.busy:
            return
        media = filedialog.askopenfilename(
            parent=self.root,
            title="녹음 또는 영상 선택",
            filetypes=[
                (
                    "음성 및 영상",
                    "*.wav *.mp3 *.m4a *.opus *.ogg *.aac *.flac *.mp4 *.webm *.mkv *.mov",
                ),
                ("모든 파일", "*"),
            ],
        )
        if media:
            self.source = Path(media)
            self.status.set(f"전사할 파일  ·  {self.source.name}")
            self.progress.set(0)
            self.state()

    def open_project(self):
        if self.busy:
            return
        name = filedialog.askopenfilename(
            parent=self.root,
            title="자막 프로젝트 열기",
            filetypes=[("Voicepad", "*.json")],
        )
        if not name:
            return
        try:
            data = read_project(Path(name))
        except (ValueError, OSError) as e:
            return self.warn(e)
        if self.confirm_discard():
            self.source = None
            self.load(data, Path(name))

    def start(self):
        if self.busy or not self.source or not self.confirm_discard():
            return
        model = self.model.get().strip()
        if not model:
            return self.warn("모델을 선택하세요.")
        self.busy = True
        self.stop.clear()
        self.state()
        self.status.set("파일 확인 중")
        self.progress.set(0)
        args = (
            self.source,
            model,
            normalize_language_value(self.language.get()),
            self.offline.get(),
        )
        threading.Thread(target=self.worker, args=args, daemon=True).start()
        self.root.after(75, self.poll)

    def worker(self, path, model, language, offline):
        try:
            data = transcribe(
                path,
                model=model,
                language=language,
                offline=offline,
                stop=self.stop,
                progress=lambda status, value: self.events.put(
                    ("progress", (status, value))
                ),
            )
            self.events.put(("done", data))
        except Cancelled:
            self.events.put(("cancelled", None))
        except Exception as e:  # noqa: BLE001 - surface decoder errors on the UI thread
            self.events.put(("error", f"{type(e).__name__}\n{str(e)[:350]}"))

    def request_stop(self):
        self.stop.set()
        self.status.set(
            "취소 요청됨 · 모델 로드 또는 현재 구간 처리가 끝나면 멈춥니다."
        )
        self.cancel.configure(state="disabled")

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                self.root.after(75, self.poll)
                return
            if kind == "progress":
                if not self.stop.is_set():
                    self.status.set(value[0])
                    self.progress.set(value[1])
                continue
            self.busy = False
            self.state()
            if self.stop.is_set() or kind == "cancelled":
                self.status.set("전사를 취소했습니다. 이전 편집 내용은 유지됩니다.")
                self.progress.set(0)
            elif kind == "error":
                self.status.set("전사 실패 · 파일, 언어와 모델 폴더를 확인하세요.")
                self.progress.set(0)
                self.warn(value)
            else:
                self.load(value)
            return

    def load(self, data, project=None):
        self.cues = validate(data)
        self.project = project
        self.saved = self.cues if project else ()
        self.undo_stack.clear()
        self.file_label.set(
            (project or self.source).name
            if project or self.source
            else "새 자막 프로젝트"
        )
        self.progress.set(100)
        self.status.set(
            "수정할 구간을 선택하세요. 커서 위치에서 나누면 글자 수에 맞춰 시각을 나눕니다."
        )
        self.blank.place_forget()
        self.state()
        self.refresh(0)

    def row(self, i):
        c = self.cues[i]
        return (
            str(i + 1),
            timestamp(c.start_ms),
            timestamp(c.end_ms),
            "  " + c.text.replace("\n", "  "),
        )

    def refresh(self, index):
        self.current = None
        self.tree.delete(*self.tree.get_children())
        for i in range(len(self.cues)):
            self.tree.insert("", "end", iid=str(i), values=self.row(i))
        self.focus(index)

    def focus(self, i):
        self.current = i
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        c = self.cues[i]
        self.begin.set(timestamp(c.start_ms))
        self.end.set(timestamp(c.end_ms))
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", c.text)
        self.editor.edit_reset()
        self.metrics()

    def metrics(self):
        mark = "수정됨  ·  " if self.saved != self.cues else ""
        self.counter.set(
            f"{mark}{len(self.cues):,}개 구간  ·  {timestamp(self.cues[-1].end_ms)}"
        )

    def draft(self):
        return Cue(
            parse_time(self.begin.get()),
            parse_time(self.end.get()),
            self.editor.get("1.0", "end-1c"),
        )

    def remember(self):
        self.undo_stack.append((self.cues, self.current))
        self.undo_stack = self.undo_stack[-40:]

    def apply(self):
        if self.current is None or self.busy:
            return False
        i = self.current
        try:
            c = self.draft()
            if c != self.cues[i]:
                updated = validate((*self.cues[:i], c, *self.cues[i + 1 :]))
                self.remember()
                self.cues = updated
                self.tree.item(str(i), values=self.row(i))
                self.status.set(
                    "수정 내용을 적용했습니다. Ctrl+S로 프로젝트를 저장하세요."
                )
                self.metrics()
            return True
        except ValueError as e:
            return self.warn(e)

    def select(self, _event):
        selected = self.tree.selection()
        if self.busy or not selected or self.current is None:
            return
        index = int(selected[0])
        if index != self.current:
            if self.apply():
                self.focus(index)
            else:
                self.tree.selection_set(str(self.current))

    def replace(self, items, take=1):
        i = self.current
        updated = validate((*self.cues[:i], *items, *self.cues[i + take :]))
        self.remember()
        self.cues = updated
        self.refresh(min(i, len(self.cues) - 1))
        self.status.set(
            "구간 목록을 변경했습니다. 프로젝트를 저장하면 이어서 편집할 수 있습니다."
        )

    def divide(self):
        if not self.apply():
            return
        try:
            index = len(self.editor.get("1.0", "insert"))
            self.replace(split(self.cues[self.current], index))
        except ValueError as e:
            self.warn(e)

    def merge(self):
        if not self.apply():
            return
        i = self.current
        if i + 1 >= len(self.cues):
            return self.warn("마지막 구간입니다. 앞 구간을 선택하세요.")
        a, b = self.cues[i : i + 2]
        try:
            self.replace([Cue(a.start_ms, b.end_ms, a.text + " " + b.text)], 2)
        except ValueError as e:
            self.warn(e)

    def remove(self):
        if len(self.cues) < 2:
            return self.warn("최소 한 구간이 필요합니다.")
        if messagebox.askyesno(
            "구간 삭제",
            f"{self.current + 1}번 구간을 삭제할까요?",
            parent=self.root,
            default="no",
        ):
            self.replace([])

    def undo(self):
        try:
            if self.draft() != self.cues[self.current]:
                self.focus(self.current)
                return
        except ValueError:
            self.focus(self.current)
            return
        if not self.undo_stack:
            self.status.set("되돌릴 변경이 없습니다.")
            return
        self.cues, index = self.undo_stack.pop()
        self.refresh(index)
        self.status.set("마지막 수정을 되돌렸습니다.")

    def save(self, kind):
        if not self.apply():
            return
        default = Path(self.file_label.get()).stem + "." + kind
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="프로젝트 저장" if kind == "json" else "자막 내보내기",
            initialfile=default,
            defaultextension="." + kind,
            filetypes=[(kind.upper(), "*." + kind)],
            confirmoverwrite=False,
        )
        if not path:
            return
        target = Path(path)
        replace = target.exists()
        if replace and not messagebox.askyesno(
            "기존 파일 교체",
            f"{target.name}을 바꿀까요?",
            parent=self.root,
            default="no",
        ):
            return
        try:
            export(self.cues, kind, target, source=self.source, overwrite=replace)
        except (OSError, ValueError) as e:
            return self.warn(e)
        if kind == "json":
            self.project = target
            self.saved = self.cues
            self.file_label.set(target.name)
            self.metrics()
        self.status.set(f"저장 완료  ·  {target.name}")

    def close(self):
        if self.busy:
            self.request_stop()
            return
        if self.confirm_discard():
            self.root.destroy()


def open_studio(model="small", language="auto", *, force_offline=False):
    root = tk.Tk()
    Studio(root, model, language, force_offline=force_offline)
    root.mainloop()
