"""데스크톱 GUI: python -m shorts_maker.gui

대본을 쓰고, 사진·영상을 넣고, 목소리와 자막을 고른 뒤 [영상 만들기]를 누르면 MP4가 만들어집니다.
파이썬 기본 tkinter만 사용하므로 추가 설치가 필요 없습니다.
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, font as tkfont, messagebox, ttk

from .render import TRANSITIONS, Options, make_thumbnail, make_video
from .batch import collect_scripts, plan_outputs, run_batch, summary
from .thumbnail import thumbnail_path
from .script import _DIRECTIVE, ScriptError, parse_script

VOICES = {
    "선희 (여성)": ("edge", "sunhi"),
    "인준 (남성)": ("edge", "injoon"),
    "현수 (남성)": ("edge", "hyunsu"),
    "무음 (테스트)": ("silent", "sunhi"),
}

IMAGE_TYPES = [("사진", "*.jpg *.jpeg *.png *.webp *.bmp"), ("모든 파일", "*.*")]
VIDEO_TYPES = [("영상", "*.mp4 *.mov *.mkv *.webm *.avi"), ("모든 파일", "*.*")]
AUDIO_TYPES = [("오디오", "*.mp3 *.wav *.m4a *.ogg *.aac"), ("모든 파일", "*.*")]
SCRIPT_TYPES = [("대본", "*.txt"), ("모든 파일", "*.*")]

PLACEHOLDER = """# 빈 줄로 장면을 나눕니다. 위 버튼으로 사진·영상을 넣을 수 있어요.
# 말을 선택하고 [★ 강조 표시]를 누르면 자막에서 강조 색으로 보입니다.
# 상단 제목: '|'는 줄바꿈, *별표*는 강조 색. 장면 중간에 [title: 새 제목]으로 바꿀 수 있어요.
# 썸네일 문구를 비워 두면 상단 제목(없으면 첫 문장)을 씁니다.

여기에 첫 번째 장면 대사를 쓰세요.

두 번째 장면 대사입니다.
"""


def default_font() -> str:
    if sys.platform.startswith("win"):
        return "Malgun Gothic"
    if sys.platform == "darwin":
        return "Apple SD Gothic Neo"
    return "Noto Sans CJK KR"


def open_path(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class App(ttk.Frame):
    def __init__(self, root: tk.Tk):
        super().__init__(root, padding=10)
        self.root = root
        self.script_path: Path | None = None
        self.messages: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.last_output: Path | None = None
        self.last_thumbnail: Path | None = None
        self.batch_running = False

        self.voice = tk.StringVar(value=next(iter(VOICES)))
        self.rate = tk.IntVar(value=0)
        self.font_name = tk.StringVar(value=default_font())
        self.font_size = tk.IntVar(value=84)
        self.caption_chars = tk.IntVar(value=16)
        self.text_color = tk.StringVar(value="#FFFFFF")
        self.highlight_color = tk.StringVar(value="#FFD400")
        self.active_color = tk.StringVar(value="#4DE8FF")
        self.active_on = tk.BooleanVar(value=False)
        self.title = tk.StringVar()
        self.title_size = tk.IntVar(value=100)
        self.title_color = tk.StringVar(value="#FFFFFF")
        self.title_box = tk.BooleanVar(value=False)
        self.thumb_text = tk.StringVar()
        self.thumb_on = tk.BooleanVar(value=True)
        self.bgm = tk.StringVar()
        self.bgm_volume = tk.IntVar(value=12)
        self.transition = tk.StringVar(value=TRANSITIONS["fade"][1])
        self.transition_seconds = tk.DoubleVar(value=0.5)
        self.output = tk.StringVar(value=str(Path.cwd() / "output" / "shorts.mp4"))
        self.status = tk.StringVar(value="대본을 쓰고 [영상 만들기]를 누르세요.")

        self._build()
        self.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.after(100, self._poll)

    # ---------- 화면 구성 ----------
    def _build(self) -> None:
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        for text, cmd in [
            ("열기", self.open_script), ("저장", self.save_script),
            ("사진 넣기", self.insert_image), ("영상 넣기", self.insert_video),
            ("배경색 넣기", self.insert_color), ("새 장면", self.new_scene),
            ("★ 강조 표시", self.mark_emphasis),
        ]:
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 4))
        self.batch_btn = ttk.Button(bar, text="여러 대본 만들기…", command=self.start_batch)
        self.batch_btn.pack(side="right")

        # 대본 편집기
        editor = ttk.LabelFrame(self, text="대본", padding=4)
        editor.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure(2, weight=1)
        title_row = ttk.Frame(editor)
        title_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        title_row.columnconfigure(1, weight=1)
        ttk.Label(title_row, text="상단 제목").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(title_row, textvariable=self.title).grid(row=0, column=1, sticky="ew")
        ttk.Label(title_row, text="크기").grid(row=0, column=2, padx=(6, 2))
        ttk.Spinbox(title_row, from_=40, to=200, increment=5, textvariable=self.title_size,
                    width=4).grid(row=0, column=3)
        self._swatch(title_row, self.title_color, "상단 제목 색").grid(row=0, column=4, padx=(6, 0))
        ttk.Checkbutton(title_row, text="띠", variable=self.title_box).grid(row=0, column=5, padx=(6, 0))
        ttk.Label(title_row, text="썸네일 문구").grid(row=1, column=0, padx=(0, 4), pady=(4, 0))
        ttk.Entry(title_row, textvariable=self.thumb_text).grid(row=1, column=1, columnspan=3,
                                                                sticky="ew", pady=(4, 0))
        ttk.Checkbutton(title_row, text="썸네일 만들기", variable=self.thumb_on).grid(
            row=1, column=4, columnspan=2, sticky="w", padx=(6, 0), pady=(4, 0))
        text_font = tkfont.nametofont("TkTextFont").copy()
        text_font.configure(size=13)
        self.text = tk.Text(editor, wrap="word", undo=True, font=text_font, width=48, height=14)
        self.text.grid(row=2, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(editor, command=self.text.yview)
        scroll.grid(row=2, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scroll.set)
        self.text.insert("1.0", PLACEHOLDER)
        self.text.tag_configure("directive", foreground="#2563eb")
        self.text.tag_configure("comment", foreground="#8a8a8a")
        self.text.tag_configure("emphasis", background="#fff3b0")
        self.text.bind("<<Modified>>", self._on_modified)
        self._highlight()

        # 설정
        side = ttk.Frame(self)
        side.grid(row=1, column=1, sticky="nsew")
        side.columnconfigure(0, weight=1)

        voice = ttk.LabelFrame(side, text="음성", padding=(8, 4))
        voice.grid(row=0, column=0, sticky="ew")
        voice.columnconfigure(1, weight=1)
        ttk.Label(voice, text="목소리").grid(row=0, column=0, sticky="w")
        ttk.Combobox(voice, textvariable=self.voice, values=list(VOICES), state="readonly",
                     width=14).grid(row=0, column=1, sticky="ew")
        ttk.Label(voice, text="속도").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self._scale(voice, self.rate, -50, 50, "%+d%%").grid(row=1, column=1, sticky="ew", pady=(6, 0))

        sub = ttk.LabelFrame(side, text="자막", padding=(8, 4))
        sub.grid(row=1, column=0, sticky="ew", pady=6)
        sub.columnconfigure(1, weight=1)
        ttk.Label(sub, text="글꼴").grid(row=0, column=0, sticky="w")
        ttk.Combobox(sub, textvariable=self.font_name, values=self._korean_fonts(),
                     width=16).grid(row=0, column=1, columnspan=3, sticky="ew")
        ttk.Label(sub, text="크기").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(sub, from_=40, to=160, increment=4, textvariable=self.font_size,
                    width=5).grid(row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Label(sub, text="줄당 글자").grid(row=1, column=2, sticky="e", pady=(6, 0), padx=(8, 4))
        ttk.Spinbox(sub, from_=6, to=30, textvariable=self.caption_chars,
                    width=4).grid(row=1, column=3, sticky="e", pady=(6, 0))
        colors = ttk.Frame(sub)
        colors.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        ttk.Label(colors, text="글자").pack(side="left")
        self._swatch(colors, self.text_color, "자막 글자 색").pack(side="left", padx=(2, 8))
        ttk.Label(colors, text="강조").pack(side="left")
        self._swatch(colors, self.highlight_color, "*강조* 색").pack(side="left", padx=(2, 8))
        ttk.Checkbutton(colors, text="말하는 단어", variable=self.active_on).pack(side="left")
        self._swatch(colors, self.active_color, "말하는 단어 색").pack(side="left", padx=(2, 0))

        music = ttk.LabelFrame(side, text="배경음악 (선택)", padding=(8, 4))
        music.grid(row=2, column=0, sticky="ew")
        music.columnconfigure(0, weight=1)
        ttk.Entry(music, textvariable=self.bgm).grid(row=0, column=0, sticky="ew")
        ttk.Button(music, text="찾기", width=5, command=self.pick_bgm).grid(row=0, column=1, padx=(4, 0))
        ttk.Button(music, text="빼기", width=5, command=lambda: self.bgm.set("")).grid(row=0, column=2, padx=(4, 0))
        volume = ttk.Frame(music)
        volume.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        volume.columnconfigure(1, weight=1)
        ttk.Label(volume, text="음량").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self._scale(volume, self.bgm_volume, 0, 100, "%d%%").grid(row=0, column=1, sticky="ew")

        trans = ttk.LabelFrame(side, text="장면 전환", padding=(8, 4))
        trans.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        trans.columnconfigure(0, weight=1)
        ttk.Combobox(trans, textvariable=self.transition, state="readonly", width=16,
                     values=[label for _, label in TRANSITIONS.values()]).grid(row=0, column=0, sticky="ew")
        ttk.Spinbox(trans, from_=0.2, to=1.5, increment=0.1, format="%.1f", width=4,
                    textvariable=self.transition_seconds).grid(row=0, column=1, padx=(4, 0))
        ttk.Label(trans, text="초").grid(row=0, column=2, padx=(2, 0))

        out = ttk.LabelFrame(side, text="저장 위치", padding=(8, 4))
        out.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        out.columnconfigure(0, weight=1)
        ttk.Entry(out, textvariable=self.output).grid(row=0, column=0, sticky="ew")
        ttk.Button(out, text="변경", width=5, command=self.pick_output).grid(row=0, column=1, padx=(4, 0))

        # 만들기 / 진행 막대 / 결과 버튼 (아래쪽 한 줄)
        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        actions.columnconfigure(1, weight=1)
        self.make_btn = ttk.Button(actions, text="▶  영상 만들기", command=self.start)
        self.make_btn.grid(row=0, column=0, ipadx=16, ipady=6)
        self.progress = ttk.Progressbar(actions, mode="determinate")
        self.progress.grid(row=0, column=1, sticky="ew", padx=8)
        self.play_btn = ttk.Button(actions, text="영상 보기", state="disabled",
                                   command=lambda: self.last_output and open_path(self.last_output))
        self.play_btn.grid(row=0, column=2)
        self.folder_btn = ttk.Button(actions, text="폴더 열기", state="disabled",
                                     command=lambda: self.last_output and open_path(self.last_output.parent))
        self.folder_btn.grid(row=0, column=3, padx=(4, 0))
        self.thumb_only_btn = ttk.Button(actions, text="썸네일만 만들기",
                                         command=lambda: self.start(thumbnail_only=True))
        self.thumb_only_btn.grid(row=0, column=4, padx=(12, 0))
        self.thumb_btn = ttk.Button(actions, text="썸네일 보기", state="disabled",
                                    command=lambda: self.last_thumbnail and open_path(self.last_thumbnail))
        self.thumb_btn.grid(row=0, column=5, padx=(4, 0))

        # 진행 기록
        log = ttk.LabelFrame(self, text="진행 상황", padding=4)
        log.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        log.columnconfigure(0, weight=1)
        self.log = tk.Text(log, height=4, state="disabled", wrap="word")
        self.log.grid(row=0, column=0, sticky="ew")
        ttk.Label(self, textvariable=self.status).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _scale(self, parent, var: tk.IntVar, lo: int, hi: int, fmt: str) -> ttk.Frame:
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        label = ttk.Label(frame, width=5, anchor="e")
        update = lambda *_: label.configure(text=fmt % var.get())
        scale = ttk.Scale(frame, from_=lo, to=hi, orient="horizontal",
                          command=lambda v: (var.set(round(float(v))), update()))
        scale.set(var.get())
        scale.grid(row=0, column=0, sticky="ew")
        label.grid(row=0, column=1)
        update()
        return frame

    def _swatch(self, parent, var: tk.StringVar, title: str) -> tk.Label:
        """누르면 색을 고를 수 있는 작은 색 상자."""
        box = tk.Label(parent, width=2, bg=var.get(), relief="solid", borderwidth=1, cursor="hand2")

        def pick(_event=None):
            color = colorchooser.askcolor(title=title, color=var.get())[1]
            if color:
                var.set(color.upper())

        box.bind("<Button-1>", pick)
        var.trace_add("write", lambda *_: box.configure(bg=var.get()))
        return box

    def _korean_fonts(self) -> list[str]:
        keys = ("gothic", "고딕", "nanum", "나눔", "noto sans cjk", "noto sans kr", "malgun",
                "맑은", "apple sd", "gulim", "굴림", "dotum", "돋움", "batang", "바탕", "pretendard")
        fonts = sorted({f for f in tkfont.families() if any(k in f.lower() for k in keys)})
        default = default_font()
        return [default] + [f for f in fonts if f != default]

    # ---------- 대본 편집 ----------
    def _on_modified(self, _event=None) -> None:
        if self.text.edit_modified():
            self._highlight()
            self.text.edit_modified(False)

    def _highlight(self) -> None:
        for tag in ("directive", "comment", "emphasis"):
            self.text.tag_remove(tag, "1.0", "end")
        lines = self.text.get("1.0", "end-1c").split("\n")
        for i, line in enumerate(lines, 1):
            s = line.strip()
            if s.startswith("#"):
                self.text.tag_add("comment", f"{i}.0", f"{i}.end")
            elif s.startswith("[") and s.endswith("]"):
                self.text.tag_add("directive", f"{i}.0", f"{i}.end")
            else:
                for m in re.finditer(r"\*[^*]+\*", line):
                    self.text.tag_add("emphasis", f"{i}.{m.start()}", f"{i}.{m.end()}")

    def _insert_scene(self, directive: str) -> None:
        """커서가 있는 장면에 배경 지정 줄을 넣습니다. 이미 배경 줄이 있으면 바꿉니다.

        제목([title: ...]) 줄은 건드리지 않습니다.
        """
        line_no = int(self.text.index("insert").split(".")[0])
        start = line_no
        while start > 1 and self.text.get(f"{start - 1}.0", f"{start - 1}.end").strip():
            start -= 1
        last = int(self.text.index("end-1c").split(".")[0])
        i = start
        while i <= last and self.text.get(f"{i}.0", f"{i}.end").strip():
            m = _DIRECTIVE.match(self.text.get(f"{i}.0", f"{i}.end").strip())
            if m and m.group(1).lower() in ("image", "video", "color"):
                self.text.delete(f"{i}.0", f"{i}.end")
                self.text.insert(f"{i}.0", directive)
                break
            i += 1
        else:
            self.text.insert(f"{start}.0", f"{directive}\n")
        self._highlight()
        self.text.focus_set()

    def mark_emphasis(self) -> None:
        """선택한 글자를 *별표*로 감싸 자막에서 강조 색으로 보이게 합니다. 다시 누르면 풉니다."""
        try:
            start, end = self.text.index("sel.first"), self.text.index("sel.last")
        except tk.TclError:
            messagebox.showinfo("강조 표시", "강조할 말을 마우스로 먼저 선택하세요.")
            return
        selected = self.text.get(start, end)
        if len(selected) >= 2 and selected.startswith("*") and selected.endswith("*"):
            replacement = selected[1:-1]
        else:
            replacement = f"*{selected.strip('*')}*"
        self.text.delete(start, end)
        self.text.insert(start, replacement)
        self.text.tag_add("sel", start, f"{start}+{len(replacement)}c")
        self._highlight()
        self.text.focus_set()

    def insert_image(self) -> None:
        path = filedialog.askopenfilename(title="사진 선택", filetypes=IMAGE_TYPES)
        if path:
            self._insert_scene(f"[image: {path}]")

    def insert_video(self) -> None:
        path = filedialog.askopenfilename(title="영상 선택", filetypes=VIDEO_TYPES)
        if path:
            self._insert_scene(f"[video: {path}]")

    def insert_color(self) -> None:
        color = colorchooser.askcolor(title="배경색 선택", color="#1e1e2e")[1]
        if color:
            self._insert_scene(f"[color: {color}]")

    def new_scene(self) -> None:
        content = self.text.get("1.0", "end-1c").rstrip("\n")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content + "\n\n새 장면 대사를 쓰세요.\n")
        self.text.see("end")
        self.text.mark_set("insert", "end-1c linestart")
        self._highlight()
        self.text.focus_set()

    def open_script(self) -> None:
        path = filedialog.askopenfilename(title="대본 열기", filetypes=SCRIPT_TYPES)
        if not path:
            return
        self.script_path = Path(path)
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.script_path.read_text(encoding="utf-8"))
        self.output.set(str(self.script_path.with_suffix(".mp4")))
        self._highlight()
        self.status.set(f"열었습니다: {self.script_path}")

    def save_script(self) -> None:
        path = filedialog.asksaveasfilename(
            title="대본 저장", defaultextension=".txt", filetypes=SCRIPT_TYPES,
            initialfile=self.script_path.name if self.script_path else "대본.txt")
        if not path:
            return
        self.script_path = Path(path)
        self.script_path.write_text(self.text.get("1.0", "end-1c"), encoding="utf-8")
        self.status.set(f"저장했습니다: {self.script_path}")

    def pick_bgm(self) -> None:
        path = filedialog.askopenfilename(title="배경음악 선택", filetypes=AUDIO_TYPES)
        if path:
            self.bgm.set(path)

    def pick_output(self) -> None:
        current = Path(self.output.get())
        path = filedialog.asksaveasfilename(
            title="저장 위치", defaultextension=".mp4", filetypes=[("MP4 영상", "*.mp4")],
            initialdir=str(current.parent), initialfile=current.name)
        if path:
            self.output.set(path)

    # ---------- 영상 만들기 ----------
    def _write_log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self, thumbnail_only: bool = False) -> None:
        if self.worker and self.worker.is_alive():
            return
        base = self.script_path.parent if self.script_path else Path.cwd()
        try:
            scenes = parse_script(self.text.get("1.0", "end-1c"), base, title=self.title.get())
        except ScriptError as exc:
            messagebox.showerror("대본 오류", str(exc))
            return
        output = self.output.get().strip()
        if not output:
            messagebox.showerror("저장 위치", "저장할 파일 경로를 정해 주세요.")
            return
        options = self._read_options(thumbnail_only)
        if options is None:
            return

        self._begin(1 if thumbnail_only else len(scenes) * 2 + 4 + (1 if options.thumbnail else 0))
        self.status.set("썸네일을 만드는 중…" if thumbnail_only
                        else f"장면 {len(scenes)}개로 영상을 만드는 중…")

        def work():
            log = lambda m: self.messages.put(("log", m))
            try:
                if thumbnail_only:
                    log("썸네일 만드는 중")
                    self.messages.put(("thumb", make_thumbnail(scenes, output, options)))
                else:
                    self.messages.put(("done", make_video(scenes, output, options, log=log)))
            except Exception as exc:  # 어떤 오류든 화면에 보여 줍니다
                self.messages.put(("error", exc))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _read_options(self, thumbnail_only: bool = False, batch: bool = False) -> Options | None:
        """화면의 설정으로 Options를 만듭니다. 잘못된 값이 있으면 알리고 None."""
        if self.bgm.get() and not Path(self.bgm.get()).is_file():
            messagebox.showerror("배경음악 오류", "배경음악 파일을 찾을 수 없습니다.")
            return None
        engine, voice = VOICES[self.voice.get()]
        try:
            return Options(
                tts_engine=engine, voice=voice, rate=f"{self.rate.get():+d}%",
                font=self.font_name.get() or default_font(), font_size=int(self.font_size.get()),
                max_caption_chars=int(self.caption_chars.get()),
                text_color=self.text_color.get(), highlight_color=self.highlight_color.get(),
                active_color=self.active_color.get() if self.active_on.get() else None,
                title_size=int(self.title_size.get()), title_color=self.title_color.get(),
                title_box=self.title_box.get(),
                bgm=self.bgm.get() or None, bgm_volume=self.bgm_volume.get() / 100,
                transition=next(k for k, (_, label) in TRANSITIONS.items()
                                if label == self.transition.get()),
                transition_duration=float(self.transition_seconds.get()),
                thumbnail=self.thumb_on.get() or thumbnail_only,
                # 여러 대본일 때 썸네일 문구는 대본마다 [thumbnail:] → 제목 → 첫 문장으로
                thumbnail_text=None if batch else (self.thumb_text.get().strip() or None),
            )
        except (tk.TclError, ValueError):
            messagebox.showerror("설정 오류", "자막·제목 크기, 글자 수, 전환 길이는 숫자로 입력해 주세요.")
            return None

    def _begin(self, steps: int, batch: bool = False) -> None:
        self.batch_running = batch
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.progress.configure(maximum=steps, value=0)
        for btn in (self.make_btn, self.thumb_only_btn, self.batch_btn,
                    self.play_btn, self.folder_btn, self.thumb_btn):
            btn.configure(state="disabled")

    def start_batch(self) -> None:
        """대본 파일 여러 개를 골라 지금 설정으로 차례대로 만듭니다."""
        if self.worker and self.worker.is_alive():
            return
        files = filedialog.askopenfilenames(title="만들 대본 여러 개 선택 (Ctrl/Shift로 여러 개)",
                                            filetypes=SCRIPT_TYPES)
        if not files:
            return
        out_dir = filedialog.askdirectory(title="영상을 저장할 폴더",
                                          initialdir=str(Path(self.output.get() or ".").parent))
        if not out_dir:
            return
        options = self._read_options(batch=True)
        if options is None:
            return
        scripts = collect_scripts(list(files))
        outputs = plan_outputs(scripts, out_dir)
        existing = sum(1 for o in outputs if o.exists())
        message = (f"대본 {len(scripts)}개를 지금 설정으로 만듭니다.\n저장 폴더: {out_dir}\n\n"
                   "제목과 썸네일 문구는 각 대본의 [title:], [thumbnail:]을 씁니다.\n"
                   "(화면 위 '상단 제목', '썸네일 문구' 칸은 쓰지 않습니다)")
        if not messagebox.askokcancel("여러 대본 만들기", message):
            return
        skip = False
        if existing:
            skip = messagebox.askyesno(
                "이미 있는 영상", f"저장 폴더에 이미 만들어진 영상이 {existing}개 있습니다.\n"
                                  "그 대본은 건너뛸까요?\n\n(아니요: 다시 만들어 덮어씁니다)")

        self._begin(len(scripts), batch=True)
        self.status.set(f"대본 {len(scripts)}개를 차례대로 만드는 중…")

        def work():
            try:
                results = run_batch(
                    scripts, out_dir, options, log=lambda m: self.messages.put(("log", m)),
                    on_result=lambda i, r: self.messages.put(("batch_step", r)),
                    skip_existing=skip)
                self.messages.put(("batch_done", results))
            except Exception as exc:
                self.messages.put(("error", exc))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _finish(self) -> None:
        self.progress.configure(value=self.progress["maximum"])
        self.batch_running = False
        for btn in (self.make_btn, self.thumb_only_btn, self.batch_btn):
            btn.configure(state="normal")
        for btn, path in ((self.play_btn, self.last_output), (self.folder_btn, self.last_output),
                          (self.thumb_btn, self.last_thumbnail)):
            btn.configure(state="normal" if path and path.exists() else "disabled")

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "log":
                    self._write_log(payload)
                    if not self.batch_running:
                        self.progress.step(1)
                elif kind == "batch_step":
                    self.progress.step(1)
                    if payload.status in ("ok", "skipped") and payload.output.exists():
                        self.last_output = payload.output
                        thumb = thumbnail_path(payload.output)
                        self.last_thumbnail = thumb if thumb.exists() else self.last_thumbnail
                elif kind == "batch_done":
                    self._finish()
                    text = summary(payload)
                    self.status.set(text.splitlines()[0])
                    failed = any(r.status == "failed" for r in payload)
                    (messagebox.showwarning if failed else messagebox.showinfo)("여러 대본 만들기 결과", text)
                elif kind == "done":
                    self.last_output = Path(payload)
                    thumb = thumbnail_path(self.last_output)
                    self.last_thumbnail = thumb if thumb.exists() else self.last_thumbnail
                    self._finish()
                    self.status.set(f"완료! {self.last_output}")
                elif kind == "thumb":
                    self.last_thumbnail = Path(payload)
                    self._write_log(f"썸네일 완료: {self.last_thumbnail}")
                    self._finish()
                    self.status.set(f"썸네일 완료! {self.last_thumbnail}")
                else:
                    self._write_log(f"오류: {payload}")
                    self._finish()
                    self.status.set("실패했습니다. 진행 상황의 오류 내용을 확인하세요.")
                    messagebox.showerror("만들기 실패", str(payload))
        except queue.Empty:
            pass
        self.after(100, self._poll)


def main() -> None:
    root = tk.Tk()
    root.title("한국어 쇼츠 만들기")
    root.minsize(900, 640)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
