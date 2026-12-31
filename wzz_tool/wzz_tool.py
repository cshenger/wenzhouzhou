# -*- coding: utf-8 -*-
"""文绉绉 · 独立托盘润色工具（不依赖 PIME / TSF，纯标准库 ctypes，可用 pythonw.exe 无窗口运行）。

用法：
1. 用任意输入法（QQ 拼音 / 微软拼音等）把句子打出来，选中它；
2. 按全局热键（默认 Alt+Shift+Z）：工具自动 Ctrl+C 取走选中文本 -> 请求本地 RAG /rewrite
   -> 校验前台窗口与光标未变 -> 自动 Ctrl+V 原位覆盖原文 -> 恢复原剪贴板；
3. 也可按第二个热键（默认 Alt+Shift+X）直接润色当前剪贴板文本并写回剪贴板。

职责：
- 托盘图标与右键菜单：润色剪贴板、成语接龙小游戏、重新加载配置、打开设置文件、打开 RAG 设置页、检查/拉起 RAG、退出；
- 成语接龙：托盘菜单打开独立小窗口（tkinter，独立子进程 `--game`），调用本地 /game 接口对局；
- 全局热键注册（冲突时写入 tool_status.json 并气泡提示）；
- RAG 服务保活：启动后检查一次，之后默认每 30 分钟检查 http://127.0.0.1:<port>/health，
  未启动时用 wzz_rag/.venv 后台拉起 uvicorn（隐藏窗口），等待 /health 就绪并后台预热本地模型；
- 工具启动 / 重启、RAG 启动 / 重启成功时通知用户；首次润色超时自动延长重试，避免把冷加载误判为断联；
- 按热键时若 RAG 服务确实未启动，只气泡提示用户手动启动（托盘菜单或根目录 start.bat），不阻塞等待；
- 日志不记录完整输入文本，只记录长度、耗时与结果状态。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser

# ---------------------------------------------------------------------- 常量

APP_NAME = "wzz_tool"
APP_TITLE = "文绉绉润色工具"
VERSION = "1.0.0"

VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 101
WM_APP_NOTIFY = WM_USER + 160
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_DESTROY = 0x0002
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202
WM_CLOSE = 0x0010

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 1
NIF_ICON = 2
NIF_TIP = 4
NIF_INFO = 0x10
NIIF_INFO = 1
NIIF_USER = 0x04

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_LEFTALIGN = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_ID_REWRITE = 3001
HOTKEY_ID_CLIPBOARD = 3002

ID_MENU_INFO = 4000
ID_MENU_CLIP = 4001
ID_MENU_RELOAD = 4002
ID_MENU_OPEN_SETTINGS = 4003
ID_MENU_RAG_SETTINGS = 4004
ID_MENU_RAG_CHECK = 4005
ID_MENU_EXIT = 4006
ID_MENU_GAME = 4007

MENU_WND_CLASS = "WzzToolTrayWnd"
MUTEX_NAME = "Local\\WzzToolMutex"
GAME_WINDOW_TITLE = "文绉绉 · 成语接龙"
GAME_MUTEX_NAME = "Local\\WzzToolGameMutex"

DEFAULT_SETTINGS = {
    "hotkey_rewrite": "Alt+Shift+Z",
    "hotkey_clipboard": "Alt+Shift+X",
    "rewrite_timeout_ms": 12000,
    "max_chars": 500,
    "server_port": 0,  # 0 = 自动：优先读 wzz_rag 用户设置里的 server_port，否则 8765
    "rag_check_interval_min": 30,  # 定时检查 / 拉起 RAG 服务的间隔（分钟）
    "restore_clipboard": True,
    "notify": True,
}

RAG_READY_WAIT_SEC = 90.0      # 拉起 RAG 后等待 /health 就绪的最长时间
RAG_WARMUP_TIMEOUT_SEC = 90.0  # 首次预热（冷加载本地 Ollama 模型）的超时
COLD_RETRY_TIMEOUT_SEC = 45.0  # 首次 /rewrite 超时后的延长重试超时

# ---------------------------------------------------------------------- Win32 绑定


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hWnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

user32.DefWindowProcW.restype = ctypes.c_long
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.LoadIconW.restype = wintypes.HICON
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
user32.keybd_event.restype = None
user32.MessageBeep.argtypes = [wintypes.UINT]
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.c_void_p]
kernel32.GlobalAlloc.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetLastError.restype = wintypes.DWORD

# ---------------------------------------------------------------------- 路径与配置


def user_dir() -> str:
    custom = os.environ.get("WZZ_TOOL_DIR", "").strip()
    if custom:
        return custom
    base = os.environ.get("LOCALAPPDATA", "") or os.path.expanduser("~\\AppData\\Local")
    return os.path.join(base, APP_NAME)


def settings_path() -> str:
    return os.path.join(user_dir(), "settings.json")


def status_path() -> str:
    return os.path.join(user_dir(), "tool_status.json")


def log_path() -> str:
    return os.path.join(user_dir(), "tool.log")


def atomic_write_json(path: str, data: dict) -> None:
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".wzz_", suffix=".tmp", dir=folder or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_settings() -> dict:
    p = settings_path()
    raw = _read_json(p)
    cfg = dict(DEFAULT_SETTINGS)
    if not raw:
        # 首次运行：写出默认配置，方便用户查看和修改
        try:
            atomic_write_json(p, cfg)
        except Exception:
            pass
    for k, default in DEFAULT_SETTINGS.items():
        if k not in raw:
            continue
        v = raw[k]
        if isinstance(default, bool):
            cfg[k] = bool(v)
        elif isinstance(default, int):
            try:
                iv = int(v)
            except Exception:
                iv = default
            if k == "rewrite_timeout_ms":
                cfg[k] = max(1000, min(iv, 120000))
            elif k == "max_chars":
                cfg[k] = max(1, min(iv, 500))
            elif k == "server_port":
                cfg[k] = iv if 1024 <= iv <= 65535 else 0
            elif k == "rag_check_interval_min":
                cfg[k] = max(1, min(iv, 1440))
            else:
                cfg[k] = iv
        else:
            cfg[k] = str(v) if v is not None else default
    if raw and any(k not in raw for k in DEFAULT_SETTINGS):
        # 新版本新增的配置项自动补齐写回，方便用户在 settings.json 里看到并修改
        try:
            atomic_write_json(p, cfg)
        except Exception:
            pass
    return cfg


def resolve_port(cfg: dict) -> int:
    port = int(cfg.get("server_port") or 0)
    if 1024 <= port <= 65535:
        return port
    # 自动：优先读 wzz_rag 用户设置（设置页保存的 server_port），兼容旧 wzz_ime 目录
    local = os.environ.get("LOCALAPPDATA", "")
    for folder in ("wzz_rag", "wzz_ime"):
        p = _read_json(os.path.join(local, folder, "settings.json")).get("server_port")
        try:
            p = int(p)
            if 1024 <= p <= 65535:
                return p
        except Exception:
            continue
    return 8765


def find_rag_root() -> str:
    candidates = []
    env_root = os.environ.get("WZZ_RAG_DIR", "").strip()
    if env_root:
        candidates.append(env_root)
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.normpath(os.path.join(here, "..", "wzz_rag")))
    local = os.environ.get("LOCALAPPDATA", "")
    for marker_dir in (user_dir(), os.path.join(local, "wzz_rag"), os.path.join(local, "wzz_ime")):
        marker = os.path.join(marker_dir, "rag_root.txt")
        if os.path.isfile(marker):
            try:
                with open(marker, "r", encoding="utf-8-sig") as f:
                    p = f.read().strip()
                if p:
                    candidates.insert(0, p)
            except OSError:
                pass
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "app", "main.py")):
            return os.path.abspath(c)
    return ""


def parse_hotkey(text: str):
    """把 'Alt+Shift+Z' 解析为 (vk, mods)，无法解析返回 None。"""
    if not text or not isinstance(text, str):
        return None
    parts = [p.strip().upper().replace("CONTROL", "CTRL") for p in text.split("+") if p.strip()]
    if len(parts) < 2:
        return None
    mods = 0
    for m in parts[:-1]:
        if m == "CTRL":
            mods |= MOD_CONTROL
        elif m == "SHIFT":
            mods |= MOD_SHIFT
        elif m == "ALT":
            mods |= MOD_ALT
        elif m == "WIN":
            mods |= MOD_WIN
    if mods == 0:
        return None
    key = parts[-1]
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    elif key == "SPACE":
        vk = 0x20
    else:
        return None
    return vk, mods | MOD_NOREPEAT


# ---------------------------------------------------------------------- 日志


def init_logger() -> logging.Logger:
    lg = logging.getLogger(APP_NAME)
    lg.setLevel(logging.INFO)
    lg.propagate = False
    if lg.handlers:
        return lg
    try:
        d = user_dir()
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        h = RotatingFileHandler(log_path(), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        lg.addHandler(h)
    except Exception:
        lg.addHandler(logging.NullHandler())
    return lg


LOG = init_logger()

# ---------------------------------------------------------------------- 剪贴板 / 按键 / 窗口工具


def clipboard_seq() -> int:
    try:
        return int(user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def clipboard_get_text():
    """读取 Unicode 剪贴板文本；无文本或失败返回 None。"""
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return None
    finally:
        user32.CloseClipboard()


def clipboard_set_text(text: str) -> bool:
    data = (text + "\x00").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    handle = None
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        handle = None  # 成功后归系统所有
        return True
    except Exception:
        if handle:
            try:
                kernel32.GlobalFree(handle)
            except Exception:
                pass
        return False
    finally:
        user32.CloseClipboard()


def clipboard_clear() -> None:
    if user32.OpenClipboard(None):
        try:
            user32.EmptyClipboard()
        finally:
            user32.CloseClipboard()


def wait_modifiers_released(timeout: float = 1.0) -> bool:
    """等待用户松开 Ctrl/Alt/Shift/Win，避免模拟按键被组合成 Ctrl+Alt+C 之类。"""
    deadline = time.time() + timeout
    vks = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)
    while time.time() < deadline:
        try:
            pressed = any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks)
        except Exception:
            return True
        if not pressed:
            return True
        time.sleep(0.02)
    return False


def send_ctrl_key(vk: int) -> None:
    try:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        time.sleep(0.015)
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.025)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


def get_foreground_window() -> int:
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def is_window(hwnd: int) -> bool:
    try:
        return bool(hwnd) and bool(user32.IsWindow(hwnd))
    except Exception:
        return False


def caret_snapshot(hwnd: int):
    """返回 (hwndCaret, left, top)；部分应用不提供 caret 时返回 None。"""
    try:
        tid = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)
        if not tid:
            return None
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndCaret:
            return (int(gti.hwndCaret), int(gti.rcCaret.left), int(gti.rcCaret.top))
    except Exception:
        pass
    return None


def http_post_json(url: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def http_get_json(url: str, timeout: float = 2.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _find_icon_file() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (
        os.path.join(user_dir(), "icon.ico"),
        os.path.join(here, "icon.ico"),
        os.path.join(here, "..", "images", "logo.ico"),
        os.path.join(here, "..", "images", "icon.ico"),
    ):
        if os.path.isfile(p):
            return os.path.abspath(p)
    return ""


# WinRT Toast 通知：左上角显示自定义应用名（由带 AppUserModelID 的开始菜单快捷方式决定），
# 避免 Shell_NotifyIconW 气泡显示宿主可执行文件名 "Python" 且拉伸 32x32 小图标模糊。
# 纯 ctypes 在当前进程内直接调用 WinRT COM，不启动 PowerShell 等子进程（避免火绒拦截“隐藏执行 PowerShell”）。
TOAST_AUMID = "WenZhouZhou.RewriteTool"
TOAST_SHORTCUT_NAME = "文绉绉.lnk"


class _WinRtCom:
    """WinRT Toast 发送器：所有 COM 调用都在同一个专用守护线程内执行，不阻塞消息循环。"""

    def __init__(self) -> None:
        self._queue = None
        self._thread = None
        self._lock = threading.Lock()
        self._failed = False

    def submit(self, title: str, msg: str, icon: str, fallback) -> bool:
        if self._failed:
            return False
        import queue
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._queue = queue.Queue()
                self._thread = threading.Thread(
                    target=self._run, args=(self._queue,), daemon=True, name="wzz-winrt-toast"
                )
                self._thread.start()
        self._queue.put((str(title)[:60], str(msg)[:250], icon, fallback))
        return True

    def _run(self, q) -> None:
        import queue as _queue_mod
        import xml.sax.saxutils as _sx
        ole32 = ctypes.windll.ole32
        combase = ctypes.cdll.LoadLibrary("combase")
        # STA 套间初始化本专用线程，之后所有接口指针均只在本线程内调用
        ole32.CoInitializeEx(None, 0)

        combase.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        combase.RoGetActivationFactory.restype = ctypes.c_long
        combase.WindowsCreateString.argtypes = [wintypes.LPCWSTR, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)]
        combase.WindowsCreateString.restype = ctypes.c_long
        combase.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        combase.WindowsDeleteString.restype = ctypes.c_long

        class _G(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        def _guid(s):
            import uuid
            b = uuid.UUID(s).bytes_le
            g = _G()
            g.Data1 = int.from_bytes(b[0:4], "little")
            g.Data2 = int.from_bytes(b[4:6], "little")
            g.Data3 = int.from_bytes(b[6:8], "little")
            g.Data4 = (ctypes.c_ubyte * 8).from_buffer_copy(b[8:16])
            return g

        def _hstr(s):
            h = ctypes.c_void_p()
            if combase.WindowsCreateString(s, len(s), ctypes.byref(h)) != 0:
                raise RuntimeError("WindowsCreateString failed")
            return h

        def _call(obj, idx, restype, *argtypes):
            vt = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents.value
            fp = ctypes.cast(vt + idx * ctypes.sizeof(ctypes.c_void_p),
                             ctypes.POINTER(ctypes.c_void_p)).contents.value
            fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fp)
            return lambda *args: fn(obj, *args)

        def _release(obj):
            try:
                if obj and obj.value:
                    _call(obj, 2, ctypes.c_ulong)()
            except Exception:
                pass

        def _factory(cls_name, iid_str):
            ch = _hstr(cls_name)
            fac = ctypes.c_void_p()
            try:
                hr = combase.RoGetActivationFactory(ch, ctypes.byref(_guid(iid_str)), ctypes.byref(fac))
            finally:
                combase.WindowsDeleteString(ch)
            if hr != 0:
                raise RuntimeError("RoGetActivationFactory %s hr=%s" % (cls_name, hex(hr & 0xFFFFFFFF)))
            return fac

        xml_factory = toast_factory = mgr = notifier = None
        try:
            iid_iaf = "00000035-0000-0000-C000-000000000046"
            iid_doc = _guid("f7f3a506-1e87-42d6-bcfb-b8c809fa5494")
            iid_doc_io = _guid("6cd0e74e-ee65-4489-9ebf-ca43e87ba637")
            xml_factory = _factory("Windows.Data.Xml.Dom.XmlDocument", iid_iaf)
            toast_factory = _factory("Windows.UI.Notifications.ToastNotification",
                                     "04124b20-82c6-4229-b109-fd9ed4662b53")
            mgr = _factory("Windows.UI.Notifications.ToastNotificationManager",
                           "50ac103f-d235-4598-bbef-98fe4d1a3ad4")
            notifier = ctypes.c_void_p()
            ah = _hstr(TOAST_AUMID)
            try:
                hr = _call(mgr, 7, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(ah, ctypes.byref(notifier))
            finally:
                combase.WindowsDeleteString(ah)
            if hr != 0:
                raise RuntimeError("CreateToastNotifierWithId hr=%s" % hex(hr & 0xFFFFFFFF))
        except Exception as exc:
            LOG.warning("WinRT Toast 初始化失败，将回退托盘气泡：%s", exc)
            self._failed = True
            for obj in (notifier, mgr, toast_factory, xml_factory):
                _release(obj)
            # 把初始化前已排队的请求全部回退，后续 submit 返回 False 由调用方直接回退
            while True:
                try:
                    t, m, _, fb = q.get_nowait()
                    fb(t, m)
                except _queue_mod.Empty:
                    break
            return

        while True:
            try:
                item = q.get(timeout=1.0)
            except _queue_mod.Empty:
                continue
            t, m, icon, fb = item
            doc_insp = doc_io = doc_xml = toast_obj = None
            try:
                doc_insp = ctypes.c_void_p()
                _check = _call(xml_factory, 6, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
                hr = _check(ctypes.byref(doc_insp))
                if hr != 0:
                    raise RuntimeError("XmlDocument ActivateInstance hr=%s" % hex(hr & 0xFFFFFFFF))

                def _qi(iid):
                    out = ctypes.c_void_p()
                    hr_q = _call(doc_insp, 0, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                        ctypes.byref(iid), ctypes.byref(out))
                    if hr_q != 0:
                        raise RuntimeError("QI hr=%s" % hex(hr_q & 0xFFFFFFFF))
                    return out

                doc_io = _qi(iid_doc_io)
                doc_xml = _qi(iid_doc)

                img_xml = ""
                if icon and os.path.isfile(icon):
                    uri = "file:///" + icon.replace("\\", "/")
                    img_xml = '<image placement="appLogoOverride" src="%s"/>' % _sx.escape(uri)
                xml_str = (
                    '<toast tag="wzz_rewrite" group="wzz_tool"><visual><binding template="ToastGeneric">'
                    + img_xml
                    + "<text>%s</text><text>%s</text></binding></visual>"
                    '<audio src="ms-winsoundevent:Notification.Default"/></toast>'
                ) % (_sx.escape(t), _sx.escape(m))
                xh = _hstr(xml_str)
                try:
                    hr = _call(doc_io, 6, ctypes.c_long, ctypes.c_void_p)(xh)
                finally:
                    combase.WindowsDeleteString(xh)
                if hr != 0:
                    raise RuntimeError("LoadXml hr=%s" % hex(hr & 0xFFFFFFFF))

                toast_obj = ctypes.c_void_p()
                hr = _call(toast_factory, 6, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    doc_xml, ctypes.byref(toast_obj))
                if hr != 0:
                    raise RuntimeError("CreateToastNotification hr=%s" % hex(hr & 0xFFFFFFFF))

                hr = _call(notifier, 6, ctypes.c_long, ctypes.c_void_p)(toast_obj)
                if hr != 0:
                    raise RuntimeError("ToastNotifier.Show hr=%s" % hex(hr & 0xFFFFFFFF))
            except Exception as exc:
                LOG.warning("WinRT Toast 发送失败，回退托盘气泡：%s", exc)
                try:
                    fb(t, m)
                except Exception:
                    pass
            finally:
                for obj in (toast_obj, doc_xml, doc_io, doc_insp):
                    _release(obj)


_WINRT_TOAST = _WinRtCom()


def _find_toast_logo() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (
        os.path.join(user_dir(), "logo.png"),
        os.path.join(here, "logo.png"),
        os.path.join(here, "..", "images", "logo.png"),
    ):
        if os.path.isfile(p):
            return os.path.abspath(p)
    return ""


def _ensure_toast_shortcut() -> bool:
    """确保开始菜单存在带 AppUserModelID 的「文绉绉」快捷方式（WinRT Toast 应用名来源）。"""
    start_menu = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")
    lnk_path = os.path.join(start_menu, TOAST_SHORTCUT_NAME)
    if os.path.isfile(lnk_path):
        return True
    try:
        ole32 = ctypes.windll.ole32
        oleaut32 = ctypes.windll.oleaut32
        ole32.CoInitialize(None)

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                        ("Data4", ctypes.c_ubyte * 8)]

        def _guid(s):
            import uuid
            b = uuid.UUID(s).bytes_le
            g = _GUID()
            g.Data1 = int.from_bytes(b[0:4], "little")
            g.Data2 = int.from_bytes(b[4:6], "little")
            g.Data3 = int.from_bytes(b[6:8], "little")
            g.Data4 = (ctypes.c_ubyte * 8).from_buffer_copy(b[8:16])
            return g

        class _PROPKEY(ctypes.Structure):
            _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

        class _PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.USHORT), ("w1", wintypes.USHORT), ("w2", wintypes.USHORT),
                        ("w3", wintypes.USHORT), ("p", ctypes.c_void_p), ("p2", ctypes.c_ulonglong)]

        clsid_sl = _guid("00021401-0000-0000-C000-000000000046")
        iid_slw = _guid("000214F9-0000-0000-C000-000000000046")
        iid_ps = _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
        iid_pf = _guid("0000010B-0000-0000-C000-000000000046")
        pkey_aumid = _PROPKEY(_guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)

        psl = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid_sl), None, 1, ctypes.byref(iid_slw), ctypes.byref(psl))
        if hr != 0 or not psl:
            return False
        sl_vt = ctypes.cast(psl, ctypes.POINTER(ctypes.c_void_p)).contents.value

        def _call(base_vt, idx, restype, *argtypes):
            addr = ctypes.cast(base_vt + idx * ctypes.sizeof(ctypes.c_void_p),
                               ctypes.POINTER(ctypes.c_void_p)).contents.value
            return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(addr)

        py_exe = sys.executable
        script = os.path.abspath(__file__)
        _call(sl_vt, 20, ctypes.c_long, wintypes.LPCWSTR)(psl, py_exe)  # SetPath
        _call(sl_vt, 11, ctypes.c_long, wintypes.LPCWSTR)(psl, '"%s"' % script)  # SetArguments
        _call(sl_vt, 9, ctypes.c_long, wintypes.LPCWSTR)(psl, os.path.dirname(script))  # SetWorkingDirectory
        icon_ico = _find_icon_file()
        if icon_ico:
            _call(sl_vt, 17, ctypes.c_long, wintypes.LPCWSTR, ctypes.c_int)(psl, icon_ico, 0)
        _call(sl_vt, 7, ctypes.c_long, wintypes.LPCWSTR)(psl, APP_TITLE)  # SetDescription

        qi = _call(sl_vt, 0, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
        pps = ctypes.c_void_p()
        if qi(psl, ctypes.byref(iid_ps), ctypes.byref(pps)) != 0 or not pps:
            return False
        ps_vt = ctypes.cast(pps, ctypes.POINTER(ctypes.c_void_p)).contents.value
        s = oleaut32.SysAllocString(TOAST_AUMID)
        pv = _PROPVARIANT(vt=31, p=s)  # VT_LPWSTR
        hr = _call(ps_vt, 6, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PROPKEY), ctypes.POINTER(_PROPVARIANT))(
            pps, ctypes.byref(pkey_aumid), ctypes.byref(pv))
        if hr == 0:
            _call(ps_vt, 7, ctypes.c_long)(pps)  # Commit
        ppf = ctypes.c_void_p()
        if qi(psl, ctypes.byref(iid_pf), ctypes.byref(ppf)) != 0 or not ppf:
            return False
        pf_vt = ctypes.cast(ppf, ctypes.POINTER(ctypes.c_void_p)).contents.value
        hr = _call(pf_vt, 6, ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.BOOL)(ppf, lnk_path, True)
        if hr == 0:
            LOG.info("已创建 Toast 应用快捷方式：%s", lnk_path)
            return True
        LOG.warning("创建 Toast 快捷方式保存失败 hr=%s", hex(hr & 0xFFFFFFFF))
        return False
    except Exception:
        LOG.warning("创建 Toast 快捷方式异常", exc_info=True)
        return False


def _spawn_rag_process(port: int):
    """后台拉起 wzz_rag 的 uvicorn 进程，返回 Popen；失败返回 None。

    直接调用 pyvenv.cfg 指向的基础解释器 + 注入 venv site-packages，
    绕开 venv redirector 偶发 rc=5 的问题。
    """
    rag_dir = find_rag_root()
    venv = os.path.join(rag_dir, ".venv") if rag_dir else ""
    if not venv or not os.path.isdir(venv):
        LOG.warning("找不到 wzz_rag 虚拟环境：%s", venv)
        return None
    py = os.path.join(venv, "Scripts", "python.exe")
    env = os.environ.copy()
    home = ""
    cfg = os.path.join(venv, "pyvenv.cfg")
    if os.path.isfile(cfg):
        try:
            with open(cfg, "r", encoding="utf-8-sig") as f:
                for line in f:
                    if line.strip().lower().startswith("home"):
                        home = line.split("=", 1)[1].strip()
                        break
        except Exception:
            pass
    base_py = os.path.join(home, "python.exe") if home else ""
    if base_py and os.path.isfile(base_py):
        py = base_py
        site_pkgs = os.path.join(venv, "Lib", "site-packages")
        env["PYTHONPATH"] = site_pkgs + os.pathsep + env.get("PYTHONPATH", "")
        env["VIRTUAL_ENV"] = venv
        env["PYTHONNOUSERSITE"] = "1"
    if not os.path.isfile(py):
        LOG.warning("找不到 wzz_rag Python 解释器：%s", py)
        return None
    d = user_dir()
    out_log = os.path.join(d, "rag_server.log")
    err_log = os.path.join(d, "rag_server.err.log")
    try:
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        with open(out_log, "ab") as fo, open(err_log, "ab") as fe:
            proc = subprocess.Popen(
                [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=rag_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=fo,
                stderr=fe,
                creationflags=flags,
                close_fds=True,
            )
        LOG.info("已后台拉起 RAG 服务（pid=%s，解释器=%s），端口=%d，cwd=%s",
                 proc.pid, os.path.basename(home) if home else "venv", port, rag_dir)
        return proc
    except Exception as exc:
        LOG.warning("拉起 RAG 服务失败：%s (%s)", type(exc).__name__, exc)
        return None


# ---------------------------------------------------------------------- 托盘应用


class ToolApp:
    def __init__(self):
        self.hwnd = 0
        self.hicon = 0
        self._nid = None
        self.cfg = load_settings()
        self.port = resolve_port(self.cfg)
        self.conflicts = []
        self.stop_event = threading.Event()
        self.last_launch_ts = 0.0
        self._rag_ready = None  # None=未知, True=健康, False=未就绪
        self._rag_ready_lock = threading.Lock()
        self._busy_lock = threading.Lock()
        self._busy = False
        self._notify_lock = threading.Lock()
        self._notify_queue = []
        self._wndproc_ref = None
        self._mutex = None
        self.icon_path = self._find_icon()

    def _find_icon(self) -> str:
        return _find_icon_file()

    # -------------------- RAG 服务保活 --------------------
    def rag_health(self):
        try:
            h = http_get_json("http://127.0.0.1:%d/health" % self.port, timeout=2.0)
            return h if isinstance(h, dict) and h.get("status") else None
        except Exception:
            return None

    def rag_healthy(self) -> bool:
        return self.rag_health() is not None

    def _service_down_message(self) -> str:
        return (
            "本地 RAG 服务未启动。请右键托盘图标选「检查 / 拉起本地 RAG 服务」，"
            "或双击项目根目录的 start.bat 启动后再试。"
        )

    def ensure_rag_service(self, force_launch: bool = False) -> bool:
        if self.rag_healthy():
            return True
        now = time.time()
        if not force_launch and (now - self.last_launch_ts) < 60:
            return False
        self.last_launch_ts = now
        proc = _spawn_rag_process(self.port)
        if proc is None:
            self.last_launch_ts = 0.0
            return False

        def _watch_proc():
            time.sleep(3.0)
            rc = proc.poll()
            if rc is not None:
                LOG.warning("RAG 子进程启动后退出 rc=%s，将缩短重试间隔", rc)
                self.last_launch_ts = 0.0

        threading.Thread(target=_watch_proc, daemon=True, name="wzz-rag-launch-watch").start()
        return True

    def wait_rag_ready(self, timeout: float = RAG_READY_WAIT_SEC) -> bool:
        """拉起后轮询 /health，等待服务真正就绪（冷启动加载索引 / 模型需要时间）。"""
        deadline = time.time() + timeout
        while time.time() < deadline and not self.stop_event.is_set():
            if self.rag_healthy():
                return True
            time.sleep(1.0)
        return False

    def _warmup_rag(self) -> None:
        """后台预热本地模型：开机后首次 /rewrite 会触发 Ollama 冷加载模型（常 >12s），
        提前发一次轻量请求，把冷启动耗时消化在用户按热键之前。"""
        try:
            res = http_post_json(
                "http://127.0.0.1:%d/rewrite" % self.port,
                {"text": "你好", "session_id": "wzz_warmup"},
                timeout=RAG_WARMUP_TIMEOUT_SEC,
            )
            LOG.info("RAG 服务预热完成：mode=%s", res.get("mode", ""))
        except Exception as exc:
            LOG.warning("RAG 服务预热未完成：%s", type(exc).__name__)

    def _notify_rag_ready(self, action: str) -> None:
        """RAG 服务启动 / 重启成功通知（属于始终显示的启动成功类通知）。"""
        h = self.rag_health()
        status_note = ""
        if h and h.get("status") != "ok":
            status_note = "（状态：%s，部分能力可能不可用）" % h.get("status")
        self.notify(APP_TITLE, "本地 RAG 服务%s（端口 %d）%s" % (action, self.port, status_note), important=True)

    def startup_rag(self, force_launch: bool = False, announce_already_running: bool = False) -> bool:
        """确保 RAG 就绪 + 预热 + 通知启动成功，返回是否就绪。"""
        if self.rag_healthy():
            with self._rag_ready_lock:
                prev = self._rag_ready
                self._rag_ready = True
            if prev is False:
                self._notify_rag_ready("已恢复并就绪")
            elif announce_already_running:
                self._notify_rag_ready("已就绪")
            threading.Thread(target=self._warmup_rag, daemon=True, name="wzz-rag-warmup").start()
            return True
        with self._rag_ready_lock:
            prev = self._rag_ready
            self._rag_ready = False
        if not self.ensure_rag_service(force_launch=force_launch):
            self.notify(APP_TITLE, "拉起本地 RAG 服务失败：请先运行项目根目录 install.bat 完成安装，详见 tool.log", important=True)
            return False
        if not self.wait_rag_ready():
            self.notify(APP_TITLE, "本地 RAG 服务启动超时（端口 %d），请查看 rag_server.err.log" % self.port, important=True)
            return False
        with self._rag_ready_lock:
            self._rag_ready = True
        self._notify_rag_ready("已重启并就绪" if prev is True else "已启动并就绪")
        threading.Thread(target=self._warmup_rag, daemon=True, name="wzz-rag-warmup").start()
        return True

    def keepalive_loop(self) -> None:
        if os.environ.get("WZZ_TOOL_NO_KEEPALIVE", "") == "1":
            return
        interval_sec = max(1, int(self.cfg.get("rag_check_interval_min", 30))) * 60
        if self.stop_event.wait(2.0):
            return
        first = True
        while not self.stop_event.is_set():
            try:
                self.startup_rag(force_launch=False, announce_already_running=first)
            except Exception:
                pass
            first = False
            if self.stop_event.wait(interval_sec):
                break

    # -------------------- 通知 --------------------
    def notify(self, title: str, msg: str, important: bool = False) -> None:
        """发送通知。important=True 为始终显示的通知：
        错误类（启动失败 / 报错 / 断联等）以及工具 / RAG 启动、重启成功通知，
        不受 settings.json 中 notify=false 的影响。"""
        with self._notify_lock:
            self._notify_queue.append((str(title), str(msg), bool(important)))
        if self.hwnd:
            try:
                user32.PostMessageW(self.hwnd, WM_APP_NOTIFY, 0, 0)
            except Exception:
                pass

    def _flush_notify(self) -> None:
        with self._notify_lock:
            items, self._notify_queue = self._notify_queue, []
        for title, msg, important in items:
            self._show_balloon_now(title, msg, important)

    def _show_balloon_now(self, title: str, msg: str, important: bool = False) -> None:
        if not self.hwnd:
            return
        # 普通通知受 notify 配置控制；错误类与启动 / 重启成功通知始终显示
        if not important and not self.cfg.get("notify", True):
            return
        if self._show_winrt_toast(title, msg):
            return
        self._show_balloon_fallback(title, msg)

    def _show_winrt_toast(self, title: str, msg: str) -> bool:
        """用进程内 WinRT Toast 发送通知（应用名「文绉绉」+ 高清 logo），失败返回 False 回退气泡。"""
        try:
            if not _ensure_toast_shortcut():
                return False
            return _WINRT_TOAST.submit(title, msg, _find_toast_logo(), self._show_balloon_fallback)
        except Exception:
            LOG.warning("WinRT Toast 发起异常，回退托盘气泡", exc_info=True)
            return False

    def _show_balloon_fallback(self, title: str, msg: str) -> None:
        """托盘气泡回退（结构体字段顺序须与 Windows SDK NOTIFYICONDATAW 一致）。"""
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_INFO | NIF_ICON
            nid.hIcon = self.hicon
            nid.uTimeoutOrVersion = 5000
            nid.szInfo = msg[:250]
            nid.szInfoTitle = title[:60]
            nid.dwInfoFlags = NIIF_USER if self.hicon else NIIF_INFO
            kernel32.SetLastError(0)
            ok = shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            if not ok:
                LOG.warning("原生气泡发送失败：Shell_NotifyIconW 返回 0，err=%s", kernel32.GetLastError())
            user32.MessageBeep(0x40)  # MB_ICONINFORMATION
        except Exception:
            LOG.warning("原生气泡发送异常", exc_info=True)

    # -------------------- 热键与配置 --------------------
    def register_hotkeys(self) -> None:
        try:
            user32.UnregisterHotKey(self.hwnd, HOTKEY_ID_REWRITE)
            user32.UnregisterHotKey(self.hwnd, HOTKEY_ID_CLIPBOARD)
        except Exception:
            pass
        self.conflicts = []
        seen = {}
        for hid, key in ((HOTKEY_ID_REWRITE, "hotkey_rewrite"), (HOTKEY_ID_CLIPBOARD, "hotkey_clipboard")):
            spec_text = str(self.cfg.get(key) or "")
            parsed = parse_hotkey(spec_text)
            if parsed is None:
                self.conflicts.append("%s 热键格式无效：%s" % (key, spec_text))
                continue
            vk, mods = parsed
            if spec_text.upper() in seen:
                self.conflicts.append("%s 与 %s 热键重复：%s" % (key, seen[spec_text.upper()], spec_text))
                continue
            if not user32.RegisterHotKey(self.hwnd, hid, mods, vk):
                self.conflicts.append("%s 热键 %s 注册失败（可能被其它软件占用）" % (key, spec_text))
                continue
            seen[spec_text.upper()] = key
        try:
            atomic_write_json(
                status_path(),
                {
                    "version": VERSION,
                    "pid": os.getpid(),
                    "port": self.port,
                    "hotkey_rewrite": self.cfg.get("hotkey_rewrite"),
                    "hotkey_clipboard": self.cfg.get("hotkey_clipboard"),
                    "hotkey_conflicts": self.conflicts,
                    "updated_at": time.time(),
                },
            )
        except Exception:
            pass

    def reload_config(self) -> None:
        self.cfg = load_settings()
        self.port = resolve_port(self.cfg)
        self.register_hotkeys()
        if self.conflicts:
            self.notify(APP_TITLE, "热键注册有问题：" + "；".join(self.conflicts), important=True)
        else:
            self.notify(APP_TITLE, "配置已重新加载，热键：润色选区 %s / 润色剪贴板 %s" % (
                self.cfg.get("hotkey_rewrite"), self.cfg.get("hotkey_clipboard")))

    # -------------------- 操作 --------------------
    def rag_settings_url(self) -> str:
        return "http://127.0.0.1:%d/settings" % self.port

    def open_rag_settings(self) -> None:
        url = self.rag_settings_url()
        try:
            webbrowser.open(url)
        except Exception:
            try:
                os.startfile(url)
            except Exception:
                pass

    def open_settings_file(self) -> None:
        p = settings_path()
        try:
            if not os.path.isfile(p):
                atomic_write_json(p, self.cfg)
            os.startfile(p)
        except Exception:
            self.notify(APP_TITLE, "无法打开设置文件：%s" % p, important=True)

    def open_game_window(self) -> None:
        """以独立子进程启动成语接龙小窗口，避免 Tk 与 Win32 消息循环互相干扰。"""
        script = os.path.abspath(__file__)
        cmd = [sys.executable, script, "--game", "--port", str(self.port)]
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.Popen(
                cmd,
                cwd=os.path.dirname(script),
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
            LOG.info("已启动成语接龙小窗口 port=%d", self.port)
        except Exception as exc:
            LOG.warning("启动成语接龙失败：%s", exc)
            self.notify(APP_TITLE, "打开成语接龙失败：%s" % type(exc).__name__, important=True)

    # -------------------- 润色流程 --------------------
    def start_rewrite(self, mode: str) -> None:
        with self._busy_lock:
            if self._busy:
                self.notify(APP_TITLE, "正在润色中，请稍候…")
                return
            self._busy = True
        t = threading.Thread(target=self._rewrite_worker, args=(mode,), daemon=True, name="wzz-tool-worker")
        t.start()

    def _rewrite_worker(self, mode: str) -> None:
        try:
            if mode == "selected":
                self._rewrite_selected()
            else:
                self._rewrite_clipboard()
        except Exception as exc:  # 任何异常都不能让工具退出
            LOG.warning("润色流程异常：%s", type(exc).__name__)
            self.notify(APP_TITLE, "润色过程出错：%s" % type(exc).__name__, important=True)
        finally:
            with self._busy_lock:
                self._busy = False

    def _restore_clipboard(self, orig_text) -> None:
        if not self.cfg.get("restore_clipboard", True):
            return
        if orig_text is None:
            clipboard_clear()
        else:
            clipboard_set_text(orig_text)

    def _call_rewrite(self, text: str, timeout: float):
        url = "http://127.0.0.1:%d/rewrite" % self.port
        payload = {"text": text, "session_id": "wzz_tool"}
        try:
            res = http_post_json(url, payload, timeout=timeout)
        except TimeoutError:
            # 开机后首次 /rewrite 常因 Ollama 冷加载模型超过默认 12s，并非服务断联；
            # 延长超时重试一次，避免首次使用必然失败。
            retry_timeout = max(COLD_RETRY_TIMEOUT_SEC, timeout * 2)
            LOG.info("首次润色请求超时（%.1fs），延长至 %.1fs 重试", timeout, retry_timeout)
            res = http_post_json(url, payload, timeout=retry_timeout)
        out = str(res.get("rewritten") or "").strip()
        idiom = str(res.get("idiom") or "").strip()
        if res.get("mode") == "game" or not out:
            return None, idiom
        return out, idiom

    def _rewrite_selected(self) -> None:
        cfg = self.cfg
        hk = cfg.get("hotkey_rewrite", "")
        max_chars = int(cfg.get("max_chars", 500))
        timeout = float(cfg.get("rewrite_timeout_ms", 12000)) / 1000.0

        if not self.rag_healthy():
            self.notify(APP_TITLE, self._service_down_message(), important=True)
            LOG.info("选区润色取消：RAG 服务未启动")
            return

        if not wait_modifiers_released(1.0):
            self.notify(APP_TITLE, "请松开 Ctrl/Alt 后再按一次 %s" % hk)
            return

        fg = get_foreground_window()
        if not fg or fg == self.hwnd:
            self.notify(APP_TITLE, "请先选中要润色的文字，再按 %s" % hk)
            return

        caret0 = caret_snapshot(fg)
        orig_seq = clipboard_seq()
        orig_text = clipboard_get_text()

        # 1) 自动 Ctrl+C 取走选区
        send_ctrl_key(ord("C"))
        text = None
        deadline = time.time() + 1.0
        while time.time() < deadline:
            time.sleep(0.03)
            if clipboard_seq() != orig_seq:
                for _ in range(8):
                    time.sleep(0.02)
                    t = clipboard_get_text()
                    if t is not None:
                        text = t
                        break
                break

        if not text or not text.strip():
            self._restore_clipboard(orig_text)
            self.notify(APP_TITLE, "未检测到选中文本：请先选中句子再按 %s" % hk)
            LOG.info("选区润色取消：未检测到选中文本")
            return

        text = text.strip()
        if len(text) > max_chars:
            self._restore_clipboard(orig_text)
            self.notify(APP_TITLE, "选中文本过长（%d 字，上限 %d 字），未润色" % (len(text), max_chars))
            LOG.info("选区润色取消：文本过长 len=%d", len(text))
            return

        self.notify(APP_TITLE, "文绉绉 ⠋ 正在润色 %d 字，约 5 秒，请勿切换窗口…" % len(text))
        t0 = time.time()
        try:
            out, idiom = self._call_rewrite(text, timeout)
        except Exception as exc:
            self._restore_clipboard(orig_text)
            if self.rag_healthy():
                self.notify(APP_TITLE, "文绉绉：润色响应异常（%s，可能首次加载模型较慢），原文未动，可稍后再试" % type(exc).__name__, important=True)
            else:
                self.notify(APP_TITLE, "文绉绉：服务暂不可用（%s）。%s" % (type(exc).__name__, self._service_down_message()), important=True)
            LOG.warning("选区润色失败：%s len=%d", type(exc).__name__, len(text))
            return
        if not out:
            self._restore_clipboard(orig_text)
            self.notify(APP_TITLE, "文绉绉：服务未返回有效改写（已保留原文本）", important=True)
            LOG.warning("选区润色失败：空结果 len=%d", len(text))
            return

        elapsed = time.time() - t0
        # 2) 校验前台窗口与光标位置：窗口被切换或光标/选区变化时绝不盲打
        fg2 = get_foreground_window()
        same_window = bool(fg2) and fg2 == fg and is_window(fg)
        moved = False
        if same_window:
            caret1 = caret_snapshot(fg)
            moved = caret0 is not None and caret1 is not None and caret0 != caret1

        if same_window and not moved:
            if clipboard_set_text(out):
                time.sleep(0.08)
                send_ctrl_key(ord("V"))
                time.sleep(0.30)
                self._restore_clipboard(orig_text)
                suffix = "（成语：%s）" % idiom if idiom else ""
                self.notify(APP_TITLE, "文绉绉 ✨ 已替换选中文本%s，用时 %.1f 秒" % (suffix, elapsed))
                LOG.info("选区润色成功 len=%d elapsed=%.1fs idiom=%s", len(text), elapsed, idiom)
                return
            self._restore_clipboard(orig_text)
            self.notify(APP_TITLE, "写入剪贴板失败，原文未动", important=True)
            LOG.warning("选区润色失败：写入剪贴板失败")
            return

        # 3) 窗口切换或光标变化：只把结果放剪贴板，不模拟按键
        clipboard_set_text(out)
        reason = "前台窗口已切换" if not same_window else "检测到光标/选区已变化"
        self.notify(APP_TITLE, "%s，改写结果已放入剪贴板（Ctrl+V 粘贴），原文未动" % reason)
        LOG.info("选区润色未替换：%s len=%d elapsed=%.1fs", reason, len(text), elapsed)

    def _rewrite_clipboard(self) -> None:
        cfg = self.cfg
        max_chars = int(cfg.get("max_chars", 500))
        timeout = float(cfg.get("rewrite_timeout_ms", 12000)) / 1000.0
        if not self.rag_healthy():
            self.notify(APP_TITLE, self._service_down_message(), important=True)
            LOG.info("剪贴板润色取消：RAG 服务未启动")
            return
        text = clipboard_get_text()
        if not text or not text.strip():
            self.notify(APP_TITLE, "剪贴板里没有文本")
            return
        text = text.strip()
        if len(text) > max_chars:
            self.notify(APP_TITLE, "剪贴板文本过长（%d 字，上限 %d 字），未润色" % (len(text), max_chars))
            return
        self.notify(APP_TITLE, "文绉绉 ⠋ 正在润色剪贴板文本 %d 字，约 5 秒…" % len(text))
        t0 = time.time()
        try:
            out, idiom = self._call_rewrite(text, timeout)
        except Exception as exc:
            if self.rag_healthy():
                self.notify(APP_TITLE, "文绉绉：润色响应异常（%s，可能首次加载模型较慢），可稍后再试" % type(exc).__name__, important=True)
            else:
                self.notify(APP_TITLE, "文绉绉：服务暂不可用（%s）。%s" % (type(exc).__name__, self._service_down_message()), important=True)
            LOG.warning("剪贴板润色失败：%s len=%d", type(exc).__name__, len(text))
            return
        if not out:
            self.notify(APP_TITLE, "文绉绉：服务未返回有效改写", important=True)
            return
        elapsed = time.time() - t0
        if clipboard_set_text(out):
            suffix = "（成语：%s）" % idiom if idiom else ""
            self.notify(APP_TITLE, "文绉绉 ✨ 剪贴板文本已润色%s，Ctrl+V 粘贴即可（%.1f 秒）" % (suffix, elapsed))
            LOG.info("剪贴板润色成功 len=%d elapsed=%.1fs idiom=%s", len(text), elapsed, idiom)
        else:
            self.notify(APP_TITLE, "写入剪贴板失败", important=True)

    # -------------------- 托盘 UI --------------------
    def show_context_menu(self) -> None:
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            hk_rw = self.cfg.get("hotkey_rewrite", "")
            hk_cl = self.cfg.get("hotkey_clipboard", "")
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_INFO, "选中文字后按 %s 润色" % hk_rw)
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_CLIP, "润色剪贴板文本（%s）" % hk_cl)
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_GAME, "成语接龙小游戏…")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_RELOAD, "重新加载配置 / 热键")
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_OPEN_SETTINGS, "打开工具设置文件（settings.json）")
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_RAG_SETTINGS, "打开 RAG 设置页（模型 / Key）")
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_RAG_CHECK, "检查 / 拉起本地 RAG 服务")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, ID_MENU_EXIT, "退出文绉绉润色工具")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu, TPM_LEFTALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, self.hwnd, None
            )
            user32.PostMessageW(self.hwnd, WM_USER + 2, 0, 0)
            if cmd:
                self.handle_menu_command(cmd)
        finally:
            user32.DestroyMenu(hmenu)

    def handle_menu_command(self, cmd: int) -> None:
        if cmd == ID_MENU_INFO:
            self.notify(APP_TITLE, "选中文字后按 %s 润色；剪贴板润色按 %s" % (
                self.cfg.get("hotkey_rewrite"), self.cfg.get("hotkey_clipboard")))
        elif cmd == ID_MENU_CLIP:
            self.start_rewrite("clipboard")
        elif cmd == ID_MENU_GAME:
            self.open_game_window()
        elif cmd == ID_MENU_RELOAD:
            self.reload_config()
        elif cmd == ID_MENU_OPEN_SETTINGS:
            self.open_settings_file()
        elif cmd == ID_MENU_RAG_SETTINGS:
            self.open_rag_settings()
        elif cmd == ID_MENU_RAG_CHECK:
            def _check():
                if self.rag_healthy():
                    self.notify(APP_TITLE, "本地 RAG 服务运行正常（端口 %d）" % self.port)
                else:
                    # startup_rag 会等待 /health 就绪、后台预热并发送启动成功 / 失败通知
                    self.startup_rag(force_launch=True)
            threading.Thread(target=_check, daemon=True).start()
        elif cmd == ID_MENU_EXIT:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _add_tray_icon(self) -> bool:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon
        nid.szTip = "文绉绉润色：选中文字按 %s" % self.cfg.get("hotkey_rewrite", "Alt+Shift+Z")
        self._nid = nid
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            if not shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
                LOG.error("Shell_NotifyIconW 添加托盘图标失败")
                return False
        return True

    # -------------------- 消息循环 --------------------
    def run(self) -> None:
        # 单实例保护
        self._mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            LOG.info("工具已在运行，本次启动退出")
            return

        hinst = kernel32.GetModuleHandleW(None)
        taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        def _wnd_proc(hwnd, message, wparam, lparam):
            if taskbar_created_msg and message == taskbar_created_msg:
                # explorer.exe 重启后原托盘图标会被清空，收到广播时重新添加
                self._add_tray_icon()
                return 0
            if message == WM_TRAYICON:
                if lparam == WM_RBUTTONUP:
                    self.show_context_menu()
                elif lparam == WM_LBUTTONUP:
                    self.notify(APP_TITLE, "选中文字后按 %s 润色" % self.cfg.get("hotkey_rewrite", ""))
                return 0
            if message == WM_APP_NOTIFY:
                self._flush_notify()
                return 0
            if message == WM_HOTKEY:
                if wparam == HOTKEY_ID_REWRITE:
                    self.start_rewrite("selected")
                    return 0
                if wparam == HOTKEY_ID_CLIPBOARD:
                    self.start_rewrite("clipboard")
                    return 0
                return 0
            if message == WM_COMMAND:
                self.handle_menu_command(wparam & 0xFFFF)
                return 0
            if message == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)  # 保持引用防 GC

        wc = WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
        wc.hInstance = hinst
        wc.lpszClassName = MENU_WND_CLASS
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = kernel32.GetLastError()
            if err != 1410:  # class already exists
                LOG.error("RegisterClassW 失败：%s", err)
                return

        self.hwnd = user32.CreateWindowExW(
            0, MENU_WND_CLASS, APP_TITLE, 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not self.hwnd:
            LOG.error("CreateWindowExW 失败")
            return

        if self.icon_path:
            self.hicon = user32.LoadImageW(None, self.icon_path, 1, 16, 16, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not self.hicon:
            self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))

        self._add_tray_icon()

        self.register_hotkeys()
        LOG.info(
            "工具启动 pid=%d port=%d hotkey_rewrite=%s hotkey_clipboard=%s conflicts=%s",
            os.getpid(), self.port, self.cfg.get("hotkey_rewrite"), self.cfg.get("hotkey_clipboard"), self.conflicts,
        )
        if self.conflicts:
            self.notify(APP_TITLE, "文绉绉已启动，但热键注册有问题：" + "；".join(self.conflicts) + "。可在右键菜单「打开工具设置文件」修改后重新加载。", important=True)
        else:
            self.notify(APP_TITLE, "文绉绉已启动并就绪（%s / %s）" % (
                self.cfg.get("hotkey_rewrite"), self.cfg.get("hotkey_clipboard")), important=True)

        threading.Thread(target=self.keepalive_loop, daemon=True, name="wzz-tool-keepalive").start()

        msg = MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        # 清理
        try:
            user32.UnregisterHotKey(self.hwnd, HOTKEY_ID_REWRITE)
            user32.UnregisterHotKey(self.hwnd, HOTKEY_ID_CLIPBOARD)
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
        except Exception:
            pass
        self.stop_event.set()


# ---------------------------------------------------------------------- 成语接龙小窗口


def _game_single_mutex():
    """保证同时只有一个接龙窗口；已有窗口则激活置前并返回 None。"""
    h = kernel32.CreateMutexW(None, False, GAME_MUTEX_NAME)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = user32.FindWindowW(None, GAME_WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        return None
    return h


def _find_logo_file() -> str:
    """查找带透明通道的 PNG Logo（兼容源码目录与安装目录）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (
        os.path.join(user_dir(), "logo.png"),
        os.path.join(here, "logo.png"),
        os.path.join(here, "..", "images", "logo.png"),
        os.path.join(os.getcwd(), "images", "logo.png"),
    ):
        if os.path.isfile(p):
            return os.path.abspath(p)
    return ""


def run_game_window(port: int) -> int:
    """以独立进程显示成语接龙窗口（tkinter 标准库，无需额外依赖）。"""
    import tkinter as tk
    from tkinter import ttk

    _mutex = _game_single_mutex()
    if _mutex is None:
        return 0

    # 翡翠色系：浅青玉底 + 深翡翠文字，清爽不沉闷且对比度高
    FONT = "Microsoft YaHei UI"
    BG = "#F0F9F4"             # 极浅翡翠白底
    CARD_BG = "#FCFFFD"        # 卡片底
    BORDER = "#B5E3CE"         # 浅玉描边
    HEADER_BG = "#CFF0DF"      # 标题栏浅翡翠（不深）
    HEADER_FG = "#124B38"      # 深翡翠标题字
    INK = "#1D342B"            # 正文墨色偏翠
    ACCENT = "#1F8465"         # 主翡翠强调色
    MUTED = "#4F7264"          # 次要说明文字（加深，保证小字清晰）
    OK = "#1B7A53"
    WARN = "#B83A2B"

    class GameWindow:
        def __init__(self, root: tk.Tk):
            self.root = root
            self.port = port
            self.sid = "tray-%d-%d" % (os.getpid(), int(time.time()))
            self.active = False
            self.busy = False
            self.launched = False
            self._logo_photo = None

            root.title(GAME_WINDOW_TITLE)
            root.geometry("700x790")
            root.minsize(580, 650)
            root.configure(bg=BG)
            icon = _find_icon_file()
            if icon:
                try:
                    root.iconbitmap(icon)
                except Exception:
                    pass

            style = ttk.Style(root)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure("Wzz.TEntry", font=(FONT, 13), padding=8,
                            fieldbackground="#FFFFFF", foreground=INK)
            style.configure("Wzz.TButton", font=(FONT, 12), padding=(14, 7),
                            background="#E1F4EA", foreground=HEADER_FG,
                            bordercolor=BORDER, lightcolor="#E1F4EA", darkcolor=BORDER)
            style.map("Wzz.TButton",
                      background=[("active", "#CBEEDB"), ("disabled", "#EDF7F1")],
                      foreground=[("disabled", "#86A596")])
            style.configure("WzzAccent.TButton", font=(FONT, 13, "bold"), padding=(20, 7),
                            background="#BCEAD3", foreground=HEADER_FG,
                            bordercolor="#8FD6B7")
            style.map("WzzAccent.TButton",
                      background=[("active", "#A3E2C5"), ("disabled", "#EDF7F1")],
                      foreground=[("disabled", "#86A596")])

            # 顶部标题栏：Logo + 标题 + 轮次
            head = tk.Frame(root, bg=HEADER_BG, height=86)
            head.pack(fill="x")
            head.pack_propagate(False)

            logo_path = _find_logo_file()
            if logo_path:
                try:
                    img = tk.PhotoImage(file=logo_path)
                    self._logo_photo = img.subsample(4, 4)  # 256x256 -> 64x64
                    tk.Label(head, image=self._logo_photo, bg=HEADER_BG, bd=0).pack(
                        side="left", padx=(16, 6), pady=11)
                except Exception as exc:
                    LOG.warning("加载游戏 Logo 失败：%s", type(exc).__name__)

            title_box = tk.Frame(head, bg=HEADER_BG)
            title_box.pack(side="left", fill="y", padx=(4, 8), pady=14)
            tk.Label(title_box, text="文绉绉 · 成语接龙", font=(FONT, 17, "bold"),
                     fg=HEADER_FG, bg=HEADER_BG, anchor="w").pack(anchor="w")
            tk.Label(title_box, text="翡翠玉局 · 字字生辉", font=(FONT, 11),
                     fg="#2E6E55", bg=HEADER_BG, anchor="w").pack(anchor="w")

            self.round_var = tk.StringVar(value="第 0 轮")
            tk.Label(head, textvariable=self.round_var, font=(FONT, 13, "bold"),
                     fg=HEADER_FG, bg="#E7F8EF", padx=14, pady=6).pack(side="right", padx=18, pady=24)

            sub = tk.Frame(root, bg=BG)
            sub.pack(fill="x", padx=20, pady=(12, 0))
            self.expected_var = tk.StringVar(value="正在开局…")
            tk.Label(sub, textvariable=self.expected_var, font=(FONT, 14, "bold"),
                     fg=ACCENT, bg=BG, anchor="w").pack(fill="x")
            tk.Label(sub, text="接末字同字或同音（声调不限）· 输入 gg 认输并查看可接成语",
                     font=(FONT, 11), fg=MUTED, bg=BG, anchor="w").pack(fill="x", pady=(3, 0))

            # 当前 AI 出的成语
            card = tk.Frame(root, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
            card.pack(fill="x", padx=20, pady=12)
            self.idiom_var = tk.StringVar(value="…")
            self.pinyin_var = tk.StringVar(value="")
            self.explain_var = tk.StringVar(value="")
            tk.Label(card, textvariable=self.idiom_var, font=(FONT, 34, "bold"),
                     fg=HEADER_FG, bg=CARD_BG).pack(pady=(16, 4))
            tk.Label(card, textvariable=self.pinyin_var, font=(FONT, 13),
                     fg=ACCENT, bg=CARD_BG).pack()
            tk.Label(card, textvariable=self.explain_var, font=(FONT, 12),
                     fg="#33594A", bg=CARD_BG, wraplength=620, justify="center").pack(pady=(6, 14))

            # 对局记录
            log_frame = tk.Frame(root, bg=BG)
            log_frame.pack(fill="both", expand=True, padx=20)
            self.log = tk.Text(log_frame, height=8, wrap="word", font=(FONT, 12),
                               bg=CARD_BG, fg=INK, relief="flat", spacing3=3,
                               insertbackground=ACCENT,
                               highlightbackground=BORDER, highlightthickness=1,
                               padx=12, pady=10, state="disabled")
            self.log.tag_configure("warn", foreground=WARN)
            self.log.tag_configure("ok", foreground=OK)
            self.log.tag_configure("sys", foreground=MUTED)
            sb = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
            self.log.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            self.log.pack(side="left", fill="both", expand=True)

            # 输入区
            inp = tk.Frame(root, bg=BG)
            inp.pack(fill="x", padx=20, pady=(12, 0))
            self.entry = ttk.Entry(inp, style="Wzz.TEntry", state="disabled")
            self.entry.pack(side="left", fill="x", expand=True)
            self.entry.bind("<Return>", lambda _e: self.submit())
            self.btn_submit = ttk.Button(inp, text="接龙", style="WzzAccent.TButton",
                                         command=self.submit, state="disabled")
            self.btn_submit.pack(side="left", padx=(10, 0))

            # 操作按钮
            ops = tk.Frame(root, bg=BG)
            ops.pack(fill="x", padx=20, pady=10)
            self.btn_restart = ttk.Button(ops, text="重新开始", style="Wzz.TButton", command=self.restart)
            self.btn_restart.pack(side="left")
            self.btn_quit = ttk.Button(ops, text="认输 / 看提示", style="Wzz.TButton",
                                       command=self.give_up, state="disabled")
            self.btn_quit.pack(side="left", padx=10)
            ttk.Button(ops, text="关闭", style="Wzz.TButton", command=root.destroy).pack(side="right")

            self.status_var = tk.StringVar(value="")
            self.status_label = tk.Label(root, textvariable=self.status_var, font=(FONT, 11),
                                         fg=MUTED, bg=BG, anchor="w")
            self.status_label.pack(fill="x", padx=20, pady=(0, 12))

            self._call("cyjl", auto_launch=True)
            root.after(150, self._bring_front)

        def _bring_front(self):
            try:
                self.root.lift()
                self.root.attributes("-topmost", True)
                self.root.after(250, lambda: self.root.attributes("-topmost", False))
                self.entry.focus_set()
            except Exception:
                pass

        def _append(self, text: str, tag: str = "normal"):
            self.log.configure(state="normal")
            self.log.insert("end", text, tag)
            self.log.see("end")
            self.log.configure(state="disabled")

        def _set_status(self, text: str, color: str = MUTED):
            self.status_var.set(text)
            try:
                self.status_label.configure(fg=color)
            except tk.TclError:
                pass

        def _set_busy(self, busy: bool):
            self.busy = busy
            try:
                self.btn_submit.configure(state="disabled" if (busy or not self.active) else "normal")
                self.btn_restart.configure(state="disabled" if busy else "normal")
                self.btn_quit.configure(state="disabled" if (busy or not self.active) else "normal")
                self.entry.configure(state="disabled" if (busy or not self.active) else "normal")
            except tk.TclError:
                pass

        def _call(self, text: str, auto_launch: bool = False):
            if self.busy:
                return
            self._set_busy(True)
            self._set_status("请求本地服务…")

            def worker():
                url = "http://127.0.0.1:%d/game" % self.port
                payload = {"text": text, "session_id": self.sid}
                res = None
                err = None
                try:
                    res = http_post_json(url, payload, timeout=10.0)
                except Exception as e1:
                    err = e1
                    if auto_launch and not self.launched:
                        self.launched = True
                        self.root.after(0, lambda: self._set_status("本地 RAG 服务未启动，正在尝试拉起…"))
                        if _spawn_rag_process(self.port) is not None:
                            for _ in range(60):  # 最多等 30 秒
                                time.sleep(0.5)
                                try:
                                    http_get_json("http://127.0.0.1:%d/health" % self.port, timeout=1.0)
                                    break
                                except Exception:
                                    pass
                            try:
                                res = http_post_json(url, payload, timeout=10.0)
                                err = None
                            except Exception as e2:
                                err = e2
                try:
                    self.root.after(0, lambda: self._on_response(res, err))
                except tk.TclError:
                    pass

            threading.Thread(target=worker, daemon=True, name="wzz-game-call").start()

        def _on_response(self, res, err):
            self._set_busy(False)
            if err is not None or not isinstance(res, dict):
                self._append("本地 RAG 服务暂不可用（%s）。请右键托盘选「检查 / 拉起本地 RAG 服务」，"
                             "或双击项目根目录 start.bat，然后点击「重新开始」。\n" % (
                                 type(err).__name__ if err else "空响应"), "warn")
                self._set_status("服务未就绪", WARN)
                return

            event = str(res.get("event") or "")
            message = str(res.get("message") or "")
            tag = "warn" if event == "user_wrong" else ("ok" if event in ("ai_give_up", "gg") else "normal")
            self._append(message + "\n\n", tag)

            idiom = str(res.get("ai_idiom") or "")
            if idiom:
                self.idiom_var.set(idiom)
                self.pinyin_var.set(str(res.get("pinyin") or ""))
                self.explain_var.set(str(res.get("explanation") or ""))
            elif event == "gg":
                self.idiom_var.set("对局结束")
                self.pinyin_var.set("")
                self.explain_var.set("最后一轮 AI 成语：" + str(res.get("last_ai_idiom") or "—"))

            self.active = bool(res.get("active"))
            self.round_var.set("第 %d 轮" % int(res.get("round") or 0))
            if self.active and res.get("expected_char"):
                self.expected_var.set("需接末字：「%s」（%s） · 同字或同音" % (
                    res.get("expected_char"), res.get("expected_pinyin") or ""))
            elif self.active:
                self.expected_var.set("请继续接龙…")
            else:
                self.expected_var.set("对局已结束 · 点「重新开始」再来一局")

            self._set_busy(False)
            self._set_status("本地服务已连接", OK)
            if self.active:
                self.entry.delete(0, "end")
                try:
                    self.entry.focus_set()
                except tk.TclError:
                    pass

        def submit(self):
            if not self.active or self.busy:
                return
            text = self.entry.get().strip()
            if not text:
                return
            self.entry.delete(0, "end")
            self._call(text)

        def restart(self):
            self._call("cyjl", auto_launch=True)

        def give_up(self):
            if self.active and not self.busy:
                self._call("gg")

    root = tk.Tk()
    GameWindow(root)
    root.mainloop()
    return 0


def selftest() -> int:
    cfg = load_settings()
    port = resolve_port(cfg)
    ok = True
    print("user_dir =", user_dir())
    print("settings =", json.dumps(cfg, ensure_ascii=False))
    print("port =", port)
    print("rag_root =", find_rag_root())
    for key in ("hotkey_rewrite", "hotkey_clipboard"):
        parsed = parse_hotkey(str(cfg.get(key) or ""))
        print("%s = %s -> %s" % (key, cfg.get(key), "OK" if parsed else "INVALID"))
        ok = ok and parsed is not None
    try:
        h = http_get_json("http://127.0.0.1:%d/health" % port, timeout=3.0)
        print("health =", h.get("status"), "configured =", h.get("configured"), "index_ready =", h.get("index_ready"))
    except Exception as exc:
        print("health = ERR", type(exc).__name__)
        ok = False
    print("RESULT =", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()
    if "--version" in argv:
        print("%s %s" % (APP_NAME, VERSION))
        return 0
    if "--game" in argv:
        port = resolve_port(load_settings())
        if "--port" in argv:
            try:
                port = int(argv[argv.index("--port") + 1])
            except (ValueError, IndexError):
                pass
        return run_game_window(port)
    app = ToolApp()
    try:
        app.run()
    except Exception as exc:
        LOG.error("托盘主循环异常退出：%s", type(exc).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
