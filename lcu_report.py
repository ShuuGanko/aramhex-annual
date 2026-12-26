"""海斗年度总结：从本地客户端拿战绩 → 聚合 → 出图。

数据通道两条：
  sgp（默认）  走 SGP 战绩服务，全量历史、可分页，字段扁平齐全（含 playerAugment1..6）
  lcu（备用）  走客户端本地缓存，只有最近 30 局左右，接口简单但基本不够用

SGP 的用法（参考 LeagueAkari 的实装）：
  1. 本地客户端 /entitlements/v1/token 拿 accessToken
  2. GET {sgp}/match-history-query/v1/products/lol/player/{puuid}/SUMMARY?startIndex=&count=
     Header: Authorization: Bearer <accessToken>
  3. metadata.tags 里带 q_2400 = 海克斯大乱斗，metadata.match_id = HN10_<gameId>
  4. 单局 json.participants 是扁平结构，不需要再请求 DETAILS

用法：
    python lcu_report.py probe                 # 探通道、看能拿到多少局
    python lcu_report.py build                 # 全量聚合 + 出图
    python lcu_report.py build --days 365      # 只要最近一年
    python lcu_report.py build --source lcu    # 退到客户端缓存（约 31 局）
"""

from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

from branding import BRAND

HERE = Path(__file__).resolve().parent
CST = timezone(timedelta(hours=8))

# 海斗（海克斯大乱斗）：客户端 gameMode=KIWI、queueId=2400、SGP tag=q_2400
KIWI_MODES = {"KIWI"}
KIWI_QUEUES = {2400}
ARAM_QUEUES = {450, 72}
# SGP 的活动窗口：只返回最近 1000 局（start=900 有、1000 就是 0，实测 16.24）
SGP_WINDOW = 1000
# 缓存目录（GUI 会把它指到程序旁边的 .cache）
CACHE_DIR: Path | None = None
# 进度输出：GUI/打包后没有控制台，print 会抛 OSError，统一走这里
LOG = None


def _log(msg: str) -> None:
    try:
        (LOG or print)(msg)
    except (OSError, ValueError, AttributeError):
        pass          # 没有控制台就算了，不能因为打日志把整个流程弄挂

SGP_SERVERS = [
    "https://hn10-k8s-sgp.lol.qq.com:21019",
    "https://hn1-k8s-sgp.lol.qq.com:21019",
    "https://tj100-sgp.lol.qq.com:21019",
    "https://tj101-sgp.lol.qq.com:21019",
    "https://nj100-sgp.lol.qq.com:21019",
    "https://gz100-sgp.lol.qq.com:21019",
    "https://cq100-sgp.lol.qq.com:21019",
]

LOCKFILE_CANDIDATES = [
    r"C:\Riot Games\League of Legends\lockfile",
    r"D:\Riot Games\League of Legends\lockfile",
    r"E:\Riot Games\League of Legends\lockfile",
    r"F:\Riot Games\League of Legends\lockfile",
    r"G:\Riot Games\League of Legends\lockfile",
    r"C:\Program Files\Riot Games\League of Legends\lockfile",
    r"C:\Program Files (x86)\Riot Games\League of Legends\lockfile",
    r"C:\WeGameApps\英雄联盟\LeagueClient\lockfile",
    r"D:\WeGameApps\英雄联盟\LeagueClient\lockfile",
    r"E:\WeGameApps\英雄联盟\LeagueClient\lockfile",
    r"F:\WeGameApps\英雄联盟\LeagueClient\lockfile",
    r"G:\WeGameApps\英雄联盟\LeagueClient\lockfile",
]
# 装在别处可以用环境变量指定：set LCU_LOCKFILE=D:\LOL\LeagueClient\lockfile


class LcuError(RuntimeError):
    """连不上客户端 / 拿不到数据。GUI 和命令行都当普通错误处理。

    code：错误码（E01~E99）。用户只要报「E12」，就知道是哪个分支。
    """

    def __init__(self, message: str = "", code: str = "E99"):
        super().__init__(message)
        self.code = code


def _verr(code: str, message: str) -> ValueError:
    """带错误码的 ValueError（值不对、ID 查不到这类）。"""
    e = ValueError(message)
    e.code = code
    return e


def env_summary() -> str:
    """诊断用的一行环境信息：系统 / 代理 / 客户端 / 凭证。"""
    parts = []
    try:
        v = sys.getwindowsversion()
        parts.append(f"Win{v.major}.{v.build}")
    except Exception:
        pass
    try:
        px = urllib.request.getproxies()
        parts.append("代理 开" if px.get("http") or px.get("https") else "代理 无")
    except Exception:
        pass
    try:
        parts.append("客户端 " + ("开" if client_running() else "关"))
        parts.append("凭证 " + ("有效" if token_seconds_left() > 0 else "无"))
    except Exception:
        pass
    return " · ".join(parts)


# ---------------------------------------------------------------- LCU

class Lcu:
    def __init__(self, port: str, token: str, pid: str = "?"):
        self.pid, self.port, self.token = pid, str(port), token
        self.base = f"https://127.0.0.1:{self.port}"
        self.auth = base64.b64encode(f"riot:{self.token}".encode()).decode()
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE
        # 本机回环**绝对不能被代理接管**：挂了加速器/VPN 的人系统代理一开，
        # urlopen 会把 127.0.0.1 也送去代理，然后一直超时。
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=self.ctx))

    @classmethod
    def from_lockfile(cls, path: Path) -> "Lcu":
        parts = path.read_text(encoding="utf-8", errors="replace").strip().split(":")
        if len(parts) < 5:
            raise ValueError(f"lockfile 内容不对：{path}")
        return cls(parts[2], parts[3], parts[1])

    @classmethod
    def from_process(cls) -> "Lcu":
        """从 LeagueClientUx.exe 的启动参数里取端口和 token。

        优先用 psutil：直接读进程内存，毫秒级，**打包成 exe 后行为一致**。
        以前只用 PowerShell，源码能跑、PyInstaller 包里却拿不到输出
        （子进程环境不同），导致用户那边一直卡在「正在连接客户端」。
        """
        # ---- 1) psutil（首选）----
        try:
            import psutil
            for p in psutil.process_iter(["name"]):
                try:
                    name = (p.info.get("name") or "").lower()
                    if name != "leagueclientux.exe":
                        continue
                    cmd = " ".join(p.cmdline())
                except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                    continue
                port = re.search(r"--app-port=(\d+)", cmd)
                token = re.search(r"--remoting-auth-token=([\w-]+)", cmd)
                pid = re.search(r"--app-pid=(\d+)", cmd)
                if port and token:
                    return cls(port.group(1), token.group(1),
                               pid.group(1) if pid else str(p.pid))
        except Exception:
            pass          # 没装 psutil 或系统异常，继续用下面的兜底

        # ---- 2) PowerShell（兜底）----
        import subprocess
        scripts = (
            "$p=Get-Process LeagueClientUx -ErrorAction SilentlyContinue | Select-Object -First 1;"
            "if($p){$p.CommandLine}",
            "Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\" | "
            "Select-Object -First 1 -ExpandProperty CommandLine",
            "(Get-WmiObject Win32_Process -Filter \"Name='LeagueClientUx.exe'\").CommandLine",
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for script in scripts:
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    timeout=8, creationflags=flags)
                out = (proc.stdout or b"").decode("utf-8", "replace")
            except Exception:
                continue
            port = re.search(r"--app-port=(\d+)", out)
            token = re.search(r"--remoting-auth-token=([\w-]+)", out)
            pid = re.search(r"--app-pid=(\d+)", out)
            if port and token:
                return cls(port.group(1), token.group(1), pid.group(1) if pid else "?")
        raise ValueError("读不到客户端端口（客户端可能还在启动中）")


    def get(self, path: str, timeout: float = 25):
        req = urllib.request.Request(self.base + path, headers={
            "Authorization": f"Basic {self.auth}", "Accept": "application/json"})
        with self._opener.open(req, timeout=timeout) as r:
            body = r.read()
        return json.loads(body) if body else None


def client_running() -> bool:
    """客户端在不在跑（不靠子进程，1 毫秒内返回）。"""
    try:
        import ctypes
        from ctypes import wintypes

        class PE32(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                        ("szExeFile", ctypes.c_char * 260)]

        k = ctypes.windll.kernel32
        snap = k.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == -1:
            return False
        ent = PE32()
        ent.dwSize = ctypes.sizeof(PE32)
        ok = k.Process32First(snap, ctypes.byref(ent))
        while ok:
            if ent.szExeFile.decode("mbcs", "ignore").lower() == "leagueclientux.exe":
                k.CloseHandle(snap)
                return True
            ok = k.Process32Next(snap, ctypes.byref(ent))
        k.CloseHandle(snap)
    except Exception:
        pass
    return False


_LCU: "Lcu | None" = None


def _cache_file() -> Path:
    return (Path(CACHE_DIR) if CACHE_DIR else HERE / "out") / "lcu.json"


def _cred_dir() -> Path:
    d = Path(CACHE_DIR) if CACHE_DIR else HERE / "out"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 凭证缓存
# 客户端开着时把 entitlements token 存下来（JWT，带 exp）。
# 客户端关掉后，在 token 过期前还能拿它直接请求 SGP。

def _token_file() -> Path:
    return _cred_dir() / "sgp-token.json"


def _alias_file() -> Path:
    return _cred_dir() / "alias-cache.json"


def _jwt_exp(tok: str) -> int:
    """读 JWT 里的 exp（过期时间，秒）。解不开就当 0（不可用）。"""
    try:
        payload = tok.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return int(json.loads(base64.urlsafe_b64decode(payload)).get("exp") or 0)
    except Exception:
        return 0


def save_token(tok: str) -> None:
    try:
        _token_file().write_text(json.dumps({"token": tok, "exp": _jwt_exp(tok)}), encoding="utf-8")
    except OSError:
        pass


def load_token() -> str | None:
    """缓存里还有效的 entitlements token；没有/过期返回 None。"""
    try:
        d = json.loads(_token_file().read_text(encoding="utf-8"))
        if d.get("exp", 0) > time.time() + 60:
            return d["token"]
    except Exception:
        pass
    return None


def token_seconds_left() -> int:
    """缓存的 token 还能用多久（秒）；没有就返回 0。"""
    try:
        d = json.loads(_token_file().read_text(encoding="utf-8"))
        return max(0, int(d.get("exp", 0) - time.time()))
    except Exception:
        return 0


def _load_aliases() -> dict:
    try:
        return json.loads(_alias_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_alias(key: str, who: dict) -> None:
    try:
        d = _load_aliases()
        d[key.lower()] = who
        _alias_file().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def entitlements_token(lcu: "Lcu | None") -> str:
    """拿 SGP 用的 accessToken：客户端开着就现拿并存起来；没开就用缓存的。"""
    if lcu is not None:
        try:
            tok = (lcu.get("/entitlements/v1/token") or {}).get("accessToken") or ""
            if tok:
                save_token(tok)
                return tok
        except Exception:
            pass
    tok = load_token()
    if tok:
        return tok
    raise LcuError(
        "没有可用的登录凭证。\n"
        "请先打开英雄联盟客户端（WeGame）并登录一次（之后关掉客户端也能再查一阵）。",
        code="E08")


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    except Exception:
        return False


def _read_cached_lcu() -> "Lcu | None":
    """上次用过的端口/令牌。先看进程还在不在，挂了就直接报错、不去白等 3 秒。"""
    f = _cache_file()
    if not f.is_file():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("pid") and d["pid"] != "?" and not _pid_alive(d["pid"]):
            return None                    # 客户端重开过了，端口肯定变了
        lcu = Lcu(d["port"], d["token"], d.get("pid", "?"))
        lcu.get("/lol-summoner/v1/current-summoner", timeout=3)
        return lcu
    except Exception:
        return None


def _write_cached_lcu(lcu: "Lcu") -> None:
    try:
        f = _cache_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"port": lcu.port, "token": lcu.token, "pid": lcu.pid}),
                     encoding="utf-8")
    except OSError:
        pass


def connect(explicit: str | None = None) -> Lcu:
    """连客户端；成功后缓存，避免每次 build 重复去找端口。"""
    global _LCU
    if explicit is None and _LCU is not None:
        try:
            _LCU.get("/lol-summoner/v1/current-summoner", timeout=5)
            return _LCU
        except Exception:
            _LCU = None          # 客户端重开了，重新找
    if explicit is None:
        cached = _read_cached_lcu()
        if cached is not None:
            _LCU = cached
            return cached
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("LCU_LOCKFILE"):
        candidates.append(os.environ["LCU_LOCKFILE"])
    candidates += LOCKFILE_CANDIDATES
    for c in candidates:
        try:
            p = Path(c)
            if p.is_file() and p.stat().st_size > 10:
                lcu = Lcu.from_lockfile(p)
                _LCU = lcu
                _write_cached_lcu(lcu)
                return lcu
        except (OSError, ValueError):
            continue
    try:
        lcu = Lcu.from_process()
        _LCU = lcu
        _write_cached_lcu(lcu)
        return lcu
    except ValueError as e:
        raise LcuError(
            "没找到正在运行的英雄联盟客户端。\n"
            "请先打开 WeGame 并登录，等客户端完全启动（看到大厅界面）后再试。",
            code="E04") from e


def current_summoner(lcu: Lcu) -> dict:
    s = lcu.get("/lol-summoner/v1/current-summoner") or {}
    return {"game_name": s.get("gameName") or s.get("displayName") or "",
            "tag": s.get("tagLine") or "", "puuid": s.get("puuid") or "",
            "level": s.get("summonerLevel"), "icon": s.get("profileIconId")}


# 从游戏里复制名字时经常带这些看不见的字符：零宽空格、方向控制符、BOM……
# 不处理的话，名字会带着脏字符显示在报告上，或者直接查不到。
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad]")


def normalize_riot_id(raw: str) -> str:
    """把用户粘贴进来的 ID 洗干净。

    - 去掉零宽字符 / 方向控制符 / BOM（从游戏里复制带来的）
    - 全角＃、全角数字转半角（中文输入法常见）
    - `#` 两边空格去掉
    """
    s = _INVISIBLE.sub("", raw or "")
    s = s.replace("＃", "#").replace("\u3000", " ")
    # 全角数字/字母 → 半角
    s = "".join(chr(ord(c) - 0xFEE0) if "\uff01" <= c <= "\uff5e" else c for c in s)
    return re.sub(r"\s*#\s*", "#", s).strip()


def resolve_riot_id(lcu: "Lcu | None", riot_id: str) -> dict:
    """「名字#编号」→ {game_name, tag, puuid}。

    客户端开着：走客户端的 alias/lookup，查到后把 puuid 存进缓存。
    客户端关着：只能查之前查过的 ID（用缓存里的映射）。
    """
    s = normalize_riot_id(riot_id)
    name, sep, tag = s.rpartition("#")
    if not sep or not name.strip() or not tag.strip():
        raise _verr("E02", "请填「名字#编号」，例如：秋雨雁行#32682")
    key = f"{name.strip()}#{tag.strip()}"

    if lcu is None:
        cached = _load_aliases().get(key.lower())
        if cached and cached.get("puuid"):
            return dict(cached)
        raise _verr("E05",
                     f"客户端没开，查不了新 ID：{name}#{tag}\n"
                     "之前查过的 ID 可以直接查；新 ID 要先开一次客户端。")

    q = urllib.parse.urlencode({"gameName": name.strip(), "tagLine": tag.strip()})
    try:
        d = lcu.get(f"/lol-summoner/v1/alias/lookup?{q}") or {}
    except Exception as e:
        # 这里失败不一定是 ID 错：更可能是连不上客户端（如开了代理/加速器时本机会被带偏）
        raise _verr("E06",
                     f"跟客户端通信失败，没法核对这个 ID：{name}#{tag}\n"
                     f"（{e}）\n"
                     "等几秒 / 重启客户端再试；开了加速器或代理就先关掉。") from e
    if not d.get("puuid"):
        raise _verr("E07", f"查不到这个 ID：{name}#{tag}")
    who = {"game_name": _INVISIBLE.sub("", d.get("gameName") or name.strip()).strip(),
           "tag": (d.get("tagLine") or tag.strip()).strip(),
           "puuid": d["puuid"], "level": d.get("summonerLevel"), "icon": d.get("profileIconId")}
    _save_alias(key, who)
    return who


# ---------------------------------------------------------------- SGP

def _sgp_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


# SGP 请求的两种走法：直连 / 走系统代理。
# 香港、海外的玩家为了进国服常常开着加速器，它们会把系统代理指到本机某个端口；
# 直连 lol.qq.com 过不去，走那个代理却能通。所以两种都试，谁先通用谁。
_SGP_OPENERS: dict[str, urllib.request.OpenerDirector] = {}
_SGP_MODE: str = ""          # "" 未定 / "direct" / "proxy"


def _sgp_opener(kind: str):
    op = _SGP_OPENERS.get(kind)
    if op is None:
        handlers = [urllib.request.HTTPSHandler(context=_sgp_ctx())]
        if kind == "direct":
            handlers.insert(0, urllib.request.ProxyHandler({}))
        op = urllib.request.build_opener(*handlers)
        _SGP_OPENERS[kind] = op
    return op


def _sgp_open(req: urllib.request.Request, timeout: float = 8):
    """发 SGP 请求。先直连；直连网络失败且系统里设了代理，就换代理再试一次。

    上一次哪种方式成功了就记住，后面不再白试验失败的那条。
    HTTPError（401/429/504 这些）说明网络是通的，不换代理，直接给调用方处理。
    """
    global _SGP_MODE
    if _SGP_MODE != "proxy":
        try:
            r = _sgp_opener("direct").open(req, timeout=timeout)
            _SGP_MODE = "direct"
            return r
        except urllib.error.HTTPError:
            raise
        except Exception:
            if _SGP_MODE == "direct" or not urllib.request.getproxies():
                raise
    r = _sgp_opener("proxy").open(req, timeout=timeout)
    _SGP_MODE = "proxy"
    return r


def sgp_probe(lcu: "Lcu | None", puuid: str, on_try=None) -> tuple[str, str]:
    """返回 (可用的 SGP 地址, accessToken)。

    注意：这里只用来验证 token 可用。**选节点不能只看状态码** ——
    所有节点对任何 puuid 都返回 200，但不是本大区的节点 games 是空的。
    真正找节点用 sgp_find_base()。
    lcu 可以是 None（客户端没开）——那时用缓存的 token。
    """
    token = entitlements_token(lcu)
    last = ""
    for i, base in enumerate(SGP_SERVERS, 1):
        if on_try:
            try:
                on_try(i, len(SGP_SERVERS))
            except Exception:
                pass
        url = f"{base}/match-history-query/v1/products/lol/player/{puuid}/SUMMARY?startIndex=0&count=1"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                                   "Accept": "application/json"})
        try:
            with _sgp_open(req, timeout=8) as r:
                if r.status == 200:
                    return base, token
        except urllib.error.HTTPError as e:
            last = f"{base} → HTTP {e.code}"
        except Exception as e:
            last = f"{base} → {type(e).__name__}"
    raise LcuError(
        f"连不上国服的战绩服务器（{last}）。\n"
        "检查一下网络；开着加速器 / 代理的话换个模式或先关掉再试。",
        code="E09")


def sgp_find_base(token: str, puuid: str, on_try=None) -> str:
    """找出**真正有这个玩家数据**的节点（SGP 按大区分区存储）。

    所有节点对任何 puuid 都回 200，但非本区的节点 games 是空数组。
    所以必须看 games 长度 —— 以前只看状态码，跨区玩家（如广州区用户被 hn10 接走）
    就永远显示「没有海斗记录」。
    """
    fallback = ""
    for i, base in enumerate(SGP_SERVERS, 1):
        host = base.split("//")[1].split(":")[0]
        if on_try:
            try:
                on_try(i, len(SGP_SERVERS))
            except Exception:
                pass
        url = f"{base}/match-history-query/v1/products/lol/player/{puuid}/SUMMARY?startIndex=0&count=5"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                                   "Accept": "application/json"})
        try:
            with _sgp_open(req, timeout=8) as r:
                if r.status != 200:
                    _log(f"找大区 {host}：HTTP {r.status}")
                    continue
                games = (json.loads(r.read() or b"{}") or {}).get("games") or []
                if games:
                    _log(f"数据在 {host}（{len(games)} 局）")
                    return base
                _log(f"找大区 {host}：空")
                fallback = fallback or base
        except Exception as e:
            _log(f"找大区 {host}：{type(e).__name__}")
            continue
    _log("7 个节点都没查到战绩 —— 这个账号的数据可能不在我们知道的节点上")
    return fallback


def sgp_page(base: str, token: str, puuid: str, start: int, count: int = 100) -> list[dict]:
    url = (f"{base}/match-history-query/v1/products/lol/player/{puuid}/SUMMARY"
           f"?startIndex={start}&count={count}")
    last = None
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                                   "Accept": "application/json"})
        try:
            with _sgp_open(req, timeout=30) as r:
                return (json.loads(r.read() or b"{}") or {}).get("games") or []
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(1.2 * (attempt + 1))     # 限流：退一步再试
        except (urllib.error.URLError, OSError) as e:
            # 断网 / 代理 / DNS 故障：这一页直接失败，由调用方决定怎么办
            raise LcuError(
                "连不上战绩服务器。\n"
                "检查网络；开着加速器 / 代理的话换个模式再试。",
                code="E10") from e
    raise LcuError(f"战绩服务器一直不响应（{last}），过几分钟再跑", code="E11")


def _to_detail(game: dict) -> dict:
    """SGP 的单局转成和 LCU 详情同形的结构，后面的聚合逻辑两边共用。"""
    j = game.get("json") or {}
    parts = []
    for p in (j.get("participants") or []):
        st = {k: p.get(k) for k in (
            "win", "kills", "deaths", "assists", "pentaKills", "quadraKills",
            "tripleKills", "doubleKills", "largestKillingSpree",
            "totalDamageDealtToChampions", "totalDamageTaken", "totalHeal",
            "goldEarned",
            "magicDamageDealtToChampions", "physicalDamageDealtToChampions",
            "totalTimeCrowdControlDealt", "longestTimeSpentLiving",
            "playerAugment1", "playerAugment2", "playerAugment3",
            "playerAugment4", "playerAugment5", "playerAugment6")}
        for i in range(7):
            st[f"item{i}"] = p.get(f"item{i}")
        game_name = p.get("riotIdGameName") or p.get("summonerName") or ""
        tag = p.get("riotIdTagline") or ""
        parts.append({"participantId": p.get("participantId"), "puuid": p.get("puuid"),
                      "championId": p.get("championId"), "teamId": p.get("teamId"),
                      "championName": p.get("championName"),
                      "spell1Id": p.get("spell1Id"), "spell2Id": p.get("spell2Id"),
                      "name": f"{game_name}#{tag}" if tag else game_name,
                      "stats": st})
    return {"gameCreation": j.get("gameCreation"), "gameDuration": j.get("gameDuration"),
            "gameMode": j.get("gameMode"), "queueId": j.get("queueId"), "participants": parts}


def is_kiwi_game(game: dict) -> bool:
    tags = ((game.get("metadata") or {}).get("tags")) or []
    if "q_2400" in tags:
        return True
    j = game.get("json") or {}
    return str(j.get("gameMode") or "").upper() in KIWI_MODES or j.get("queueId") in KIWI_QUEUES


def fetch_sgp(lcu: Lcu, puuid: str, *, days: int | None, max_games: int,
              refresh: bool = False, on_progress=None, on_stage=None) -> tuple[list[dict], str, int]:
    def stage(msg: str) -> None:
        """阶段提示：日志 + 界面。卡住时用户能看到卡在哪一步。"""
        _log(msg)
        if on_stage:
            try:
                on_stage(msg)
            except Exception:
                pass

    cache = (Path(CACHE_DIR) if CACHE_DIR else HERE / "out") / f"sgp-cache-{puuid[:8]}-{days or 'all'}.json"
    if not refresh and cache.is_file():
        age = datetime.now().timestamp() - cache.stat().st_mtime
        if age < 3600:
            try:
                blob = json.loads(cache.read_text(encoding="utf-8"))
                cached = blob.get("games") or []
                if cached:
                    _log(f"用缓存：{len(cached)} 局（{age/60:.0f} 分钟前），加 --refresh 重新拉")
                    return cached, blob.get("base", ""), blob.get("scanned", 0)
                # 0 局的缓存不能信：可能是上次偶然失败（节点抽风/刚登录数据没加载完），
                # 如果直接用，接下来 1 小时每次重试都是 0 局——
                # “大号死活不行、小号却正常”很可能就是这么来的。
                _log("缓存里是 0 局（上次可能偶然失败），重新拉一次…")
            except (ValueError, KeyError):
                # 缓存写坏了（并发/断电/磁盘满）：删掉重新拉，不让用户卡在这
                _log("缓存文件损坏，重新拉…")
            try:
                cache.unlink()
            except OSError:
                pass

    stage("正在连接战绩服务器…")
    base, token = sgp_probe(lcu, puuid, on_try=lambda i, n: stage(f"连接战绩服务器 {i}/{n}…"))
    # 关键：按大区找对节点。固定用探测到的第一个节点会让跨区玩家永远是空数据。
    stage("已连上，正在查找你的大区…")
    base = sgp_find_base(token, puuid,
                         on_try=lambda i, n: stage(f"查找大区 {i}/{n}…")) or base
    _log(f"SGP：{base}")

    def crawl(cutoff: int | None) -> tuple[list[dict], int]:
        """翻页拉取。cutoff=None 时不按时间砍。"""
        out: list[dict] = []
        seen: set[str] = set()
        start = 0
        scanned = 0
        modes: dict[str, int] = {}
        while len(out) < max_games:
            page = sgp_page(base, token, puuid, start, 100)
            if not page:
                break
            older = False
            for g in page:
                scanned += 1
                j = g.get("json") or {}
                created = j.get("gameCreation") or 0
                # 记一份模式分布，万一 0 局能看出“他到底在玩什么”
                key = f"{j.get('gameMode')}/q{j.get('queueId')}"
                modes[key] = modes.get(key, 0) + 1
                if cutoff and created and created < cutoff:
                    older = True
                    continue
                if not is_kiwi_game(g):
                    continue
                mid = (g.get("metadata") or {}).get("match_id") or j.get("gameId")
                if mid in seen:
                    continue
                seen.add(mid)
                out.append(g)
            _log(f"扫到 {scanned} 局，收下海斗 {len(out)} 局…")
            if on_progress:
                try:
                    on_progress(scanned)
                except Exception:
                    pass
            if older or len(page) < 100:
                break
            start += 100
            time.sleep(0.2)
        if not out and modes:
            top = sorted(modes.items(), key=lambda kv: -kv[1])[:6]
            _log("没扫到海斗，这人的模式分布：" + "，".join(f"{k} {v}局" for k, v in top))
        return out, scanned

    # 先按天数拉；一局都没有就放宽到不限时间再试一次。
    # 用户可能有段时间没打，或者天数限制把唯一的几局海斗砍掉了。
    out, total_scanned = crawl((datetime.now(CST) - timedelta(days=days)).timestamp() * 1000 if days else None)
    if not out and days:
        _log(f"最近 {days} 天没扫到海斗，放宽到全部 {SGP_WINDOW} 局再试…")
        out, total_scanned = crawl(None)

    if not out:
        # 一局都没扫到：不写缓存（并把旧的 0 局缓存清掉）。
        # 不然下次重试还读回这个 0，变成「怎么试都不行」。
        _log("这次一局都没扫到，不写缓存（下次会重新向服务器要）")
        try:
            cache.unlink()
        except OSError:
            pass
        return out, base, total_scanned

    cache.parent.mkdir(parents=True, exist_ok=True)
    # 原子写入：先写 .tmp 再替换，避免并发/中途退出留下半个文件
    tmp = cache.with_name(cache.name + f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps({"base": base, "scanned": total_scanned, "games": out,
                                   "window": SGP_WINDOW}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cache)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        _log("缓存写不进去（磁盘满或没权限），本次结果照常用")
    return out, base, total_scanned


# ---------------------------------------------------------------- LCU 备用

def list_games(lcu: Lcu, limit: int) -> list[dict]:
    out: list[dict] = []
    beg = 0
    while len(out) < limit:
        page = lcu.get(f"/lol-match-history/v1/products/lol/current-summoner/matches"
                       f"?begIndex={beg}&endIndex={min(beg + 100, limit)}") or {}
        games = ((page.get("games") or {}).get("games")) or []
        if not games:
            break
        out += games
        beg += 100
    return out


def fetch_lcu(lcu: Lcu, limit: int) -> tuple[list[dict], int]:
    games, seen, uniq = list_games(lcu, limit), set(), []
    for g in games:
        gid = g.get("gameId")
        if gid in seen:
            continue
        seen.add(gid)
        uniq.append(g)
    details = []
    for g in uniq:
        if not (str(g.get("gameMode") or "").upper() in KIWI_MODES or g.get("queueId") in KIWI_QUEUES):
            continue
        try:
            d = lcu.get(f"/lol-match-history/v1/games/{g.get('gameId')}")
        except Exception:
            continue
        if d:
            details.append(d)
    return details, len(uniq)


# ---------------------------------------------------------------- 聚合

def _me(detail: dict, puuid: str) -> dict | None:
    ident = None
    for row in (detail.get("participantIdentities") or []):
        if (row.get("player") or {}).get("puuid") == puuid:
            ident = row.get("participantId")
            break
    if ident is not None:
        for p in (detail.get("participants") or []):
            if p.get("participantId") == ident:
                return p
    for p in (detail.get("participants") or []):
        if (p.get("puuid") or (p.get("player") or {}).get("puuid")) == puuid:
            return p
    return None


def _augments(me: dict) -> list[int]:
    out: list[int] = []
    for holder in (me, me.get("stats") or {}):
        for key, value in holder.items():
            if re.fullmatch(r"playerAugment[1-6]", key or "") and value:
                try:
                    out.append(int(value))
                except (TypeError, ValueError):
                    pass
        if out:
            break
    return [a for a in out if a > 0]


def _dtype(st: dict) -> str:
    magic = int(st.get("magicDamageDealtToChampions") or 0)
    phys = int(st.get("physicalDamageDealtToChampions") or 0)
    return "AP" if magic > phys * 1.3 else "AD" if phys > magic * 1.3 else "混合"


# 本命英雄的候选门槛：至少总对局的 2%，但不少于 8 局。
# 8 局只占 1000 局的 0.8%，会让「10 局 9 胜」的小样本盖过「35 局 22 胜」
# 的老朋友；改成比例门槛后，打得少的人门槛会自动降下来。
MAIN_HERO_MIN_RATIO = 0.02
MAIN_HERO_MIN_GAMES = 8


def main_hero_min(total_games: int) -> int:
    """本命候选的最小局数。"""
    return max(MAIN_HERO_MIN_GAMES, round(total_games * MAIN_HERO_MIN_RATIO))


def _pick_main_hero(by_hero: dict, total_games: int = 0,
                    own_win_rate: float = 0.5) -> str | None:
    """本命英雄：局数和胜率都要看。

    评分 = 局数 ×（该英雄胜率 − 你自己整体胜率）
         = 「这个英雄比你的平均水平多赢了几场」。

    不能只看胜率 —— 10 局 90% 会打赢 35 局 63%；也不能只看局数 ——
    35 局 40% 当本命会被页面上的「比你整体低 X 个点」打脸。
    所以两者相乘，再配一道比例门槛（见 main_hero_min）。
    """
    if not by_hero:
        return None
    cands = {h: rs for h, rs in by_hero.items() if len(rs) >= main_hero_min(total_games)}
    if not cands:          # 局太少（候选都不过门槛）：退一步，只从玩得最多的那一档里挑
        top = max(len(rs) for rs in by_hero.values())
        cands = {h: rs for h, rs in by_hero.items() if len(rs) == top}

    def score(item):
        _h, rs = item
        wr = sum(r["win"] for r in rs) / len(rs)
        return len(rs) * (wr - own_win_rate)

    return max(cands.items(), key=score)[0]


def aggregate(details: list[dict], puuid: str) -> dict:
    rows = []
    ratios = defaultdict(list)
    partners: dict[str, dict] = {}
    # 先扫一遭：每个英雄大家普遍走 AP 还是 AD（用这 1000 局的众数当基准）
    base_votes: dict[str, Counter] = defaultdict(Counter)
    for d in details:
        for p in (d.get("participants") or []):
            if p.get("championId"):
                base_votes[str(p["championId"])][_dtype(p.get("stats") or {})] += 1
    baseline = {h: c.most_common(1)[0][0] for h, c in base_votes.items() if c}
    mates: list[dict] = []

    for d in details:
        me = _me(d, puuid)
        if not me:
            continue
        st = me.get("stats") or {}
        others = [o for o in ((p.get("stats") or {}) for p in (d.get("participants") or [])) if o]
        for key, name in (("totalDamageDealtToChampions", "damage_vs_lobby"),
                          ("deaths", "deaths_vs_lobby"),
                          ("totalDamageTaken", "damage_taken_vs_lobby"),
                          ("totalHeal", "healing_vs_lobby")):
            mine, avg = st.get(key) or 0, None
            if others:
                avg = sum((o.get(key) or 0) for o in others) / len(others)
            if avg:
                ratios[name].append(mine / avg - 1)
        # 开黑搭子：同队的玩家，按 同局数 累计
        my_team = me.get("teamId")
        won = bool(st.get("win"))

        # 参团：和同队其他人比 (击杀 + 助攻)，之前漏了这项导致「团战发动机」永远选不出来
        team = [p for p in (d.get("participants") or []) if p.get("teamId") == my_team]
        my_ka = (st.get("kills") or 0) + (st.get("assists") or 0)
        others_ka = [((p.get("stats") or {}).get("kills") or 0)
                     + ((p.get("stats") or {}).get("assists") or 0)
                     for p in team if p.get("puuid") != puuid]
        if others_ka:
            avg_ka = sum(others_ka) / len(others_ka)
            if avg_ka:
                ratios["kill_participation_vs_lobby"].append(my_ka / avg_ka - 1)

        mates_here = []
        for p in (d.get("participants") or []):
            pid = p.get("puuid")
            if not pid or pid == puuid or p.get("teamId") != my_team:
                continue
            mates_here.append(pid)
            row = partners.setdefault(pid, {"name": p.get("name") or "", "games": 0, "wins": 0,
                                            "champions": Counter()})
            row["games"] += 1
            row["wins"] += int(won)
            if p.get("championId"):
                row["champions"][str(p["championId"])] += 1
        magic = int(st.get("magicDamageDealtToChampions") or 0)
        phys = int(st.get("physicalDamageDealtToChampions") or 0)
        dtype = _dtype(st)
        # 伤害占比（全队）与伤转率（伤害 / 金币）
        my_dmg = int(st.get("totalDamageDealtToChampions") or 0)
        team_dmg = sum(int((p.get("stats") or {}).get("totalDamageDealtToChampions") or 0)
                       for p in (d.get("participants") or []) if p.get("teamId") == my_team)
        share = (my_dmg / team_dmg) if team_dmg else None
        gold = int(st.get("goldEarned") or 0)
        turnover = (my_dmg / gold) if gold else None
        # 队友奇葩出装：同队、流派跟「这个英雄普遍打法」不符，或几乎没出装备
        for p in (d.get("participants") or []):
            if p is me or p.get("puuid") == puuid or p.get("teamId") != my_team:
                continue
            ps = p.get("stats") or {}
            hid = str(p.get("championId") or "")
            if not hid:
                continue
            pd = _dtype(ps)
            own = len([i for i in (int(ps.get(f"item{i}") or 0) for i in range(7)) if i])
            base = baseline.get(hid)
            off = base in ("AP", "AD") and pd in ("AP", "AD") and pd != base
            if off or own <= 1:
                mates.append({"hero": hid, "dtype": pd, "base": base, "items": own,
                              "kind": "offtype" if off else "naked",
                              "win": bool(ps.get("win")), "name": p.get("name") or ""})
        rows.append({
            "at": datetime.fromtimestamp((d.get("gameCreation") or 0) / 1000, CST),
            "win": won,
            "duration": int(d.get("gameDuration") or st.get("timePlayed") or 0),
            "kills": int(st.get("kills") or 0),
            "deaths": int(st.get("deaths") or 0),
            "assists": int(st.get("assists") or 0),
            "penta": int(st.get("pentaKills") or 0),
            "quadra": int(st.get("quadraKills") or 0),
            "champion": str(me.get("championId") or ""),
            "damage": int(st.get("totalDamageDealtToChampions") or 0),
            "taken": int(st.get("totalDamageTaken") or 0),
            "heal": int(st.get("totalHeal") or 0),
            "magic": magic, "phys": phys, "dtype": dtype,
            "share": share, "gold": gold, "turnover": turnover,
            "spells": (me.get("spell1Id"), me.get("spell2Id")),
            "cc": int(st.get("totalTimeCrowdControlDealt") or 0),
            "life": int(st.get("longestTimeSpentLiving") or 0),
            "triple": int(st.get("tripleKills") or 0),
            "double": int(st.get("doubleKills") or 0),
            "spree": int(st.get("largestKillingSpree") or 0),
            "teammates": mates_here,
            "augments": _augments(me),
            "items": [int(st.get(f"item{i}") or 0) for i in range(7)],
        })
    rows.sort(key=lambda r: r["at"])

    # 同队遇过 3 次以上的人算熟人：那局就算开黑
    known = {k for k, v in partners.items() if v["games"] >= 3}
    for r in rows:
        r["party"] = any(t in known for t in (r.get("teammates") or []))
    party_rows = [r for r in rows if r["party"]]
    solo_rows = [r for r in rows if not r["party"]]
    n = len(rows)
    if not n:
        raise LcuError("这些对局里没有你的记录，检查账号是否匹配。", code="E14")

    wins = sum(r["win"] for r in rows)
    secs = sum(r["duration"] for r in rows)
    best = cur = 0
    best_at = None
    for r in rows:
        cur = cur + 1 if r["win"] else 0
        if cur > best:
            best, best_at = cur, r["at"]
    half = n // 2
    hero_count = Counter(r["champion"] for r in rows)
    by_hero: dict[str, list] = defaultdict(list)
    for r in rows:
        if r["champion"]:
            by_hero[r["champion"]].append(r)
    # 前 6 格才是装备；第 7 格（item6）是饰品位（赘罗小吃），不算进去
    item_count = Counter(i for r in rows for i in set(r["items"][:6]) if i)
    aug_count = Counter(a for r in rows for a in r["augments"])

    return {
        "rows": rows,
        "games": n,
        "hours": round(secs / 3600),
        "wins": wins,
        "win_rate": wins / n,
        "kda": sum(r["kills"] + r["assists"] for r in rows) / max(1, sum(r["deaths"] for r in rows)),
        "kills": round(sum(r["kills"] for r in rows) / n, 1),
        "deaths": round(sum(r["deaths"] for r in rows) / n, 1),
        "assists": round(sum(r["assists"] for r in rows) / n, 1),
        "pentakills": sum(r["penta"] for r in rows),
        "quadrakills": sum(r["quadra"] for r in rows),
        "longest_streak": best,
        "longest_streak_date": f"{best_at.month} 月 {best_at.day} 日" if best_at else "",
        "champions_used": len(hero_count),
        "first_half_win_rate": sum(r["win"] for r in rows[:half]) / max(1, half),
        "second_half_win_rate": sum(r["win"] for r in rows[half:]) / max(1, n - half),
        "late_night_games": sum(1 for r in rows if r["at"].hour < 5),
        "active_days": len({r["at"].date() for r in rows}),
        "heroes": hero_count,
        "main_hero": _pick_main_hero(by_hero, n, wins / n),
        "main_hero_min": main_hero_min(n),
        "items": item_count,
        "augments": aug_count,
        "avg_damage": round(sum(r["damage"] for r in rows) / n),
        "damage_share": (round(sum(r["share"] for r in rows if r["share"] is not None)
                               / max(1, sum(1 for r in rows if r["share"] is not None)), 4)
                         if any(r["share"] is not None for r in rows) else None),
        "turnover": (round(sum(r["damage"] for r in rows) / sum(r["gold"] for r in rows), 3)
                     if sum(r["gold"] for r in rows) else None),
        "relative": {k: round(sum(v) / len(v), 4) for k, v in ratios.items() if v},
        "baseline": baseline,
        "mates": mates,
        "party": {"games": len(party_rows), "wins": sum(r["win"] for r in party_rows),
                  "solo_games": len(solo_rows), "solo_wins": sum(r["win"] for r in solo_rows)},
        "partners": {k: {"name": v["name"], "games": v["games"], "wins": v["wins"],
                        "top_hero": (v["champions"].most_common(1)[0][0] if v["champions"] else None)}
                    for k, v in partners.items() if v["games"] >= 3},
    }


def build_card(agg: dict, who: dict, known_items: set[str] | None = None) -> dict:
    heroes, items, augs = agg["heroes"], agg["items"], agg["augments"]
    if known_items:
        with_icon = Counter({k: v for k, v in items.items() if str(k) in known_items})
        if with_icon:
            items = with_icon

    def top(counter):
        return counter.most_common(1)[0] if counter else (None, 0)

    hero_id, hero_n = agg.get("main_hero"), 0
    if hero_id:
        hero_n = heroes.get(hero_id) or heroes.get(int(hero_id)) or 0
    item_id, item_n = top(items)
    aug_id, aug_n = top(augs)
    days = [r["at"] for r in agg["rows"]]
    name, tag = who.get("game_name") or "玩家", who.get("tag") or ""

    highlights = []
    if hero_id:
        hg = [r for r in agg["rows"] if r["champion"] == hero_id]
        wr = sum(r["win"] for r in hg) / max(1, len(hg))
        highlights.append({"kind": "hero", "label": "本命", "id": hero_id,
                           "detail": f"{hero_n} 局 {wr * 100:.0f}%"})
    if item_id:
        highlights.append({"kind": "item", "label": "招牌装备", "id": str(item_id), "detail": f"{item_n} 局"})
    if aug_id:
        highlights.append({"kind": "augment", "label": "最常拿", "id": str(aug_id), "detail": f"{aug_n} 次"})

    span = f"{days[0]:%Y.%m} – {days[-1]:%Y.%m}" if days else ""
    if days and (days[0].year, days[0].month) == (days[-1].year, days[-1].month):
        span = f"{days[0]:%Y.%m}"

    return {
        "schema": 1,
        "season": {
            "label": f"{days[0].year} · 海斗专属报告" if days else "海斗专属报告",
            "range": span, "mode": "海克斯大乱斗", "brand": BRAND, "page": "",
        },
        "player": {"name": name + (f"#{tag}" if tag else ""), "archetype": None, "subtitle": None},
        "stats": {
            "games": agg["games"], "hours": agg["hours"], "win_rate": agg["win_rate"],
            "wins": agg["wins"], "kda": round(agg["kda"], 2),
            "kills": agg["kills"], "deaths": agg["deaths"], "assists": agg["assists"],
            "pentakills": agg["pentakills"], "quadrakills": agg["quadrakills"],
            "longest_streak": agg["longest_streak"],
            "longest_streak_date": agg["longest_streak_date"],
            "champions_used": agg["champions_used"],
            "first_half_win_rate": agg["first_half_win_rate"],
            "second_half_win_rate": agg["second_half_win_rate"],
            "late_night_games": agg["late_night_games"],
            "avg_damage": agg["avg_damage"],
            "damage_share": agg.get("damage_share"),
            "turnover": agg.get("turnover"),
            "party_share": round((agg.get("party") or {}).get("games", 0) / max(1, agg["games"]), 3),
            "main_hero_share": round(hero_n / max(1, agg["games"]), 3),
            "mmr": None, "tier": None, "top_percentile": None,
        },
        "relative": agg.get("relative") or {},
        "highlights": highlights,
        "tags": None,
        "meta": {"has_augments": bool(augs), "has_items": bool(items),
                 "active_days": agg.get("active_days")},
    }


# ---------------------------------------------------------------- 子命令

def render(card: dict, out: str, width: int) -> None:
    import gen
    data = gen.AramData(HERE / "data", HERE / "assets")
    img = gen.render(card, data, width / gen.W)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    print(f"成图：{out}  {img.width}×{img.height}")


def cmd_probe(args) -> int:
    lcu = connect(args.lockfile)
    print(f"客户端：pid={lcu.pid} port={lcu.port}")
    who = current_summoner(lcu)
    print(f"账号：{who['game_name']}#{who['tag']}  等级 {who['level']}")
    base, token = sgp_probe(lcu, who["puuid"])
    print(f"SGP 可用：{base}")

    n, start, seen = 0, 0, set()
    while start < 3000:
        page = sgp_page(base, token, who["puuid"], start, 100)
        if not page:
            break
        for g in page:
            if is_kiwi_game(g):
                mid = (g.get("metadata") or {}).get("match_id")
                if mid not in seen:
                    seen.add(mid)
                    n += 1
        start += 100
    print(f"SGP 可拿到海斗：{n} 局（翻了 {start} 条）")

    games = sgp_page(base, token, who["puuid"], 0, 100)
    if games:
        g = next((x for x in games if is_kiwi_game(x)), games[0])
        j = g["json"]
        me = next((p for p in j["participants"] if p.get("puuid") == who["puuid"]), None)
        print("单局标签：", (g.get("metadata") or {}).get("tags"),
              "match_id", (g.get("metadata") or {}).get("match_id"))
        if me:
            print("海克斯：", [me.get(f"playerAugment{i}") for i in range(1, 7)])
            print("关键字段：", {k: me.get(k) for k in
                            ("championId", "win", "kills", "deaths", "assists", "pentaKills",
                             "totalDamageDealtToChampions", "item0")})
    return 0


def cmd_build(args) -> int:
    lcu = connect(args.lockfile)
    who = current_summoner(lcu)
    print(f"账号：{who['game_name']}#{who['tag']}")

    if args.source == "sgp":
        games, base, scanned = fetch_sgp(lcu, who["puuid"], days=args.days, max_games=args.limit,
                                        refresh=args.refresh)
        details = [_to_detail(g) for g in games]
        print(f"扫过 {scanned} 局，海斗 {len(details)} 局")
    else:
        details, uniq = fetch_lcu(lcu, args.limit)
        print(f"客户端缓存 {uniq} 局，其中海斗 {len(details)} 局")

    agg = aggregate(details, who["puuid"])
    import gen
    data = gen.AramData(HERE / "data", HERE / "assets")
    card = build_card(agg, who, known_items=set(data._item_icons))
    out_json = HERE / "out" / "my_stats.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"聚合：{agg['games']} 局 / {agg['hours']} 小时 / 胜率 {agg['win_rate']*100:.1f}% → {out_json}")

    img = gen.render(card, data, args.width / gen.W)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    img.save(args.out, quality=95)
    print(f"成图：{args.out}  {img.width}×{img.height}")
    return 0


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="本地客户端 → 海斗年度总结")
    ap.add_argument("action", choices=["probe", "build"])
    ap.add_argument("--source", choices=["sgp", "lcu"], default="sgp")
    ap.add_argument("--lockfile")
    ap.add_argument("--limit", type=int, default=4000, help="最多收多少局海斗（默认 4000）")
    ap.add_argument("--days", type=int, default=None, help="只要最近这么多天，例如 365")
    ap.add_argument("--refresh", action="store_true", help="忽略缓存，重新拉 SGP")
    ap.add_argument("--out", default=str(HERE / "out" / "annual-mine.png"))
    ap.add_argument("--width", type=int, default=1284)
    a = ap.parse_args(argv)
    return cmd_probe(a) if a.action == "probe" else cmd_build(a)


if __name__ == "__main__":
    sys.exit(main())
