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
from tkinter import messagebox, ttk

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


def bordered(parent, bg=CARD, border=BORDER):
    """1 像素细边框：用两层 Frame 叠出来，不用 tk 的 highlight 环（那是黑框的来源）。"""
    outer = tk.Frame(parent, bg=border)
    inner = tk.Frame(outer, bg=bg)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    return outer, inner


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("海斗年度报告")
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
        self.after(30, self._style_titlebar)
        self.after(80, self._drain)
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
        tk.Button(row, text="重新检测", command=self._check_client, relief="flat",
                  bg=CARD, fg=BLUE, activebackground=CARD, activeforeground=BLUE_DARK,
                  font=("Microsoft YaHei UI", 9), cursor="hand2", bd=0,
                  highlightthickness=0).pack(side="right")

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
        self.entry.pack(fill="x", padx=10, pady=7)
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
        tk.Label(pin, text="窗口置顶", bg=BG, fg=MUTED,
                 font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(8, 0))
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
        """Win11：把系统标题栏/边框染成和窗口同色，去掉顶部那条灰边。

        用的 DWM 接口：DWMWA_BORDER_COLOR=34、CAPTION_COLOR=35、TEXT_COLOR=36。
        Win10 及以前没有这个能力，直接跳过。
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            ver = sys.getwindowsversion()
            if ver.major < 10 or ver.build < 22000:
                return
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.winfo_id()) or self.winfo_id()

            def colorref(hex6):
                return (int(hex6[5:7], 16) << 16) | (int(hex6[3:5], 16) << 8) | int(hex6[1:3], 16)

            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            for attr, hexv in ((35, BG), (36, INK), (34, BG)):
                val = ctypes.c_uint(colorref(hexv))
                dwm(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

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

    def _marquee_off(self):
        if self._marquee:
            self._marquee = False
            self.bar.stop()
            self.bar.configure(mode="determinate")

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
                self._q.put(("error", "后台任务意外结束（客户端可能在重启）。请重新点一次生成。"))
            sec = time.time() - self._t_start
            if sec >= 3:
                if self._marquee:
                    self.pct.configure(text=f"已等 {sec:.0f}s")
                else:
                    self.pct.configure(text=f"{getattr(self, '_pct', 0)}% · 已等 {sec:.0f}s")
        self.after(500, self._tick)

    # ---------------- 动作 ----------------
    def _start(self):
        if self._busy:
            return
        riot_id = self._riot_id()
        if not riot_id:
            messagebox.showwarning("还差一步", f"请先填 ID，格式：名字#编号\n例如 {PLACEHOLDER}")
            return
        if "#" not in riot_id.replace("＃", "#"):
            messagebox.showwarning("格式不对", f"要带上编号，例如 {PLACEHOLDER}")
            return
        if not self._check_client() and not self.auto and not R.load_token():
            messagebox.showerror("没有检测到客户端",
                                 "请先打开英雄联盟客户端（WeGame）并登录一次。\n"
                                 "（登录一次之后，不关客户端也能查一阵；凭证过期后可再开一次）")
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
                                 log=lambda s: None, progress=prog)
            self._q.put(("done", out))
        except BaseException as e:              # noqa: BLE001
            # 必须是 BaseException：SystemExit 等不属于 Exception，
            # 漏掉的话线程会静默死掉，界面永远停在「生成中」。
            # 写一份详细日志，用户反馈时直接发这个文件就够了
            log_path = ""
            try:
                logf = CACHE.parent / "error.log"
                logf.parent.mkdir(parents=True, exist_ok=True)
                with open(logf, "a", encoding="utf-8") as fh:
                    fh.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
                    fh.write(f"ID: {riot_id}\n")
                    fh.write(f"{type(e).__name__}: {e}\n")
                    fh.write(traceback.format_exc())
                log_path = str(logf)
                self._log_path = log_path
            except Exception:
                self._log_path = ""
            msg = str(e).strip() or f"{type(e).__name__}（已记录到日志）"
            self._q.put(("error", msg))

    def _finish(self, ok: bool, payload):
        self._busy = False
        self._marquee_off()
        self.btn.configure(state="normal", text="生成报告", bg=BLUE)
        if ok:
            self._last_dir = Path(payload)
            self.bar["value"] = 100
            self.pct.configure(text="100%")
            self.stage.configure(text=f"完成 · 用时 {time.time() - self._t_start:.0f} 秒")
        else:
            self.bar["value"] = 0
            self.pct.configure(text="")
            self.stage.configure(text="生成失败")

        if self.auto:
            try:
                with open(BASE / "autogui.log", "a", encoding="utf-8") as fh:
                    fh.write(("OK " if ok else "ERR ") + str(payload) + "\n")
            except OSError:
                pass
            self.after(200, self.destroy)
            return

        if ok:
            if messagebox.askyesno("生成成功",
                                   f"报告已生成到：\n\n{self._last_dir}\n\n现在打开文件夹？",
                                   parent=self):
                self._open_out()
        else:
            messagebox.showerror(
                "生成失败",
                f"{payload}\n\n"
                "其他常见原因：\n"
                "· 这个 ID 近期没打过海斗\n"
                "· 网络连不上（可以去官网或看下代理）\n"
                + (f"\n详细日志：{self._log_path}\n反馈时把这个文件发给我就行。"
                   if getattr(self, "_log_path", "") else ""),
                parent=self)

    def _open_out(self):
        target = self._last_dir or OUT
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(target)                # noqa: S606
        except Exception:
            messagebox.showinfo("输出目录", str(target))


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
            from tkinter import messagebox as _mb
            _r = _tk.Tk()
            _r.withdraw()
            tip = "程序已经在运行了（可能在后台，看看任务栏）。"
            if single_instance.denied:
                tip = "已经有一个以管理员身份运行的程序了。\n先用那个，或者把它关掉再开这个。"
            _mb.showinfo("海斗年度报告", tip)
            _r.destroy()
        except Exception:
            pass
        sys.exit(0)

    App().mainloop()
