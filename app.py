"""海斗年度报告 —— 图形界面。

双击 exe → 输入 名字#编号 → 生成 22 页报告到 exe 旁边的 picture 文件夹。
界面上不出现任何命令行/日志窗口，只用一条进度条和一句状态。
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from datetime import datetime
from pathlib import Path
from tkinter import ttk

# ---- 路径：打包后一切以 exe 所在目录为准 ----
def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = _base_dir()
OUT = BASE / "picture"


def _cache_dir() -> Path:
    """缓存放到用户目录，不放程序目录旁边——发布版的文件夹里不应该出现 .cache。"""
    if getattr(sys, "frozen", False):
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AramHexAnnual"
        try:
            (root / "cache").mkdir(parents=True, exist_ok=True)
            return root / "cache"
        except OSError:
            pass
    return BASE / ".cache"


CACHE = _cache_dir()

# 窗口化运行时没有控制台，print 会炸
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

os.environ.setdefault("ARAMHEX_IMG_CACHE", str(CACHE / "img"))

import lcu_report as R      # noqa: E402
import pages as P           # noqa: E402
import single_instance      # noqa: E402
from branding import CREDIT, CREDIT_SIZE_IN_APP   # noqa: E402

APP_TITLE = "海斗年度报告"
MUTEX = "AramHexAnnual-GUI"
MUTEX_BUSY = "AramHexAnnual-Busy"   # 生成过程中持有，防止第二个实例开跑

R.CACHE_DIR = CACHE

BG = "#f5f8fe"
CARD = "#ffffff"
BORDER = "#e3e9f6"
BORDER_HI = BLUE = "#3b6ef0"
INK = "#151c2e"
SOFT = "#3b4763"
MUTED = "#8a93a8"
FAINT = "#aab3c6"
BLUE_DARK = "#2f5fd8"
GREEN = "#2f9e63"

PLACEHOLDER = "秋雨雁行#00000"
CREDIT_COLOR = FAINT          # 和上面示例行同一个灰色
BLUE_HOVER = "#5680f5"        # 生成按钮 hover 时的颜色
RED = "#e26058"               # 失败弹窗的主按钮颜色


def _app_version() -> str:
    """版本号：打包时 build.py 写到 version.txt，跟 exe 一起打进去。"""
    for p in (Path(getattr(sys, "_MEIPASS", BASE)) / "version.txt", BASE / "version.txt"):
        try:
            t = p.read_text(encoding="utf-8").strip()
            if t:
                return t
        except OSError:
            continue
    return ""


APP_VERSION = _app_version()


def _prefs_path() -> Path:
    return CACHE.parent / "prefs.json"


def _load_prefs() -> dict:
    try:
        import json
        d = json.loads(_prefs_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_prefs(d: dict) -> None:
    try:
        import json
        p = _prefs_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


class TaskbarProgress:
    """Windows 任务栏图标上的进度条（ITaskbarList3）。用不了就静默跳过。

    切到别的窗口时，也能从任务栏看到生成到哪了。
    """
    NOPROGRESS, INDETERMINATE, NORMAL, ERROR = 0, 1, 2, 4

    def __init__(self, hwnd: int):
        self.ok = False
        self._tb = None
        self._hwnd = hwnd or 0
        if sys.platform != "win32" or not self._hwnd:
            return
        try:
            import uuid
            import ctypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                            ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

            def guid(text: str):
                g = GUID()
                ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
                return g

            ole32 = ctypes.windll.ole32
            ole32.CoInitialize(None)
            p = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(guid("56FDF344-FD6D-11D0-958A-006097C9A090")), None, 1,
                ctypes.byref(guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF")), ctypes.byref(p))
            if hr != 0 or not p:
                return
            vtbl_ptr = ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p)).contents.value
            vtbl = ctypes.cast(vtbl_ptr, ctypes.POINTER(ctypes.c_void_p))

            def fn(index, *argtypes):
                return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])

            init = fn(3)                                                        # HrInit
            set_val = fn(9, ctypes.c_void_p, ctypes.c_ulonglong,
                         ctypes.c_ulonglong)                                    # SetProgressValue
            set_state = fn(10, ctypes.c_void_p, ctypes.c_int)                   # SetProgressState
            init(p)
            self._tb, self._set_val, self._set_state = p, set_val, set_state
            self.ok = True
        except Exception:
            self.ok = False

    def set(self, pct: int | None = None, state: int | None = None) -> None:
        if not self.ok:
            return
        try:
            import ctypes
            h = ctypes.c_void_p(self._hwnd)
            if state is not None:
                self._set_state(self._tb, h, int(state))
            if pct is not None:
                self._set_val(self._tb, h, int(max(0, min(100, pct))), 100)
        except Exception:
            pass


def bordered(parent, bg=CARD, border=BORDER):
    """1 像素细边框：用两层 Frame 叠出来，不用 tk 的 highlight 环（那是黑框的来源）。"""
    outer = tk.Frame(parent, bg=border)
    inner = tk.Frame(outer, bg=bg)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    return outer, inner


def _paint_titlebar(hwnd) -> None:
    """Win11：把标题栏/边框染成和窗口同色（DWMWA_CAPTION_COLOR 等）。

    用的 DWM 接口：DWMWA_BORDER_COLOR=34、CAPTION_COLOR=35、TEXT_COLOR=36。
    Win10 及以前没有这个能力，直接跳过。
    """
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes
        ver = sys.getwindowsversion()
        if ver.major < 10 or ver.build < 22000:
            return

        def colorref(hex6):
            return (int(hex6[5:7], 16) << 16) | (int(hex6[3:5], 16) << 8) | int(hex6[1:3], 16)

        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        for attr, hexv in ((35, BG), (36, INK), (34, BG)):
            val = ctypes.c_uint(colorref(hexv))
            dwm(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _hwnd_of(win) -> int:
    """Tk 窗口的顶层 HWND（标题栏染色、任务栏进度都要用）。"""
    try:
        import ctypes
        return int(ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id())
    except Exception:
        return 0


def open_dialog(parent, title: str, body: str, primary: str = "知道了",
                secondary: str = "", on_primary=None, on_secondary=None,
                accent: str | None = None, topmost: bool = True):
    """统一风格的弹窗（淡蓝底 + 自绘按钮），所有提示都走这个。

    parent 可以是 App、Toplevel，也可以是隐藏的 Tk（拿不到父窗口就居中到屏幕）。
    Enter = 主按钮，Esc / 右上角 = 关闭。返回 Toplevel。
    """
    accent = accent or BLUE
    dlg = tk.Toplevel(parent)
    dlg.withdraw()
    dlg.title(title)
    dlg.configure(bg=BG)
    dlg.resizable(False, False)
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    try:
        dlg.attributes("-topmost", bool(topmost))
    except tk.TclError:
        pass

    wrap = tk.Frame(dlg, bg=BG)
    wrap.pack(padx=30, pady=(22, 18))
    tk.Label(wrap, text=title, bg=BG, fg=INK,
             font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    tk.Label(wrap, text=body, bg=BG, fg=SOFT, justify="left", wraplength=420,
             font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(10, 0))

    btns = tk.Frame(wrap, bg=BG)
    btns.pack(anchor="e", pady=(18, 0))

    def close():
        try:
            dlg.grab_release()
        except tk.TclError:
            pass
        dlg.destroy()

    def hit():
        close()
        if on_primary:
            on_primary()

    def hit_secondary():
        close()
        if on_secondary:
            on_secondary()

    sec = None
    if secondary:
        sec = tk.Button(btns, text=secondary, command=hit_secondary, relief="flat",
                        bg=BG, fg=MUTED, activebackground=BG, activeforeground=SOFT,
                        font=("Microsoft YaHei UI", 10), cursor="hand2",
                        bd=0, highlightthickness=0, padx=14, pady=8)
        sec.pack(side="right")
    pri = tk.Button(btns, text=primary, command=hit, relief="flat",
                    bg=accent, fg="white", activebackground=accent,
                    activeforeground="white", font=("Microsoft YaHei UI", 10, "bold"),
                    cursor="hand2", bd=0, highlightthickness=0, padx=18, pady=8)
    pri.pack(side="right", padx=(0, 10) if secondary else 0)
    if sec is not None:
        sec.bind("<Enter>", lambda _e: sec.configure(fg=SOFT))
        sec.bind("<Leave>", lambda _e: sec.configure(fg=MUTED))

    dlg.bind("<Return>", lambda _e: hit())
    dlg.bind("<Escape>", lambda _e: close())
    dlg.protocol("WM_DELETE_WINDOW", close)
    dlg.update_idletasks()

    # 尽量在主窗口正中；没有可见父窗口（单实例提示那种）就居中到屏幕
    try:
        if parent is not None and parent.winfo_viewable():
            x = parent.winfo_rootx() + (parent.winfo_width() - dlg.winfo_width()) // 2
            y = parent.winfo_rooty() + (parent.winfo_height() - dlg.winfo_height()) // 3
        else:
            raise tk.TclError
    except Exception:
        x = (dlg.winfo_screenwidth() - dlg.winfo_width()) // 2
        y = (dlg.winfo_screenheight() - dlg.winfo_height()) // 3
    dlg.geometry(f"+{max(0, x)}+{max(0, y)}")
    dlg.deiconify()
    dlg.lift()
    dlg.focus_force()
    _paint_titlebar(_hwnd_of(dlg))
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    return dlg


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} {APP_VERSION}".strip())
        self._set_icon()
        self.configure(bg=BG)
        self.resizable(False, False)
        self.geometry("640x560")
        # 窗口置顶：默认开。不然生成完的「生成成功」弹窗、以及窗口本身
        # 会被别的程序挡在后面，用户就以为卡死了。可以在界面底部取消勾选。
        self._topmost = tk.BooleanVar(value=True)
        self.attributes("-topmost", True)
        self._q: queue.Queue = queue.Queue()
        self._busy = False
        self._last_dir: Path | None = None
        self.auto = False
        self._client_ok = False
        self._t_start = 0.0
        self._marquee = False

        self._style()
        self._build_ui()
        # 上次查过的 ID：下次打开直接填上
        last_id = str(_load_prefs().get("last_id") or "").strip()
        if last_id and not self.var.get():
            self.var.set(last_id)
        self.after(30, self._style_titlebar)
        self.after(60, self._init_taskbar)
        self.after(80, self._drain)
        # 点界面其它地方就把历史下拉收起来
        self.bind("<Button-1>", self._hist_click_outside, add="+")
        self.after(120, self._check_client)
        self.after(3000, self._poll_client)
        self.after(500, self._tick)

    def _set_icon(self):
        """窗口/任务栏图标用打包进去的 app.ico（不依赖外部文件）。"""
        try:
            root = Path(getattr(sys, "_MEIPASS", BASE))
            ico = root / "app.ico"
            if ico.is_file():
                self.iconbitmap(default=str(ico))
        except Exception:
            pass

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Bar.Horizontal.TProgressbar", troughcolor="#e8eefb",
                     background=BLUE, bordercolor="#e8eefb", lightcolor=BLUE,
                     darkcolor=BLUE, thickness=10, borderwidth=0)

    # ---------------- 界面 ----------------
    def _build_ui(self):
        pad = 36
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=pad, pady=(30, 0))
        tk.Label(head, text="海斗年度报告", bg=BG, fg=INK,
                 font=("Microsoft YaHei UI", 22, "bold")).pack(anchor="w")
        tk.Label(head, text="把这一年的海克斯大乱斗，做成 23 页图片报告",
                 bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(8, 0))

        # 客户端状态
        s_outer, s_in = bordered(self)
        s_outer.pack(fill="x", padx=pad, pady=(20, 0))
        row = tk.Frame(s_in, bg=CARD)
        row.pack(fill="x", padx=18, pady=12)
        self.dot = tk.Canvas(row, width=12, height=12, bg=CARD, highlightthickness=0, bd=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(2, 2, 11, 11, fill=FAINT, outline="")
        self.client_label = tk.Label(row, text="正在检测客户端…", bg=CARD, fg=MUTED,
                                     font=("Microsoft YaHei UI", 10))
        self.client_label.pack(side="left", padx=(10, 0))
        self.recheck = tk.Button(row, text="重新检测", command=self._check_client, relief="flat",
                                 bg=CARD, fg=BLUE, activebackground=CARD, activeforeground=BLUE_DARK,
                                 font=("Microsoft YaHei UI", 9), cursor="hand2", bd=0,
                                 highlightthickness=0)
        self.recheck.pack(side="right")
        self.recheck.bind("<Enter>", lambda _e: self.recheck.configure(fg=BLUE_DARK))
        self.recheck.bind("<Leave>", lambda _e: self.recheck.configure(fg=BLUE))

        # 输入
        c_outer, c_in = bordered(self)
        c_outer.pack(fill="x", padx=pad, pady=(14, 0))
        box = tk.Frame(c_in, bg=CARD)
        box.pack(fill="x", padx=18, pady=16)
        tk.Label(box, text="ID", bg=CARD, fg=MUTED,
                 font=("Microsoft YaHei UI", 10)).pack(side="left")

        e_outer, e_in = bordered(box, bg="#f3f6fd", border="#e1e8f7")
        e_outer.pack(side="left", fill="x", expand=True, padx=(14, 0))
        self.var = tk.StringVar()
        self.entry = tk.Entry(e_in, font=("Microsoft YaHei UI", 14), relief="flat",
                              bd=0, highlightthickness=0, bg="#f3f6fd", fg=INK,
                              insertbackground=BLUE, textvariable=self.var)
        # 右边那个 ▾：点开列出最近生成成功的 ID（抗锯齿小箭头图）
        self._build_chevron_images()
        self.hist_btn = tk.Label(e_in, image=self._chev["normal"], bg="#f3f6fd",
                                 bd=0, highlightthickness=0, cursor="hand2")
        self.hist_btn.pack(side="right", padx=(0, 10), pady=(0, 1))
        self.hist_btn.bind("<Button-1>", lambda _e: self._show_history())
        self.hist_btn.bind("<Enter>", lambda _e: self.hist_btn.configure(image=self._chev["hover"]))
        self.hist_btn.bind("<Leave>", lambda _e: self.hist_btn.configure(image=self._chev["normal"]))    # noqa: E501
        self.entry.pack(side="left", fill="x", expand=True, padx=10, pady=7)
        # 占位文字用浮在上面的 Label，不放进 Entry——否则中文输入法组字时清不掉
        self.ghost = tk.Label(e_in, text=PLACEHOLDER, bg="#f3f6fd", fg=FAINT,
                              font=("Microsoft YaHei UI", 14), cursor="xterm")
        self.ghost.bind("<Button-1>", lambda _e: self.entry.focus_set())
        self.var.trace_add("write", lambda *_: self._sync_ghost())
        self._sync_ghost()
        self.entry.bind("<FocusIn>", self._entry_in)
        self.entry.bind("<FocusOut>", self._entry_out)
        self.entry.bind("<Return>", lambda _e: self._start())
        self._entry_outer = e_outer

        # 按钮
        self.btn = tk.Button(self, text="生成报告", command=self._start, relief="flat",
                             bg=BLUE, fg="white", activebackground=BLUE_DARK,
                             activeforeground="white", font=("Microsoft YaHei UI", 13, "bold"),
                             cursor="hand2", bd=0, highlightthickness=0, pady=12)
        self.btn.pack(fill="x", padx=pad, pady=(18, 0))
        self.btn.bind("<Enter>", lambda _e: self._btn_hover(True))
        self.btn.bind("<Leave>", lambda _e: self._btn_hover(False))

        # 进度
        prog = tk.Frame(self, bg=BG)
        prog.pack(fill="x", padx=pad, pady=(20, 0))
        self.bar = ttk.Progressbar(prog, style="Bar.Horizontal.TProgressbar",
                                   orient="horizontal", mode="determinate", maximum=100)
        self.bar.pack(fill="x")
        info = tk.Frame(prog, bg=BG)
        info.pack(fill="x", pady=(8, 0))
        self.stage = tk.Label(info, text="准备就绪", bg=BG, fg=MUTED,
                              font=("Microsoft YaHei UI", 9))
        self.stage.pack(side="left")
        self.pct = tk.Label(info, text="", bg=BG, fg=BLUE,
                            font=("Microsoft YaHei UI", 10, "bold"))
        self.pct.pack(side="right")

        tk.Label(self, text=f"格式：名字#编号，例如 {PLACEHOLDER}", bg=BG, fg=FAINT,
                 font=("Microsoft YaHei UI", 9)).pack(pady=(16, 0))
        # 置顶开关：自绘的小胶囊（系统复选框太土了）
        pin = tk.Frame(self, bg=BG)
        pin.pack(pady=(8, 0))
        self._build_pin_images()
        self._pin = tk.Label(pin, bg=BG, bd=0, highlightthickness=0, cursor="hand2")
        self._pin.pack(side="left")
        self._pin.bind("<Button-1>", lambda _e: self._toggle_topmost())
        self._pin_label = tk.Label(pin, text="窗口置顶", bg=BG, fg=MUTED,
                                   font=("Microsoft YaHei UI", 9))
        self._pin_label.pack(side="left", padx=(8, 0))
        for w in (self._pin, self._pin_label):
            w.bind("<Enter>", lambda _e: self._pin_label.configure(fg=SOFT))
            w.bind("<Leave>", lambda _e: self._pin_label.configure(fg=MUTED))
        self._draw_pin()
        tk.Label(self, text=CREDIT, bg=BG, fg=CREDIT_COLOR,
                 font=("Microsoft YaHei UI", CREDIT_SIZE_IN_APP)).pack(pady=(4, 0))

        # 自检用：环境变量预填 ID（避开命令行中文参数编码问题）
        demo = os.environ.get("ARAMHEX_DEMO_ID")
        if demo:
            self.var.set(demo)

    # ---------------- 占位文字 ----------------
    def _sync_ghost(self):
        """输入框空的时候才显示灰色的示例，一敲字就消失，且不参与输入。"""
        if self.var.get():
            self.ghost.place_forget()
        else:
            self.ghost.place(x=12, rely=0.5, anchor="w")

    def _entry_in(self, _e=None):
        self._entry_outer.configure(bg=BLUE)

    def _entry_out(self, _e=None):
        self._entry_outer.configure(bg="#e1e8f7")

    def _riot_id(self) -> str:
        return self.var.get().strip()

    def _style_titlebar(self):
        """把主窗口顶部的系统标题栏/边框染成和窗口同色（Win11）。"""
        _paint_titlebar(_hwnd_of(self))

    def _build_chevron_images(self):
        """输入框右边的小箭头（正常/悬停两张）。

        用 PIL 4 倍超采样画，Tk 直接用字体的 ▾ 会发虚、也不好调颜色。
        """
        from PIL import Image, ImageDraw, ImageTk
        w, h, k = 12, 8, 4
        out = {}
        for name, col in (("normal", (170, 179, 198, 255)), ("hover", (59, 110, 240, 255))):
            im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            pts = [(2, 2), (6, 6), (10, 2)]
            d.line([(x * k, y * k) for x, y in pts], fill=col, width=int(1.8 * k))
            for x, y in pts:                       # 圆头，看起来柔和些
                r = 0.95 * k
                d.ellipse([x * k - r, y * k - r, x * k + r, y * k + r], fill=col)
            out[name] = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))
        self._chev = out

    def _build_pin_images(self):
        """胶囊开关的两张图（开/关）。

        Tk Canvas 画的圆没有抗锯齿，边缘一齿一齿的；所以用 PIL 4 倍超采样再缩小，
        缩回 40×22 平滑自然。
        """
        from PIL import Image, ImageDraw, ImageTk
        w, h, k = 40, 22, 4
        ph = {}
        for on in (True, False):
            im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            fill = (59, 110, 240, 255) if on else (203, 213, 231, 255)
            d.rounded_rectangle([0, 0, w * k - 1, h * k - 1], (h * k) // 2, fill=fill)
            cx = (30 if on else 10) * k
            cy = (h * k) // 2
            r = 7 * k
            d.ellipse([cx - r, cy - r, cx + r - 1, cy + r - 1], fill=(255, 255, 255, 255))
            ph[on] = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))
        self._pin_on, self._pin_off = ph[True], ph[False]

    def _btn_hover(self, on: bool):
        """「生成报告」按钮 hover 时亮一点（正在生成就不变）。"""
        if self._busy:
            return
        self.btn.configure(bg=BLUE_HOVER if on else BLUE)

    def _init_taskbar(self):
        """把任务栏进度条对象挂上（拿不到就算了，不影响用）。"""
        self._taskbar = TaskbarProgress(_hwnd_of(self))

    def _tb_set(self, pct=None, state=None):
        tb = getattr(self, "_taskbar", None)
        if tb is not None:
            tb.set(pct=pct, state=state)

    def _draw_pin(self):
        """置顶开关的胶囊图：开=蓝色+圆点在右，关=灰色+圆点在左。"""
        self._pin.configure(image=self._pin_on if self._topmost.get() else self._pin_off)

    def _toggle_topmost(self):
        self._topmost.set(not self._topmost.get())
        self._apply_topmost()

    def _apply_topmost(self):
        """「窗口置顶」开关（默认置顶）。"""
        try:
            self.attributes("-topmost", bool(self._topmost.get()))
        except tk.TclError:
            pass
        self._draw_pin()

    # ---------------- 客户端检测 ----------------
    def _check_client(self):
        ok = R.client_running()
        self._client_ok = ok
        if ok:
            self.dot.itemconfigure(self.dot_id, fill=GREEN)
            self.client_label.configure(text="已检测到英雄联盟客户端", fg=SOFT)
        elif R.load_token():
            # 客户端没开，但之前登录过、凭证还没过期：也能查
            left = R.token_seconds_left()
            hrs = left / 3600
            txt = (f"客户端没开（用之前的登录凭证，还能用 {hrs:.1f} 小时）" if hrs >= 1
                   else f"客户端没开（之前的登录凭证还能用 {left // 60} 分钟）")
            self.dot.itemconfigure(self.dot_id, fill=(214, 168, 74))
            self.client_label.configure(text=txt, fg=MUTED)
        else:
            self.dot.itemconfigure(self.dot_id, fill=FAINT)
            self.client_label.configure(text="没检测到客户端（请先打开 WeGame 并登录）", fg=MUTED)
        return ok

    def _poll_client(self):
        if not self._busy:
            self._check_client()
        self.after(3000, self._poll_client)

    # ---------------- 进度 ----------------
    def _marquee_on(self):
        if not self._marquee:
            self._marquee = True
            self.bar.stop()
            self.bar.configure(mode="indeterminate")
            self.bar.start(14)
            self._tb_set(state=TaskbarProgress.INDETERMINATE)

    def _marquee_off(self):
        if self._marquee:
            self._marquee = False
            self.bar.stop()
            self.bar.configure(mode="determinate")
            self._tb_set(state=TaskbarProgress.NORMAL, pct=getattr(self, "_pct", 0))

    def _drain(self):
        try:
            while True:
                kind, payload = self._q.get_nowait()
                if kind == "progress":
                    pct, label = payload
                    self._pct = pct
                    if pct > 2:
                        self._marquee_off()
                        self.bar["value"] = pct
                        self.pct.configure(text=f"{pct}%")
                        self._tb_set(pct=pct)
                    if label:
                        self.stage.configure(text=label)
                elif kind == "done":
                    self._finish(True, payload)
                elif kind == "error":
                    self._finish(False, payload)
        except queue.Empty:
            pass
        except Exception:
            pass
        finally:
            self.after(120, self._drain)

    def _tick(self):
        """干活时：显示已等秒数（任何百分比下都要显示，不然用户以为卡死了）。
        同时检查后台线程是不是已死。"""
        if self._busy:
            th = getattr(self, "_thread", None)
            if th is not None and not th.is_alive() and self._q.empty():
                # 线程没了、队列也空了，说明它连异常都没抛出来。
                # 不能让界面永远卡着——直接当成失败恢复。
                self._diag_text = (f"{APP_TITLE} {APP_VERSION or '?'} · E17\n"
                                   f"ID: {self._riot_id()}\n"
                                   f"{R.env_summary()}\n"
                                   "后台任务线程意外结束")
                self._q.put(("error", ("E17", "后台任务意外结束（客户端可能在重启）。请重新点一次生成。")))
            sec = time.time() - self._t_start
            if sec >= 3:
                if self._marquee:
                    self.pct.configure(text=f"已等 {sec:.0f}s")
                else:
                    self.pct.configure(text=f"{getattr(self, '_pct', 0)}% · 已等 {sec:.0f}s")
        self.after(500, self._tick)

    # ---------------- 历史记录下拉 ----------------
    def _recent_ids(self) -> list:
        try:
            return [x for x in (_load_prefs().get("recent") or []) if x]
        except Exception:
            return []

    def _show_history(self):
        """点输入框右边的箭头：列出最近生成成功的 ID，点一下就填进去。

        白卡片 + 圆角（用 -transparentcolor 把小圆角外的底色变透明），
        每行右侧一个 ×，点了就从历史里删掉。
        """
        if getattr(self, "_hist_pop", None) is not None:
            self._close_history()
            return
        ids = self._recent_ids()
        if not ids:
            return

        w = self._entry_outer.winfo_width()
        row_h, head_h, pad_b = 34, 32, 8
        h = head_h + row_h * len(ids) + pad_b
        MAGIC = "#ff00ff"                       # 透明色：圆角外面都用它

        pop = tk.Toplevel(self)
        pop.overrideredirect(True)
        try:
            pop.attributes("-topmost", bool(self._topmost.get()))
        except tk.TclError:
            pass
        pop.configure(bg=MAGIC)
        try:
            pop.attributes("-transparentcolor", MAGIC)
        except tk.TclError:
            pop.configure(bg=BORDER)            # 不支持透明色就退回普通矩形

        # 圆角白卡片。注意：不能超采样抗锯齿——边缘混出来的粉色像素
        # 不会被 -transparentcolor 认出来，会留一圈粉边；1:1 画就只有纯白/纯品红。
        from PIL import Image, ImageDraw, ImageTk
        im = Image.new("RGB", (w, h), (255, 0, 255))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, w - 1, h - 1], 10,
                            fill=(255, 255, 255), outline=(226, 233, 246))
        self._hist_bg = ImageTk.PhotoImage(im)
        cv = tk.Canvas(pop, width=w, height=h, bg=MAGIC, highlightthickness=0, bd=0)
        cv.pack()
        cv.create_image(0, 0, anchor="nw", image=self._hist_bg)

        # 小标题
        cv.create_text(14, head_h // 2 + 2, anchor="w", text="最近查过的",
                       fill=FAINT, font=("Microsoft YaHei UI", 9))

        for i, text in enumerate(ids):
            y = head_h + i * row_h
            row = tk.Frame(cv, bg=CARD)
            label = tk.Label(row, text=text, bg=CARD, fg=INK, anchor="w",
                             font=("Microsoft YaHei UI", 10), padx=14)
            label.pack(side="left", fill="x", expand=True)
            xbtn = tk.Label(row, text="×", bg=CARD, fg=FAINT,
                            font=("Microsoft YaHei UI", 11), width=3)
            xbtn.pack(side="right", fill="y")
            cv.create_window(0, y, anchor="nw", window=row, width=w, height=row_h)

            def lighten(_e=None, ws=(row, label, xbtn)):
                for x in ws:
                    x.configure(bg="#eef3fd")

            def darken(_e=None, ws=(row, label, xbtn)):
                for x in ws:
                    x.configure(bg=CARD)

            for wd in (row, label):
                wd.bind("<Enter>", lighten)
                wd.bind("<Leave>", darken)
                wd.bind("<Button-1>", lambda _e, t=text: self._pick_history(t))
            xbtn.bind("<Enter>", lambda _e, b=xbtn: b.configure(fg=RED))
            xbtn.bind("<Leave>", lambda _e, b=xbtn: b.configure(fg=FAINT))
            xbtn.bind("<Button-1>", lambda _e, t=text: self._delete_history(t))

        self._hist_pop = pop
        self._hist_opened_at = time.time()
        pop.update_idletasks()
        x = self._entry_outer.winfo_rootx()
        y = self._entry_outer.winfo_rooty() + self._entry_outer.winfo_height() + 4
        pop.geometry(f"{w}x{h}+{x}+{y}")
        pop.deiconify()
        pop.bind("<FocusOut>", lambda _e: self._close_history())

    def _delete_history(self, text: str):
        """把某条从历史里删掉（只删列表记录，不动 picture 里的旧报告）。"""
        pref = _load_prefs()
        recent = [x for x in (pref.get("recent") or []) if x != text]
        pref["recent"] = recent
        if pref.get("last_id") == text:          # 下次打开也不再自动填它
            pref["last_id"] = recent[0] if recent else ""
        _save_prefs(pref)
        self._close_history()
        if recent:
            self.after(30, self._show_history)

    def _hist_click_outside(self, _e=None):
        # 弹出那一下会立刻触发根窗口的点击事件，忽略它（不然一闪就没）
        if time.time() - getattr(self, "_hist_opened_at", 0) < 0.2:
            return
        self._close_history()

    def _pick_history(self, text: str):
        self._close_history()
        self.var.set(text)
        self.entry.icursor("end")
        self.entry.focus_set()

    def _close_history(self):
        pop = getattr(self, "_hist_pop", None)
        if pop is not None:
            self._hist_pop = None
            try:
                pop.destroy()
            except tk.TclError:
                pass

    # ---------------- 动作 ----------------
    def _existing_dir(self, riot_id: str):
        """picture 下面已经生成过这个 ID 的报告了吗？返回目录，没有就 None。"""
        try:
            s = R.normalize_riot_id(riot_id)
            name, sep, tag = s.rpartition("#")
            if not sep or not name.strip():
                return None
            d = P.player_dir(OUT, {"game_name": name.strip(), "tag": tag.strip()})
            if d.is_dir() and any(d.glob("*.png")):
                return d
        except Exception:
            pass
        return None

    def _start(self):
        if self._busy:
            return
        riot_id = self._riot_id()
        if not riot_id:
            self._dialog("还差一步", f"请先填 ID，格式：名字#编号\n例如 {PLACEHOLDER}", "知道了")
            return
        if "#" not in riot_id.replace("＃", "#"):
            self._dialog("格式不对", f"要带上编号，例如 {PLACEHOLDER}", "知道了")
            return

        # picture 里已经有一份了？先问一句，别白白重跑一分钟
        old = self._existing_dir(riot_id)
        if old is not None:
            self._dialog("这份报告已经有了",
                         f"在 picture 里找到之前生成的：\n\n{old}\n\n"
                         "要重新查一遍战绩、重新生成吗？",
                         "重新生成", secondary="打开旧的",
                         on_primary=lambda: self._begin(riot_id),
                         on_secondary=lambda: self._open_out(old))
            return
        self._begin(riot_id)

    def _begin(self, riot_id: str):
        """真正开始生成（已经过了「要不要重新生成」那一关）。"""
        if not self._check_client() and not self.auto and not R.load_token():
            self._dialog("没有检测到客户端",
                         "请先打开英雄联盟客户端（WeGame）并登录一次。\n"
                         "（登录一次之后，不关客户端也能查一阵；凭证过期后可再开一次）",
                         "知道了", accent=RED)
            return

        self._busy = True
        self._t_start = time.time()
        self.btn.configure(state="disabled", text="生成中…", bg="#9db6f5")
        self.bar["value"] = 0
        self.pct.configure(text="")
        self.stage.configure(text="正在连接客户端…")
        self._marquee_on()
        self._thread = threading.Thread(target=self._worker, args=(riot_id,), daemon=True)
        self._thread.start()

    def _worker(self, riot_id: str):
        def prog(pct, label=""):
            self._q.put(("progress", (pct, label)))

        # 过程日志：平时不显示，只在失败时一并写进 error.log，
        # 这样用户发回来的日志里能看到到底卡在哪一步（哪个大区节点、扫到几局…）
        logs: list = []

        def logline(s):
            logs.append(str(s))

        try:
            prog(2, "正在连接客户端…（客户端刚重启过的话要重新读一次端口）")
            lcu = R.connect()
            prog(8, "已连上客户端，正在解析 ID…")
        except R.LcuError:
            # 客户端没开：用之前存下的凭证继续（能查到凭证过期）
            lcu = None
            tok_left = R.token_seconds_left()
            prog(8, f"客户端没开，用之前的登录凭证（还能用 {tok_left // 3600} 小时）…")
        try:
            who = R.resolve_riot_id(lcu, riot_id)
            prog(10, f"已找到 {who['game_name']}#{who['tag']}，开始读取战绩")
            out, total = P.build(who["puuid"], who, out=OUT,
                                 log=logline, progress=prog)
            try:                      # 记住这次查的 ID，下次打开直接填上
                pref = _load_prefs()
                pref["last_id"] = riot_id
                recent = [riot_id] + [x for x in (pref.get("recent") or []) if x != riot_id]
                pref["recent"] = recent[:5]
                _save_prefs(pref)
            except Exception:
                pass
            self._q.put(("done", out))
        except BaseException as e:              # noqa: BLE001
            # 必须是 BaseException：SystemExit 等不属于 Exception，
            # 漏掉的话线程会静默死掉，界面永远停在「生成中」。
            code = getattr(e, "code", "E99")
            msg = str(e).strip() or f"{type(e).__name__}（已记录到日志）"
            where = ""
            try:
                frames = traceback.extract_tb(e.__traceback__)
                where = " → ".join(f"{Path(f.filename).name}:{f.lineno}"
                                    for f in frames[-4:])
            except Exception:
                pass

            # 给用户的「复制错误信息」文本：版本/错误码/ID/环境/位置/过程日志
            # —— 发到评论区或私信，作者拿这一段就能定位。
            parts = [f"{APP_TITLE} {APP_VERSION or '?'} · {code}",
                     f"ID: {riot_id}",
                     R.env_summary()]
            if where:
                parts.append(f"位置: {where}")
            parts.append("错误: " + msg.replace("\n", " / "))
            if logs:
                parts.append("-- 过程 --")
                parts.extend(logs[-30:])
            self._diag_text = "\n".join(x for x in parts if x)

            # 写一份详细日志，用户反馈时直接发这个文件就够了
            log_path = ""
            try:
                logf = CACHE.parent / "error.log"
                logf.parent.mkdir(parents=True, exist_ok=True)
                with open(logf, "a", encoding="utf-8") as fh:
                    fh.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
                    fh.write(f"版本: {APP_VERSION or '?'} · {R.env_summary()}\n")
                    fh.write(f"ID: {riot_id}\n")
                    fh.write(f"错误码: {code}  位置: {where}\n")
                    fh.write(f"{type(e).__name__}: {e}\n")
                    fh.write(traceback.format_exc())
                    if logs:
                        fh.write("--- 过程日志 ---\n")
                        fh.write("\n".join(logs[-200:]) + "\n")
                log_path = str(logf)
                self._log_path = log_path
            except Exception:
                self._log_path = ""
            self._q.put(("error", (code, msg)))

    def _finish(self, ok: bool, payload):
        self._busy = False
        self._marquee_off()
        self.btn.configure(state="normal", text="生成报告", bg=BLUE)
        if ok:
            self._last_dir = Path(payload)
            self.bar["value"] = 100
            self.pct.configure(text="100%")
            self.stage.configure(text=f"完成 · 用时 {time.time() - self._t_start:.0f} 秒")
            self._tb_set(pct=100, state=TaskbarProgress.NORMAL)
            self.after(2000, lambda: self._tb_set(state=TaskbarProgress.NOPROGRESS))
        else:
            self.bar["value"] = 0
            self.pct.configure(text="")
            self.stage.configure(text="生成失败")
            self._tb_set(state=TaskbarProgress.ERROR)
            self.after(3000, lambda: self._tb_set(state=TaskbarProgress.NOPROGRESS))

        if self.auto:
            try:
                with open(BASE / "autogui.log", "a", encoding="utf-8") as fh:
                    fh.write(("OK " if ok else "ERR ") + str(payload) + "\n")
            except OSError:
                pass
            self.after(200, self.destroy)
            return

        if ok:
            self._dialog("生成成功", f"报告已生成到：\n\n{self._last_dir}\n\n现在打开文件夹？",
                         "打开文件夹", secondary="关闭", on_primary=self._open_out)
        else:
            # 弹窗里只留「错在哪 + 错误码」，要简短——方便用户直接丢评论区。
            # 点「复制错误信息」会拷一段完整诊断文本（含环境/位置/过程日志）。
            if isinstance(payload, tuple) and len(payload) == 2:
                code, text = payload
            else:
                code, text = "E99", str(payload)
            body = (f"{str(text).strip()}\n\n"
                    f"错误码 {code} · v{APP_VERSION.lstrip('v') if APP_VERSION else '?'}")
            self._dialog("生成失败", body, "知道了", secondary="复制错误信息",
                         on_secondary=self._copy_diag, accent=RED)

    def _copy_diag(self):
        """把诊断信息拷到剪贴板（用户直接粘贴发出来就行）。"""
        text = getattr(self, "_diag_text", "") or ""
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
        except tk.TclError:
            pass
        self._dialog("已复制", "错误信息已复制到剪贴板，直接粘贴发出来就行。", "好的")

    def _dialog(self, title: str, body: str, primary: str, secondary: str = "",
                on_primary=None, accent: str | None = None, on_secondary=None):
        """弹窗统一走模块级的 open_dialog（同一种风格）。"""
        return open_dialog(self, title, body, primary, secondary=secondary,
                           on_primary=on_primary, on_secondary=on_secondary,
                           accent=accent, topmost=bool(self._topmost.get()))

    def _open_out(self, target=None):
        target = target or self._last_dir or OUT
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(target)                # noqa: S606
        except Exception:
            self._dialog("输出目录", str(target), "知道了")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--run":
        _logf = BASE / "run.log"

        def _w(s):
            with open(_logf, "a", encoding="utf-8") as fh:
                fh.write(str(s) + "\n")

        R.LOG = _w
        try:
            _lcu = R.connect()
            _who = R.resolve_riot_id(_lcu, sys.argv[2])
            _out, _total = P.build(_who["puuid"], _who, out=OUT, log=_w)
            _w(f"输出：{_out}")
            sys.exit(0)
        except Exception as exc:                # noqa: BLE001
            _w(f"[错误] {type(exc).__name__}: {exc}")
            try:                               # 命令行路径也写一份，方便定位
                logf = CACHE.parent / "error.log"
                logf.parent.mkdir(parents=True, exist_ok=True)
                with open(logf, "a", encoding="utf-8") as fh:
                    fh.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} (--run) =====\n")
                    fh.write(f"ID: {sys.argv[2] if len(sys.argv) > 2 else ''}\n")
                    fh.write(f"{type(exc).__name__}: {exc}\n")
                    fh.write(traceback.format_exc())
            except Exception:
                pass
            sys.exit(1)

    if len(sys.argv) > 2 and sys.argv[1] == "--autogui":
        _app = App()
        _app.auto = True
        _app.var.set(sys.argv[2])
        _app.after(500, _app._start)
        _app.mainloop()
        sys.exit(0)

    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    # 单实例：已有窗口就提到前台，不开第二个
    if not single_instance.acquire(MUTEX, wait_ms=300):
        if single_instance.focus_existing(APP_TITLE):
            sys.exit(0)
        try:
            import tkinter as _tk
            _r = _tk.Tk()
            _r.withdraw()
            tip = "程序已经在运行了（可能在后台，看看任务栏）。"
            if single_instance.denied:
                tip = "已经有一个以管理员身份运行的程序了。\n先用那个，或者把它关掉再开这个。"
            _d = open_dialog(_r, "海斗年度报告", tip, "知道了")
            _r.wait_window(_d)      # 等用户点完再退出
            _r.destroy()
        except Exception:
            pass
        sys.exit(0)

    App().mainloop()
