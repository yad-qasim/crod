'''Clash of Clans / Google Play Games window control for unattended runs.

The bot needs the CROSVM game surface composited to capture it — a minimized or
collapsed window yields black frames. These helpers launch the game, restore a
minimized/undersized window, and close it cleanly.
'''
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import subprocess
import time
from pathlib import Path

from app.utils.logger import setup_logger

logger = setup_logger('GameWindow')

COC_TITLE_PREFIX = 'Clash of Clans'  # real title: 'Clash of Clans - <player>'
COC_SHORTCUT = (
    Path.home()
    / 'AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Google Play Games/Clash of Clans.lnk'
)

WM_CLOSE = 0x0010
SW_RESTORE = 9
SWP_SHOWWINDOW = 0x0040
MIN_USABLE_WIDTH = 1200   # below this the HUD is too small to read reliably
TARGET_W, TARGET_H = 1920, 1080

_user32 = ctypes.windll.user32
_shell32 = ctypes.windll.shell32


def _each_window(cb):
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows(enum_proc(cb), 0)


def _title(hwnd):
    n = _user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ''
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def find_window(prefix):
    '''First visible top-level window titled ``prefix*`` → ``(hwnd, pid)`` or ``(0, 0)``.'''
    found = {'hwnd': 0, 'pid': 0}

    def cb(hwnd, _):
        if not _user32.IsWindowVisible(hwnd):
            return True
        if _title(hwnd).startswith(prefix):
            found['hwnd'] = hwnd
            found['pid'] = _pid(hwnd)
            return False
        return True

    _each_window(cb)
    return found['hwnd'], found['pid']


# ---------------------------------------------------------------------------

def coc_launch():
    if not COC_SHORTCUT.is_file():
        logger.error('CoC shortcut missing: %s', COC_SHORTCUT)
        return False
    logger.info('Launching Clash of Clans')
    _shell32.ShellExecuteW(None, 'open', str(COC_SHORTCUT), None, None, 1)
    return True


def coc_find():
    hwnd, _ = find_window(COC_TITLE_PREFIX)
    return hwnd


def coc_running():
    return bool(coc_find())


def coc_wait_window(timeout_s=240):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        hwnd = coc_find()
        if hwnd:
            return hwnd
        time.sleep(4)
    return 0


def coc_ensure_visible(hwnd=0):
    '''Restore a minimized/collapsed game window and enforce a usable size.'''
    hwnd = hwnd or coc_find()
    if not hwnd:
        return False
    if _user32.IsIconic(hwnd):
        logger.info('CoC window minimized — restoring')
        _user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(1)
    rect = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = rect.right - rect.left
    if w < MIN_USABLE_WIDTH:
        logger.info('CoC window too small (%sx%s) — resizing to %sx%s',
                    w, rect.bottom - rect.top, TARGET_W, TARGET_H)
        _user32.SetWindowPos(hwnd, 0, 0, 0, TARGET_W, TARGET_H, SWP_SHOWWINDOW)
        time.sleep(1)
    return True


def coc_close(timeout_s=90):
    '''WM_CLOSE the game window; force-kill the owning process if it lingers.'''
    hwnd, pid = find_window(COC_TITLE_PREFIX)
    if not hwnd:
        return
    logger.info('Closing Clash of Clans (hwnd=%s, pid=%s)', hwnd, pid)
    _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not coc_find():
            logger.info('Clash of Clans closed')
            return
        time.sleep(5)
    logger.warning('CoC window survived WM_CLOSE — taskkill /PID %s', pid)
    subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'],
                   capture_output=True)


def ensure_coc_open(settle_s=20, timeout_s=240):
    '''Make sure the game is running and visible; returns True when its window is up.'''
    if not coc_find():
        if not coc_launch():
            return False
        hwnd = coc_wait_window(timeout_s)
        if not hwnd:
            logger.error('CoC window never appeared')
            return False
        logger.info('CoC window up; settling %ds', settle_s)
        time.sleep(settle_s)
    return coc_ensure_visible()
