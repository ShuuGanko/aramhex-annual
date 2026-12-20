"""同一个 Windows 用户只能运行一个「海斗年度报告」。

为什么要做：
  两个实例同时生成会争抢同一个缓存文件（sgp-cache-*.json），
  可能写出半个文件，下次启动 JSON 解析失败。

实现：
  命名互斥体（CreateMutexW）判断有没有人在跑；只有一个进程能拿到。
  拿不到时，把已有窗口提到前台，然后退出——比直接报错友好。
"""

from __future__ import annotations

import ctypes
import sys

WAIT_OBJECT_0, WAIT_ABANDONED = 0x0, 0x80
ERROR_ACCESS_DENIED = 5
SW_RESTORE = 9

_held: list = []          # 拿到的互斥量句柄：进程退出时由系统释放
denied = False            # 已有的实例是以管理员身份运行，本进程没权限打开它的互斥量


def acquire(name: str, wait_ms: int = 0) -> bool:
    """拿到名为 name 的互斥量返回 True（本进程就是唯一实例）。

    非 Windows / 系统调用失败一律返回 True：判断不了就照常启动，
    不能让用户因为检测失败而打不开程序。
    """
    global denied
    if sys.platform != "win32":
        return True
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    k.WaitForSingleObject.restype = ctypes.c_uint32
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    if not _held:
        h = k.CreateMutexW(None, False, "Local\\" + name)
        if not h:
            if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
                denied = True     # 已有实例是管理员权限跑的
                return False
            return True           # 创建失败但不是权限问题：照常启动
        _held.append(h)
    return k.WaitForSingleObject(_held[0], max(0, int(wait_ms))) in (WAIT_OBJECT_0, WAIT_ABANDONED)


def focus_existing(title: str) -> bool:
    """把已经在运行的那个窗口提到前台。

    窗口标题里带了版本号（「海斗年度报告 v1.0.16」），所以用**前缀**匹配：
    以前用 FindWindowW 精确匹配，一加版本号就找不到了。
    """
    if sys.platform != "win32":
        return False
    try:
        u = ctypes.windll.user32
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        u.IsWindowVisible.argtypes = [ctypes.c_void_p]
        u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        u.EnumWindows.argtypes = [EnumProc, ctypes.c_void_p]
        u.EnumWindows.restype = ctypes.c_bool
        found: list = []

        def cb(hwnd, _lparam):
            if not u.IsWindowVisible(hwnd):
                return True
            n = u.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            # 精确等于，或者是「标题 + 空格 + v版本号」（防止误中标题相近的资源管理器窗口：
            # 「海斗年度报告 - 文件资源管理器」也以这个名字开头）
            if buf.value == title or buf.value.startswith(title + " v"):
                found.append(hwnd)
                return False          # 找到一个就够了
            return True

        u.EnumWindows(EnumProc(cb), 0)
        if not found:
            return False
        hwnd = found[0]
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, SW_RESTORE)
        u.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False
