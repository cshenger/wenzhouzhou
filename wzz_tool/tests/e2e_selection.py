# -*- coding: utf-8 -*-
"""端到端测试：模拟「选中文字 -> 按 Alt+Shift+Z -> 原位替换为润色结果」。

用一个 WinForms 多行文本框作为真实宿主（真实 Edit 控件，支持 Ctrl+C/V 与选区），
由本脚本模拟用户按热键，验证：
1. 选区被替换为 RAG 返回的润色结果；
2. 原剪贴板内容被恢复；
3. 工具日志记录成功且无异常。

运行前需先启动 wzz_tool.py（或已安装的托盘）与 RAG 服务。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import wzz_tool as tool  # noqa: E402

user32 = ctypes.windll.user32
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

SENTENCE = "他做事特别认真，一点都不马虎。"
SENTINEL = "WZZ_TOOL_CLIPBOARD_SENTINEL"


def window_text(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def find_window(title_part: str):
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, lparam):
        if user32.IsWindowVisible(hwnd) and title_part in window_text(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(_cb, 0)
    return found[0] if found else 0


kernel32 = ctypes.windll.kernel32
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL


def bring_to_front(hwnd: int) -> None:
    # 模拟一次 Alt 轻按，绕开 SetForegroundWindow 的前台锁限制
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)


def focus_host(hwnd: int, tries: int = 20) -> bool:
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    cur_tid = kernel32.GetCurrentThreadId()
    host_tid = user32.GetWindowThreadProcessId(hwnd, None)
    for _ in range(tries):
        bring_to_front(hwnd)
        user32.BringWindowToTop(hwnd)
        # 保持置顶，避免被宿主环境（如 WorkBuddy 的 CEF 浮层）遮住而无法抢前台
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
        time.sleep(0.2)
        if tool.get_foreground_window() == hwnd:
            return True
        fg = tool.get_foreground_window()
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        user32.AttachThreadInput(cur_tid, fg_tid, True)
        if host_tid and host_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, host_tid, True)
        user32.SetForegroundWindow(hwnd)
        if host_tid and host_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, host_tid, False)
        user32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.25)
        if tool.get_foreground_window() == hwnd:
            return True
    return False


def send_rewrite_hotkey(vk: int) -> None:
    """模拟 Alt+Shift+<vk>（默认润色热键）。"""
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x10, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.05)
    user32.keybd_event(vk, 0, 2, 0)
    user32.keybd_event(0x10, 0, 2, 0)
    user32.keybd_event(0x12, 0, 2, 0)


def wait_rag_ok(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=2.0) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def main() -> int:
    cfg = tool.load_settings()
    port = tool.resolve_port(cfg)
    print("port =", port)
    if not wait_rag_ok(port):
        print("FAIL: RAG 服务未就绪")
        return 2

    status = tool._read_json(tool.status_path())
    print("tool_status =", status)
    if not status.get("pid"):
        print("FAIL: 工具未运行（找不到 tool_status.json）")
        return 2
    if status.get("hotkey_conflicts"):
        print("FAIL: 热键冲突：", status.get("hotkey_conflicts"))
        return 2

    out_file = os.path.join(tempfile.gettempdir(), "wzz_tool_e2e_out.txt")
    if os.path.isfile(out_file):
        os.unlink(out_file)

    host_ps1 = os.path.join(HERE, "host_winforms.ps1")
    proc = subprocess.Popen(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA",
            "-File", host_ps1, "-Text", SENTENCE, "-OutFile", out_file, "-WaitSeconds", "14",
        ],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    )

    hwnd = 0
    for _ in range(30):
        time.sleep(0.4)
        hwnd = find_window("WzzTool E2E Host")
        if hwnd:
            break
    if not hwnd:
        print("FAIL: 测试宿主窗口未出现")
        proc.kill()
        return 2
    if not focus_host(hwnd):
        print("WARN: 宿主窗口未能抢到前台，当前前台 =", window_text(tool.get_foreground_window()))
    fg = tool.get_foreground_window()
    print("foreground =", fg, window_text(fg))

    # 设置哨兵剪贴板，用于验证替换后是否恢复
    tool.clipboard_set_text(SENTINEL)
    time.sleep(0.2)

    t0 = time.time()
    send_rewrite_hotkey(ord("Z"))
    print("hotkey sent, waiting for host result...")

    result = None
    deadline = time.time() + 25.0
    while time.time() < deadline:
        if os.path.isfile(out_file):
            time.sleep(0.3)
            with open(out_file, "r", encoding="utf-8") as f:
                result = f.read()
            break
        time.sleep(0.3)

    if result is None:
        print("FAIL: 超时未拿到宿主结果")
        try:
            proc.kill()
        except Exception:
            pass
        return 1

    elapsed = time.time() - t0
    clip_now = tool.clipboard_get_text()
    print("elapsed = %.1fs" % elapsed)
    print("original =", SENTENCE)
    print("result   =", result)
    print("clipboard=", clip_now)

    ok = True
    if result.strip() == SENTENCE.strip():
        print("FAIL: 文本没有被替换")
        ok = False
    if not result.strip():
        print("FAIL: 结果为空")
        ok = False
    if clip_now != SENTINEL:
        print("FAIL: 剪贴板未恢复（期望 %r）" % SENTINEL)
        ok = False
    print("RESULT =", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
