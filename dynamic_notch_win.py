import sys
import os
import re
import json
import math
import time
import atexit
import winreg
import ctypes
import ctypes.wintypes as wintypes
import shutil
import sqlite3
import tempfile
import asyncio
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
import psutil

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QObject, Signal
from PySide6.QtGui import (
    QPainter, QPainterPath, QColor, QFont, QPixmap,
    QImage, QCursor, QFontMetrics, QAction, QPen, QIcon, QTextOption
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QMenu, QSystemTrayIcon,
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QSlider, QPushButton, QCheckBox, QFrame
)

# لود کردن WinRT برای خواندن موزیک و کاور آلبوم از ویندوز
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    from winrt.windows.storage.streams import Buffer, InputStreamOptions, DataReader
    WINRT_AVAILABLE = True
except ImportError:
    WINRT_AVAILABLE = False


# ==========================================
# تنظیمات، استارت‌آپ ویندوز و قفل تک‌اجرایی
# ==========================================

APP_NAME = "DynamicNotchWin"
STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = os.path.join(os.getenv("APPDATA") or tempfile.gettempdir(), "DynamicNotch")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")


def log(msg: str):
    """چاپ امن لاگ فقط وقتی کنسول باز باشد (بدون کرش در نسخه --noconsole)"""
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def load_config() -> dict:
    default = {
        "style_mode": "top_notch",
        "suppress_windows_notifs": True,
        "hide_original": True,
        "width_ratio": 1.0,
        "height_ratio": 1.0,
        "scale": 1.0,
    }
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    if "suppress_windows_notifs" not in data and "hide_original" in data:
                        data["suppress_windows_notifs"] = bool(data["hide_original"])
                    default.update(data)
    except Exception:
        pass

    if default.get("style_mode") not in ("top_notch", "capsule"):
        default["style_mode"] = "top_notch"
    default["suppress_windows_notifs"] = bool(default.get("suppress_windows_notifs", True))
    default["hide_original"] = default["suppress_windows_notifs"]
    default["width_ratio"] = clamp(default.get("width_ratio", 1.0), 0.70, 1.60)
    default["height_ratio"] = clamp(default.get("height_ratio", 1.0), 0.75, 1.50)
    default["scale"] = clamp(default.get("scale", 1.0), 0.75, 1.50)
    return default


def save_config(cfg: dict):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_startup_command() -> str:
    """ساخت دستور دقیق اجرا برای رجیستری ویندوز (هم در حالت EXE هم در حالت اسکریپت)"""
    if getattr(sys, "frozen", False):
        return f'"{os.path.abspath(sys.executable)}"'
    py_exe = sys.executable
    pyw_exe = os.path.join(os.path.dirname(py_exe), "pythonw.exe")
    runner = pyw_exe if os.path.exists(pyw_exe) else py_exe
    return f'"{runner}" "{os.path.abspath(__file__)}"'


def is_run_at_startup() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_run_at_startup(enabled: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        log(f"[Startup] Failed to update registry: {e}")
        return False


def acquire_single_instance_lock():
    """جلوگیری از باز شدن هم‌زمان دو نسخه از برنامه"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    mutex = k32.CreateMutexW(None, False, "Local\\DynamicNotchWin_SingleInstance_v1")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return mutex


# ==========================================
# تنظیمات دقیق Win32 API (ایمن برای ویندوز 64 بیتی)
# ==========================================

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SW_HIDE = 0
SW_RESTORE = 9
SW_SHOW = 5

DWMWA_CLOAK = 13
MONITOR_DEFAULTTOPRIMARY = 0x00000001

EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_LOCATIONCHANGE = 0x800B
EVENT_OBJECT_NAMECHANGE = 0x800C
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
WM_QUIT = 0x0012

WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetDesktopWindow.argtypes = []
user32.GetDesktopWindow.restype = wintypes.HWND
user32.GetShellWindow.argtypes = []
user32.GetShellWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = wintypes.int if hasattr(wintypes, "int") else ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None

user32.PrivateExtractIconsW.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
    wintypes.UINT, wintypes.UINT
]
user32.PrivateExtractIconsW.restype = wintypes.UINT
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL

user32.SetWinEventHook.argtypes = [
    wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
    WINEVENTPROC, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD
]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.UnhookWinEvent.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = wintypes.LPARAM
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
shell32.SHQueryUserNotificationState.restype = ctypes.c_long


def _get_window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0 or length > 512:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def focus_process_main_window(target_pid: int = 0, app_name: str = ""):
    """آوردن پنجره اصلی برنامه منبع نوتیفیکیشن به جلو هنگام کلیک روی نوتیف"""
    candidates = []
    app_low = (app_name or "").lower()

    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW:
            return True
        title = _get_window_title(hwnd)
        if not title:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return True
        if target_pid and pid.value == target_pid:
            candidates.insert(0, int(hwnd))
            return False
        if app_low:
            try:
                pname = psutil.Process(pid.value).name().lower()
                if app_low in pname or app_low in title.lower():
                    candidates.append(int(hwnd))
            except Exception:
                pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(cb), 0)
        if candidates:
            hwnd = candidates[0]
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            else:
                user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ==========================================
# استخراج آیکون اصلی باکیفیت برنامه‌ها (128x128 HiDPI)
# ==========================================

KNOWN_FOLDER_GUIDS = {
    "{1ac14e77-02e7-4e5d-b744-2eb1ae5198b7}": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
    "{f38bf404-1d43-42f2-9305-67de0b28fc23}": os.environ.get("SystemRoot", r"C:\Windows"),
    "{6d809377-6af0-444b-8957-a3773f02200e}": os.environ.get("ProgramFiles", r"C:\Program Files"),
    "{7c5a40ef-a0fb-4bfc-874a-c0f2e0b9fa8e}": os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
}


class AppIconResolver:
    """استخراج مستقیم آیکون اصلی برنامه با رزولوشن بالا (۱۲۸×۱۲۸ با کانال آلفا) از منبع ویندوز"""

    PROCESS_HINTS = {
        "telegram": ("telegram.exe", "ayugram.exe", "64gram.exe", "kotatogram.exe", "unigram.exe"),
        "whatsapp": ("whatsapp.exe",),
        "discord": ("discord.exe", "vesktop.exe"),
        "chrome": ("chrome.exe",),
        "edge": ("msedge.exe",),
        "msedge": ("msedge.exe",),
        "firefox": ("firefox.exe",),
        "spotify": ("spotify.exe",),
        "steam": ("steam.exe",),
        "vscode": ("code.exe",),
        "vs code": ("code.exe",),
        "powershell": ("powershell.exe", "pwsh.exe"),
        "terminal": ("windowsterminal.exe",),
        "bale": ("bale.exe",),
        "eitaa": ("eitaa.exe",),
        "rubika": ("rubika.exe",),
        "viber": ("viber.exe",),
    }

    def __init__(self):
        self._cache: dict[str, QImage] = {}
        self._lock = threading.Lock()
        self._sys_notif_icon: QImage | None = None

    def extract_exe_icon(self, file_path: str, index: int = 0, size: int = 128) -> QImage:
        if not file_path or not os.path.exists(file_path):
            return QImage()
        key = f"exe::{file_path.lower()}::{index}::{size}"
        with self._lock:
            if key in self._cache:
                return self._cache[key]

        img = QImage()
        if file_path.lower().endswith((".png", ".jpg", ".jpeg", ".ico", ".bmp", ".webp")):
            loaded = QImage(file_path)
            if not loaded.isNull():
                img = loaded
        if img.isNull():
            hicon = wintypes.HICON(0)
            icon_id = wintypes.UINT(0)
            try:
                cnt = user32.PrivateExtractIconsW(
                    file_path, index, size, size,
                    ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0
                )
                if cnt and hicon.value:
                    img = QImage.fromHICON(hicon.value)
            except Exception:
                img = QImage()
            finally:
                if hicon.value:
                    user32.DestroyIcon(hicon)

        if not img.isNull():
            with self._lock:
                if len(self._cache) > 120:
                    self._cache.clear()
                self._cache[key] = img
        return img

    def _expand_known_folder_path(self, raw: str) -> str:
        if not raw:
            return ""
        s = raw.strip().strip('"').replace("/", "\\")
        low = s.lower()
        for guid, folder in KNOWN_FOLDER_GUIDS.items():
            if low.startswith(guid):
                s = folder + s[len(guid):]
                break
        return s

    def _lookup_aumid_registry(self, primary_id: str) -> tuple[str, str]:
        if not primary_id:
            return "", ""
        subkey = rf"Software\Classes\AppUserModelId\{primary_id}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as k:
                    disp = ""
                    icon_uri = ""
                    try:
                        disp, _ = winreg.QueryValueEx(k, "DisplayName")
                    except FileNotFoundError:
                        pass
                    try:
                        icon_uri, _ = winreg.QueryValueEx(k, "IconUri")
                    except FileNotFoundError:
                        pass
                    if disp or icon_uri:
                        return str(disp or ""), uri_to_local_path(str(icon_uri or ""))
            except Exception:
                continue
        return "", ""

    def _find_running_exe(self, primary_id: str, app_name: str) -> tuple[str, int]:
        targets = set()
        combined = f"{primary_id} {app_name}".lower()
        for key, exes in self.PROCESS_HINTS.items():
            if key in combined:
                targets.update(exes)

        token = primary_id.split("!")[-1].split("\\")[-1].split(".")[-1].lower()
        if len(token) >= 3:
            targets.add(f"{token}.exe")

        if not targets:
            return "", 0

        try:
            for proc in psutil.process_iter(["pid", "name", "exe"]):
                pname = (proc.info.get("name") or "").lower()
                if pname in targets:
                    pexe = proc.info.get("exe") or ""
                    if pexe and os.path.exists(pexe):
                        return pexe, int(proc.info["pid"])
        except Exception:
            pass
        return "", 0

    def _system_fallback_icon(self) -> QImage:
        if self._sys_notif_icon is not None:
            return self._sys_notif_icon
        imageres = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "imageres.dll")
        # آیکون ویندوز مدرن از imageres.dll
        img = self.extract_exe_icon(imageres, index=0, size=128)
        self._sys_notif_icon = img
        return img

    def resolve(self, primary_id: str = "", app_name: str = "", source_pid: int = 0) -> tuple[QImage, str, int]:
        """برمی‌گرداند: (آیکون ۱۲۸×۱۲۸ برنامه، نام تمیز برنامه، PID منبع در صورت وجود)"""
        reg_name, reg_icon = self._lookup_aumid_registry(primary_id)
        if reg_name and not reg_name.startswith("@{"):
            app_name = reg_name

        # ۱) اگر PID مستقیم از launch یا فرآیند داریم
        if source_pid > 0:
            try:
                exe_path = psutil.Process(source_pid).exe()
                img = self.extract_exe_icon(exe_path, 0, 128)
                if not img.isNull():
                    return img, app_name, source_pid
            except Exception:
                pass

        # ۲) اگر در رجیستری AUMID مسیر آیکون مستقیم ثبت شده
        if reg_icon and os.path.exists(reg_icon):
            img = self.extract_exe_icon(reg_icon, 0, 128)
            if not img.isNull():
                return img, app_name, source_pid

        # ۳) اگر خود PrimaryId مسیر فایل اجرایی است
        expanded = self._expand_known_folder_path(primary_id)
        if expanded and os.path.exists(expanded):
            img = self.extract_exe_icon(expanded, 0, 128)
            if not img.isNull():
                return img, app_name, source_pid

        # ۴) جستجو در پروسه‌های در حال اجرا (مثلاً Telegram.exe، Chrome.exe، Discord.exe)
        run_exe, found_pid = self._find_running_exe(primary_id, app_name)
        if run_exe:
            img = self.extract_exe_icon(run_exe, 0, 128)
            if not img.isNull():
                return img, app_name, (source_pid or found_pid)

        # ۵) آیکون سیستمی باکیفیت ویندوز
        return self._system_fallback_icon(), app_name, source_pid


ICON_RESOLVER = AppIconResolver()


SHELL_NON_FULLSCREEN_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "TopLevelWindowForOverflowXamlIsland",
    "Xaml_WindowedPopupClass",
    "MultitaskingViewFrame",
    "ForegroundStaging",
    "NotifyIconOverflowWindow",
    "DV2ControlHost",
}


def is_fullscreen_active(self_hwnd: int = 0) -> bool:
    """
    تشخیص دقیق فول‌اسکرین واقعی روی مانیتور اصلی (بدون مخفی شدن روی دسکتاپ وقتی آیکون‌ها هاید هستند).
    """
    try:
        fg = user32.GetForegroundWindow()
        if not fg:
            return False

        if fg == user32.GetDesktopWindow() or fg == user32.GetShellWindow():
            return False

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value == os.getpid() or pid.value == 0:
            return False

        cls = _get_window_class(fg)
        if cls in SHELL_NON_FULLSCREEN_CLASSES:
            return False

        state = ctypes.c_int(0)
        res = shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if res == 0 and state.value in (3, 4):
            return True

        if user32.IsIconic(fg) or not user32.IsWindowVisible(fg):
            return False

        fg_mon = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTOPRIMARY)
        target_mon = (
            user32.MonitorFromWindow(self_hwnd, MONITOR_DEFAULTTOPRIMARY)
            if self_hwnd else user32.MonitorFromWindow(None, MONITOR_DEFAULTTOPRIMARY)
        )
        if not fg_mon or not target_mon or fg_mon != target_mon:
            return False

        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(fg_mon, ctypes.byref(mi)):
            return False

        rect = wintypes.RECT()
        if not user32.GetWindowRect(fg, ctypes.byref(rect)):
            return False

        mon = mi.rcMonitor
        mon_w = mon.right - mon.left
        mon_h = mon.bottom - mon.top
        win_w = rect.right - rect.left
        win_h = rect.bottom - rect.top

        return (
            rect.left <= mon.left + 1
            and rect.top <= mon.top + 1
            and rect.right >= mon.right - 1
            and rect.bottom >= mon.bottom - 1
            and win_w >= mon_w - 2
            and win_h >= mon_h - 2
        )
    except Exception:
        return False


def send_global_media_key(cmd: str):
    vk_map = {"toggle": 0xB3, "next": 0xB0, "prev": 0xB1}
    vk = vk_map.get(cmd)
    if not vk:
        return
    try:
        user32.keybd_event(vk, 0, 0x0001, 0)
        user32.keybd_event(vk, 0, 0x0001 | 0x0002, 0)
    except Exception:
        pass


def scan_desktop_players() -> dict | None:
    found = None
    suffix_players = [
        (" - MusicBee", "MusicBee"),
        (" - VLC media player", "VLC"),
        (" - PotPlayer", "PotPlayer"),
        (" - foobar2000", "foobar2000"),
        (" [foobar2000]", "foobar2000"),
        (" - MPC-HC", "MPC-HC"),
        (" - MPC-BE", "MPC-BE"),
        (" - KMPlayer", "KMPlayer"),
    ]

    def enum_cb(hwnd, _lparam):
        nonlocal found
        win_title = _get_window_title(hwnd)
        if not win_title or len(win_title) > 300:
            return True

        for suffix, player_name in suffix_players:
            if win_title.endswith(suffix):
                raw = win_title[:-len(suffix)].strip()
                if not raw or raw.lower() == player_name.lower():
                    return True
                playing = True
                for pause_tag in ("[Paused]", "(Paused)", "- Paused"):
                    if pause_tag.lower() in raw.lower():
                        playing = False
                        raw = raw.replace(pause_tag, "").strip()
                if " - " in raw:
                    parts = [p.strip() for p in raw.split(" - ", 1)]
                    title, artist = parts[0], parts[1]
                else:
                    title, artist = raw, player_name
                found = {
                    "active": True, "playing": playing,
                    "title": title, "artist": artist, "art": b"", "source": "desktop"
                }
                return False

        if _get_window_class(hwnd) == "TAIMPMainForm" and win_title.lower() != "aimp":
            if " - " in win_title:
                artist, title = [p.strip() for p in win_title.split(" - ", 1)]
            else:
                title, artist = win_title, "AIMP"
            found = {
                "active": True, "playing": True,
                "title": title, "artist": artist, "art": b"", "source": "desktop"
            }
            return False
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    except Exception:
        pass
    return found


def is_rtl(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" for ch in text)


def uri_to_local_path(src: str) -> str:
    if not src:
        return ""
    src = src.strip()
    if src.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(src)
        path = urllib.parse.unquote(parsed.path)
        if len(path) > 2 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return path.replace("/", "\\")
    return src


def make_hidpi_pixmap(img: QImage, logical_w: float, logical_h: float, dpr: float) -> QPixmap:
    """تبدیل تصویر منبع به QPixmap شارپ با رزولوشن فیزیکی دقیق مانیتور (بدون تاری)"""
    if img.isNull() or logical_w <= 1 or logical_h <= 1:
        return QPixmap()
    dpr = max(1.0, float(dpr))
    px_w = max(1, int(round(logical_w * dpr)))
    px_h = max(1, int(round(logical_h * dpr)))
    scaled = img.scaled(
        px_w, px_h,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    # برش دقیق وسط در صورت اختلاف نسبت ابعاد
    if scaled.width() != px_w or scaled.height() != px_h:
        ox = max(0, (scaled.width() - px_w) // 2)
        oy = max(0, (scaled.height() - px_h) // 2)
        scaled = scaled.copy(ox, oy, px_w, px_h)
    pix = QPixmap.fromImage(scaled)
    pix.setDevicePixelRatio(dpr)
    return pix


# ==========================================
# آیکون اختصاصی برنامه (رندر برداری در هر سایزی)
# ==========================================

def render_app_icon(size: int) -> QImage:
    """آیکون DynamicNotch: کاشی گرد تیره به سبک macOS با یک Dynamic Island باز شده در بالای آن"""
    from PySide6.QtGui import QLinearGradient, QRadialGradient

    s = float(size)
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    small = size <= 24
    margin = 0.0 if small else s * 0.06
    tile = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)
    radius = tile.width() * 0.225

    # کاشی پس‌زمینه با گرادیان تیره
    bg = QLinearGradient(tile.topLeft(), tile.bottomRight())
    bg.setColorAt(0.0, QColor("#2E3445"))
    bg.setColorAt(0.55, QColor("#14161D"))
    bg.setColorAt(1.0, QColor("#07080B"))
    tile_path = QPainterPath()
    tile_path.addRoundedRect(tile, radius, radius)
    p.fillPath(tile_path, bg)

    p.save()
    p.setClipPath(tile_path)

    # درخشش رنگی ملایم زیر ناچ
    if not small:
        glow = QRadialGradient(QPointF(tile.center().x(), tile.top() + tile.height() * 0.40), tile.width() * 0.62)
        glow.setColorAt(0.0, QColor(10, 132, 255, 120))
        glow.setColorAt(0.45, QColor(94, 92, 230, 55))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(tile, glow)

    # Dynamic Island
    pill_w = tile.width() * (0.80 if small else 0.72)
    pill_h = tile.height() * (0.40 if small else 0.27)
    pill = QRectF(
        tile.center().x() - pill_w / 2.0,
        tile.top() + tile.height() * (0.30 if small else 0.22),
        pill_w, pill_h,
    )
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0))
    p.drawRoundedRect(pill, pill_h / 2.0, pill_h / 2.0)
    if size >= 32:
        p.setPen(QPen(QColor(255, 255, 255, 38), max(1.0, s / 256.0)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pill, pill_h / 2.0, pill_h / 2.0)

    if size >= 32:
        # آواتار گرد (سمت چپ)
        av_d = pill_h * 0.64
        av = QRectF(pill.left() + (pill_h - av_d) / 2.0 + pill_h * 0.06, pill.center().y() - av_d / 2.0, av_d, av_d)
        ag = QLinearGradient(av.topLeft(), av.bottomRight())
        ag.setColorAt(0.0, QColor("#5AC8FA"))
        ag.setColorAt(1.0, QColor("#0A84FF"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ag)
        p.drawEllipse(av)

        # خطوط متن
        if size >= 48:
            tx = av.right() + pill_h * 0.22
            line_h = pill_h * 0.12
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawRoundedRect(QRectF(tx, pill.center().y() - line_h * 1.6, pill_w * 0.20, line_h), line_h / 2, line_h / 2)
            p.setBrush(QColor(255, 255, 255, 120))
            p.drawRoundedRect(QRectF(tx, pill.center().y() + line_h * 0.6, pill_w * 0.13, line_h), line_h / 2, line_h / 2)

        # ویژوالایزر سبز (سمت راست)
        bar_w = pill_h * 0.075
        gap = bar_w * 0.9
        heights = (0.26, 0.48, 0.34, 0.54)
        total = len(heights) * bar_w + (len(heights) - 1) * gap
        bx = pill.right() - pill_h * 0.40 - total
        p.setBrush(QColor("#30D158"))
        for i, hf in enumerate(heights):
            bh = pill_h * hf
            p.drawRoundedRect(QRectF(bx + i * (bar_w + gap), pill.center().y() - bh / 2.0, bar_w, bh), bar_w / 2, bar_w / 2)

    # کارت محو نوتیفیکیشن زیر ناچ
    if size >= 48:
        card = QRectF(tile.left() + tile.width() * 0.17, pill.bottom() + tile.height() * 0.13,
                      tile.width() * 0.66, tile.height() * 0.30)
        cg = QLinearGradient(card.topLeft(), card.bottomLeft())
        cg.setColorAt(0.0, QColor(255, 255, 255, 34))
        cg.setColorAt(1.0, QColor(255, 255, 255, 8))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(cg)
        p.drawRoundedRect(card, card.height() * 0.24, card.height() * 0.24)
        lh = card.height() * 0.11
        p.setBrush(QColor(255, 255, 255, 70))
        p.drawRoundedRect(QRectF(card.left() + card.width() * 0.10, card.top() + card.height() * 0.30, card.width() * 0.55, lh), lh / 2, lh / 2)
        p.setBrush(QColor(255, 255, 255, 38))
        p.drawRoundedRect(QRectF(card.left() + card.width() * 0.10, card.top() + card.height() * 0.58, card.width() * 0.38, lh), lh / 2, lh / 2)

    p.restore()

    # حاشیه ظریف کاشی
    if not small:
        p.setPen(QPen(QColor(255, 255, 255, 30), max(1.0, s / 200.0)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(tile.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    p.end()
    return img


def build_app_qicon() -> QIcon:
    icon = QIcon()
    for sz in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render_app_icon(sz)))
    return icon


def write_ico_file(path: str, sizes=(16, 20, 24, 32, 40, 48, 64, 128, 256)):
    """ساخت فایل .ico چندسایزی (PNG-compressed، استاندارد ویندوز ویستا به بعد) بدون نیاز به Pillow"""
    import struct
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    blobs = []
    for sz in sizes:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        render_app_icon(sz).save(buf, "PNG")
        buf.close()
        blobs.append((sz, bytes(ba.data())))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = b""
    for sz, data in blobs:
        dim = 0 if sz >= 256 else sz
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    with open(path, "wb") as f:
        f.write(header + entries + b"".join(d for _, d in blobs))


# ==========================================
# موتور فیزیک فنری
# ==========================================

class SpringValue:
    def __init__(self, initial: float, stiffness: float = 280.0, damping: float = 22.0):
        self.value = float(initial)
        self.target = float(initial)
        self.velocity = 0.0
        self.stiffness = stiffness
        self.damping = damping

    def step(self, dt: float) -> bool:
        force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
        self.velocity += force * dt
        self.value += self.velocity * dt
        if abs(self.value - self.target) < 0.05 and abs(self.velocity) < 0.05:
            self.value = self.target
            self.velocity = 0.0
            return False
        return True


# ==========================================
# مسدودکننده آنی بنر نوتیفیکیشن ویندوز
# ==========================================

class WindowsNotificationSuppressor:
    """
    مخفی کردن فوری پنجره بنر Toast ویندوز (ShellExperienceHost) با SetWinEventHook + DWM Cloak
    بدون فعال کردن Focus Assist / Do Not Disturb تا همه برنامه‌ها (مثل تلگرام و کروم)
    نوتیفیکیشن اصلی و باکیفیت خود را به سرویس نوتیفیکیشن ویندوز ارسال کنند.
    """

    EXCLUDED_SHELL_TITLES = {
        "notification center",
        "action center",
        "control center",
        "quick settings",
        "start",
        "search",
        "jump list",
        "clock",
        "calendar",
        "volume control",
        "network connections",
        "windows shell experience host",
    }

    def __init__(self, enabled: bool = True):
        self._enabled = bool(enabled)
        self._running = False
        self._hook_tid = 0
        self._pid_cache = {}
        self._hook_proc = None
        self._cloaked_hwnds: set[int] = set()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        if self._enabled:
            self.sweep_existing_toasts()
        else:
            self._uncloak_all()

    def start(self):
        if self._running:
            return
        self._running = True
        if self._enabled:
            self.sweep_existing_toasts()
        threading.Thread(target=self._hook_loop, daemon=True).start()
        threading.Thread(target=self._sweep_loop, daemon=True).start()

    def stop(self):
        self._running = False
        self._uncloak_all()
        if self._hook_tid:
            try:
                user32.PostThreadMessageW(self._hook_tid, WM_QUIT, 0, 0)
            except Exception:
                pass

    def _uncloak_all(self):
        cloak_off = ctypes.c_int(0)
        for hwnd in list(self._cloaked_hwnds):
            try:
                if user32.IsWindow(hwnd):
                    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_CLOAK, ctypes.byref(cloak_off), ctypes.sizeof(cloak_off))
            except Exception:
                pass
        self._cloaked_hwnds.clear()

    def _get_proc_name(self, pid: int) -> str:
        if pid in self._pid_cache:
            return self._pid_cache[pid]
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:
            name = ""
        if len(self._pid_cache) > 400:
            self._pid_cache.clear()
        self._pid_cache[pid] = name
        return name

    def _is_native_toast_hwnd(self, hwnd: int) -> bool:
        if not hwnd or not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
            return False

        if _get_window_class(hwnd) != "Windows.UI.Core.CoreWindow":
            return False

        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if not (ex_style & WS_EX_TOPMOST):
            return False

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return False

        if self._get_proc_name(pid.value) != "shellexperiencehost.exe":
            return False

        title = _get_window_title(hwnd)
        low_title = title.lower()
        if not low_title or low_title in self.EXCLUDED_SHELL_TITLES:
            return False

        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        screen_h = max(600, user32.GetSystemMetrics(1))

        if not (240 <= w <= 560 and 50 <= h <= 420):
            return False
        if h >= screen_h * 0.55:
            return False

        return ("notification" in low_title) or ("اعلان" in low_title)

    def _suppress_hwnd(self, hwnd: int):
        if not self._enabled:
            return
        if self._is_native_toast_hwnd(hwnd):
            cloak_on = ctypes.c_int(1)
            dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_CLOAK, ctypes.byref(cloak_on), ctypes.sizeof(cloak_on))
            user32.ShowWindow(hwnd, SW_HIDE)
            self._cloaked_hwnds.add(hwnd)

    def sweep_existing_toasts(self):
        if not self._enabled:
            return

        def cb(hwnd, _lp):
            self._suppress_hwnd(int(hwnd))
            return True

        try:
            user32.EnumWindows(WNDENUMPROC(cb), 0)
        except Exception:
            pass

    def _sweep_loop(self):
        while self._running:
            time.sleep(0.08)
            if self._enabled:
                self.sweep_existing_toasts()

    def _hook_loop(self):
        self._hook_tid = kernel32.GetCurrentThreadId()

        def win_event_cb(_hook, _event, hwnd, id_object, _id_child, _thread, _time):
            if not self._enabled or id_object != 0 or not hwnd:
                return
            self._suppress_hwnd(int(hwnd))

        self._hook_proc = WINEVENTPROC(win_event_cb)
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        hooks = [
            user32.SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_SHOW, 0, self._hook_proc, 0, 0, flags),
            user32.SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_NAMECHANGE, 0, self._hook_proc, 0, 0, flags),
        ]

        msg = wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        for h in hooks:
            if h:
                user32.UnhookWinEvent(h)


# ==========================================
# مدیریت پاپ‌آپ‌های غیرنیتیو (بدون اسکرین‌شات بی‌کیفیت!)
# ==========================================

class CustomPopupGuardWorker(QObject):
    """
    اگر برنامه‌ای مثل تلگرام روی حالت پاپ‌آپ اختصاصی خودش باشد (و Windows notifications در تنظیماتش خاموش باشد)،
    به جای گرفتن عکس بی‌کیفیت از پنجره پاپ‌آپ، پاپ‌آپ گوشه صفحه را می‌بندد و نوتیفیکیشن برداری و شارپ
    با آیکون اصلی ۱۲۸×۱۲۸ همان برنامه نمایش می‌دهد.
    """
    custom_popup_detected = Signal(dict)

    TARGET_APPS = {
        "telegram.exe": "Telegram",
        "ayugram.exe": "AyuGram",
        "kotatogram.exe": "Kotatogram",
        "64gram.exe": "64Gram",
        "unigram.exe": "Unigram",
        "discord.exe": "Discord",
        "vesktop.exe": "Discord",
        "steam.exe": "Steam",
        "steamwebhelper.exe": "Steam",
        "whatsapp.exe": "WhatsApp",
        "viber.exe": "Viber",
        "bale.exe": "Bale",
        "eitaa.exe": "Eitaa",
        "rubika.exe": "Rubika",
    }

    def __init__(self, hide_original: bool = True):
        super().__init__()
        self._running = True
        self.hide_original = hide_original
        self._my_pid = os.getpid()
        self._pid_cache = {}
        self._seen_hwnds = set()
        self._hinted_apps = set()

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _get_proc_name(self, pid: int) -> str:
        if pid in self._pid_cache:
            return self._pid_cache[pid]
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:
            name = ""
        if len(self._pid_cache) > 400:
            self._pid_cache.clear()
        self._pid_cache[pid] = name
        return name

    def _scan_popups(self) -> list[tuple[int, str, int]]:
        hits = []

        def cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True

            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (ex_style & WS_EX_TOPMOST):
                return True
            if not (ex_style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)):
                return True

            style = user32.GetWindowLongW(hwnd, GWL_STYLE)
            if style & WS_CAPTION:
                return True

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == self._my_pid or pid.value == 0:
                return True

            proc_name = self._get_proc_name(pid.value)
            app_label = self.TARGET_APPS.get(proc_name)
            if not app_label:
                return True

            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w = rect.right - rect.left
            h = rect.bottom - rect.top

            if not (190 <= w <= 620 and 52 <= h <= 230):
                return True
            if w < h * 1.35:
                return True

            hits.append((int(hwnd), app_label, int(pid.value)))
            return True

        try:
            user32.EnumWindows(WNDENUMPROC(cb), 0)
        except Exception:
            pass
        return hits

    def _loop(self):
        for hwnd, _, _ in self._scan_popups():
            self._seen_hwnds.add(hwnd)

        while self._running:
            time.sleep(0.14)
            current = self._scan_popups()
            current_hwnds = {h for h, _, _ in current}
            self._seen_hwnds &= current_hwnds

            for hwnd, app_label, pid in current:
                if hwnd in self._seen_hwnds:
                    continue
                self._seen_hwnds.add(hwnd)

                if self.hide_original:
                    user32.ShowWindow(hwnd, SW_HIDE)
                    user32.SetWindowPos(
                        hwnd, 0, -4000, -4000, 0, 0,
                        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                    )

                app_icon, resolved_name, _ = ICON_RESOLVER.resolve(
                    primary_id="", app_name=app_label, source_pid=pid
                )
                first_hint = app_label not in self._hinted_apps
                self._hinted_apps.add(app_label)
                body = (
                    f"Turn on Windows notifications in {app_label} settings to see the full message and avatar."
                    if first_hint else "New notification received (click to open)"
                )
                self.custom_popup_detected.emit({
                    "app": resolved_name or app_label,
                    "title": f"New message in {resolved_name or app_label}",
                    "body": body,
                    "avatar_image": QImage(),
                    "avatar_circle": False,
                    "hero_image": QImage(),
                    "app_icon": app_icon,
                    "source_pid": pid,
                    "from_custom_fallback": True,
                })

    def stop(self):
        self._running = False


# ==========================================
# ورکر موزیک (WinRT + پلیرهای دسکتاپ)
# ==========================================

class MediaWorker(QObject):
    media_updated = Signal(dict)

    def __init__(self):
        super().__init__()
        self._loop = None
        self._session = None
        self._active_source = None
        self._running = True
        self._last_track_key = ""
        self._cached_art = b""
        self._art_retries = 0

    def start(self):
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._poll_media())

    async def _poll_media(self):
        manager = None
        if WINRT_AVAILABLE:
            try:
                manager = await MediaManager.request_async()
            except Exception:
                manager = None

        while self._running:
            try:
                emitted = False
                best_winrt_session = None
                fallback_winrt_session = None

                if manager:
                    for s in manager.get_sessions():
                        try:
                            if s.get_playback_info().playback_status == PlaybackStatus.PLAYING:
                                best_winrt_session = s
                                break
                        except Exception:
                            continue
                    if not best_winrt_session:
                        fallback_winrt_session = manager.get_current_session()

                if best_winrt_session:
                    emitted = await self._emit_winrt(best_winrt_session, True)

                if not emitted:
                    desktop_data = scan_desktop_players()
                    if desktop_data:
                        self._session = None
                        self._active_source = "desktop"
                        self._last_track_key = ""
                        self._cached_art = b""
                        self.media_updated.emit(desktop_data)
                        emitted = True

                if not emitted and fallback_winrt_session:
                    info = fallback_winrt_session.get_playback_info()
                    emitted = await self._emit_winrt(
                        fallback_winrt_session,
                        info.playback_status == PlaybackStatus.PLAYING
                    )

                if not emitted:
                    self._session = None
                    self._active_source = None
                    self._last_track_key = ""
                    self._cached_art = b""
                    self._art_retries = 0
                    self.media_updated.emit({
                        "active": False, "playing": False,
                        "title": "", "artist": "", "art": b"", "source": None
                    })
            except Exception:
                pass
            await asyncio.sleep(0.45)

    async def _emit_winrt(self, session, is_playing: bool) -> bool:
        try:
            props = await session.try_get_media_properties_async()
            title = (props.title or "").strip()
            artist = (props.artist or "").strip()
            if not title:
                return False

            track_key = f"{title}::{artist}"
            if track_key != self._last_track_key or (not self._cached_art and self._art_retries < 4):
                if track_key != self._last_track_key:
                    self._last_track_key = track_key
                    self._cached_art = b""
                    self._art_retries = 0
                art = await self._read_thumbnail(props.thumbnail)
                if art:
                    self._cached_art = art
                else:
                    self._art_retries += 1

            self._session = session
            self._active_source = "winrt"
            self.media_updated.emit({
                "active": True, "playing": is_playing,
                "title": title, "artist": artist or "Unknown Artist",
                "art": self._cached_art, "source": "winrt",
            })
            return True
        except Exception:
            return False

    async def _read_thumbnail(self, thumb_ref) -> bytes:
        if not thumb_ref:
            return b""
        try:
            stream = await thumb_ref.open_read_async()
            size = int(stream.size)
            if size <= 0 or size > 8_000_000:
                return b""
            try:
                stream.seek(0)
                reader = DataReader(stream)
                loaded = await reader.load_async(size)
                if loaded > 0:
                    arr = bytearray(loaded)
                    reader.read_bytes(arr)
                    return bytes(arr)
            except Exception:
                pass
            try:
                stream.seek(0)
                buf = Buffer(size)
                res = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
                data = bytes(memoryview(res))
                if data:
                    return data
            except Exception:
                pass
        except Exception:
            pass
        return b""

    def send_command(self, cmd: str):
        if self._active_source == "winrt" and self._loop and self._session:
            async def _exec():
                try:
                    if cmd == "toggle":
                        await self._session.try_toggle_play_pause_async()
                    elif cmd == "next":
                        await self._session.try_skip_next_async()
                    elif cmd == "prev":
                        await self._session.try_skip_previous_async()
                except Exception:
                    send_global_media_key(cmd)
            asyncio.run_coroutine_threadsafe(_exec(), self._loop)
        else:
            send_global_media_key(cmd)

    def stop(self):
        self._running = False


# ==========================================
# ورکر نوتیفیکیشن‌های اصلی از منبع ویندوز (wpndatabase.db)
# ==========================================

class NotificationWorker(QObject):
    notification_received = Signal(dict)

    def __init__(self):
        super().__init__()
        self._running = True
        self._db_path = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
        self._tmp_dir = os.path.join(tempfile.gettempdir(), "dynamic_notch_wpn")
        self._last_arrival = 0
        self._seen_keys: deque[tuple[int, int]] = deque(maxlen=64)

    def start(self):
        threading.Thread(target=self._watch_loop, daemon=True).start()

    def _query_db(self, sql: str, params=()):
        try:
            conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True, timeout=0.35)
            rows = conn.execute(sql, params).fetchall()
            conn.close()
            return rows
        except Exception:
            pass

        try:
            os.makedirs(self._tmp_dir, exist_ok=True)
            dst_db = os.path.join(self._tmp_dir, "wpn.db")
            dst_shm = dst_db + "-shm"
            if os.path.exists(dst_shm):
                try:
                    os.remove(dst_shm)
                except OSError:
                    pass
            for suffix in ("", "-wal"):
                src = self._db_path + suffix
                dst = dst_db + suffix
                if os.path.exists(src):
                    shutil.copy2(src, dst)
                elif os.path.exists(dst):
                    os.remove(dst)
            conn = sqlite3.connect(dst_db, timeout=0.5)
            rows = conn.execute(sql, params).fetchall()
            conn.close()
            return rows
        except Exception:
            return []

    def _clean_app_name(self, primary_id: str, display_name: str = "") -> str:
        if display_name and display_name.strip() and not display_name.strip().startswith("@{"):
            return display_name.strip()[:24]
        if not primary_id:
            return "Windows"
        low = primary_id.lower()
        for key, label in [
            ("telegram", "Telegram"), ("whatsapp", "WhatsApp"), ("discord", "Discord"),
            ("chrome", "Chrome"), ("msedge", "Edge"), ("firefox", "Firefox"),
            ("spotify", "Spotify"), ("steam", "Steam"), ("outlook", "Outlook"),
            ("mail", "Mail"), ("security", "Windows Security"), ("snipping", "Snipping Tool"),
            ("powershell", "PowerShell"), ("terminal", "Terminal"), ("code", "VS Code"),
            ("startupapp", "Windows Startup"), ("explorer", "File Explorer"),
        ]:
            if key in low:
                return label
        name = primary_id.split("!")[-1].split("\\")[-1].split("_")[0]
        if name.lower().endswith(".exe"):
            name = name[:-4]
        if "." in name:
            name = name.split(".")[-1]
        return name[:22] or "Windows"

    def _load_image_retry(self, local_path: str) -> QImage:
        """لود فوری تصویر باکیفیت اصلی در حافظه قبل از پاک شدن احتمالی فایل موقت"""
        if not local_path:
            return QImage()
        for _ in range(3):
            if os.path.exists(local_path):
                img = QImage(local_path)
                if not img.isNull():
                    return img.copy()
            time.sleep(0.03)
        return QImage()

    def _parse_payload(self, payload) -> dict:
        result = {
            "title": "",
            "body": "",
            "avatar_image": QImage(),
            "avatar_circle": False,
            "hero_image": QImage(),
            "source_pid": 0,
        }
        if not payload:
            return result

        xml_str = payload.decode("utf-8", errors="ignore") if isinstance(payload, (bytes, bytearray)) else str(payload)
        try:
            root = ET.fromstring(xml_str)
            launch_attr = root.attrib.get("launch", "")
            if launch_attr:
                m = re.search(r"(?:^|[?&;])pid=(\d+)", launch_attr)
                if m:
                    result["source_pid"] = int(m.group(1))

            texts = []
            for elem in root.iter():
                tag = elem.tag.lower().split("}")[-1]
                if tag == "text" and elem.text:
                    # نادیده گرفتن متن‌های attribution کوچک پایین در صورت وجود متن اصلی
                    if elem.attrib.get("placement", "").lower() == "attribution" and len(texts) >= 2:
                        continue
                    t = elem.text.strip()
                    if t:
                        texts.append(t)
                elif tag == "image":
                    local = uri_to_local_path(elem.attrib.get("src", ""))
                    if not local:
                        continue
                    placement = elem.attrib.get("placement", "").lower()
                    crop = elem.attrib.get("hint-crop", "").lower()
                    img = self._load_image_retry(local)
                    if img.isNull():
                        continue
                    if placement == "applogooverride" or (result["avatar_image"].isNull() and placement != "hero"):
                        if placement == "applogooverride":
                            result["avatar_image"] = img
                            result["avatar_circle"] = (crop == "circle")
                        elif result["hero_image"].isNull():
                            result["hero_image"] = img
                    elif result["hero_image"].isNull():
                        result["hero_image"] = img

            if texts:
                result["title"] = texts[0]
                if len(texts) > 1:
                    result["body"] = "\n".join(texts[1:3])
        except Exception:
            pass
        return result

    def _watch_loop(self):
        if not os.path.exists(self._db_path):
            return
        init_rows = self._query_db("SELECT MAX(ArrivalTime) FROM Notification")
        if init_rows and init_rows[0][0] is not None:
            self._last_arrival = int(init_rows[0][0])
        else:
            # تبدیل زمان فعلی به Windows FILETIME
            self._last_arrival = int((time.time() + 11644473600.0) * 1e7)
        log(f"[Notif] Watching Windows notification source (ArrivalTime: {self._last_arrival})")

        while self._running:
            time.sleep(0.18)
            rows = self._query_db(
                """
                SELECT n.Id, n.Type, n.Payload, n.ArrivalTime, h.PrimaryId,
                       (SELECT ha.AssetValue FROM HandlerAssets ha
                        WHERE ha.HandlerId = n.HandlerId AND ha.AssetKey = 'DisplayName'
                        LIMIT 1) AS DisplayName
                FROM Notification n
                LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId
                WHERE n.ArrivalTime > ? AND n.Payload IS NOT NULL
                ORDER BY n.ArrivalTime ASC, n.Id ASC
                """,
                (self._last_arrival,),
            )
            for nid, ntype, payload, arrival_time, primary_id, display_name in rows:
                nid_int = int(nid)
                arr_int = int(arrival_time or 0)
                if arr_int > self._last_arrival:
                    self._last_arrival = arr_int

                dedup_key = (nid_int, arr_int)
                if dedup_key in self._seen_keys:
                    continue
                self._seen_keys.append(dedup_key)

                if ntype and str(ntype).lower() not in ("toast", ""):
                    continue

                parsed = self._parse_payload(payload)
                if parsed["title"] or parsed["body"]:
                    base_name = self._clean_app_name(primary_id or "", display_name or "")
                    app_icon, resolved_name, resolved_pid = ICON_RESOLVER.resolve(
                        primary_id=primary_id or "",
                        app_name=base_name,
                        source_pid=parsed["source_pid"],
                    )
                    final_app = resolved_name or base_name
                    log(f"[Notif] Notification -> [{final_app}] {parsed['title']}")
                    self.notification_received.emit({
                        "app": final_app,
                        "title": parsed["title"] or final_app,
                        "body": parsed["body"],
                        "avatar_image": parsed["avatar_image"],
                        "avatar_circle": parsed["avatar_circle"],
                        "hero_image": parsed["hero_image"],
                        "app_icon": app_icon,
                        "source_pid": resolved_pid,
                        "from_custom_fallback": False,
                    })

    def stop(self):
        self._running = False


# ==========================================
# دیالوگ تنظیمات ابعاد و نسبت ابعاد ناچ
# ==========================================

class NotchSettingsDialog(QDialog):
    def __init__(self, notch_window: "DynamicNotchWindow"):
        super().__init__(None)
        self.notch = notch_window
        self.setWindowTitle("Dynamic Notch Settings")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumWidth(420)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)

        self.setStyleSheet("""
            QDialog {
                background-color: #161618;
                color: #F5F5F7;
                font-family: "Segoe UI";
            }
            QLabel#TitleLbl {
                font-size: 15px;
                font-weight: 700;
                color: #FFFFFF;
            }
            QLabel#SubLbl {
                font-size: 11px;
                color: #8E8E93;
            }
            QLabel#ReadoutLbl {
                background-color: #242428;
                border: 1px solid #34343A;
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 11px;
                color: #E5E5EA;
            }
            QFrame#Card {
                background-color: #1E1E22;
                border: 1px solid #2C2C32;
                border-radius: 12px;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: #2C2C32;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: #0A84FF;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #FFFFFF;
                border: 1px solid #0A84FF;
                width: 16px;
                height: 16px;
                margin: -5px 0;
                border-radius: 8px;
            }
            QPushButton {
                background-color: #2C2C32;
                color: #F5F5F7;
                border: 1px solid #3A3A42;
                border-radius: 8px;
                padding: 6px 12px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #3A3A44;
                border-color: #0A84FF;
            }
            QPushButton#PrimaryBtn {
                background-color: #0A84FF;
                border-color: #0A84FF;
                color: #FFFFFF;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #1E8FFF;
            }
            QCheckBox {
                spacing: 8px;
                font-size: 12px;
                color: #F5F5F7;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #555560;
                background: #242428;
            }
            QCheckBox::indicator:checked {
                background: #0A84FF;
                border-color: #0A84FF;
            }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel("Notch Size & Aspect Ratio")
        title.setObjectName("TitleLbl")
        sub = QLabel("Changes are applied to the notch live and saved automatically.")
        sub.setObjectName("SubLbl")
        root.addWidget(title)
        root.addWidget(sub)

        dim_card = QFrame()
        dim_card.setObjectName("Card")
        dim_layout = QVBoxLayout(dim_card)
        dim_layout.setContentsMargins(14, 12, 14, 12)
        dim_layout.setSpacing(10)

        self.sl_w, self.lbl_w = self._add_slider_row(
            dim_layout, "Width", 70, 160,
            int(round(self.notch.width_ratio * 100)), self._on_dim_changed
        )
        self.sl_h, self.lbl_h = self._add_slider_row(
            dim_layout, "Height", 75, 150,
            int(round(self.notch.height_ratio * 100)), self._on_dim_changed
        )
        self.sl_s, self.lbl_s = self._add_slider_row(
            dim_layout, "Overall Scale", 75, 150,
            int(round(self.notch.scale * 100)), self._on_dim_changed
        )

        self.readout_lbl = QLabel()
        self.readout_lbl.setObjectName("ReadoutLbl")
        self.readout_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dim_layout.addWidget(self.readout_lbl)

        preset_row1 = QHBoxLayout()
        preset_row2 = QHBoxLayout()
        presets = [
            ("MacBook Default", 1.00, 1.00, 1.00),
            ("Wide && Slim", 1.25, 0.90, 1.00),
            ("Compact", 0.85, 0.90, 0.92),
            ("Large", 1.15, 1.15, 1.10),
        ]
        for idx, (label, wr, hr, sc) in enumerate(presets):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, w=wr, h=hr, s=sc: self._apply_preset(w, h, s))
            (preset_row1 if idx < 2 else preset_row2).addWidget(btn)

        dim_layout.addLayout(preset_row1)
        dim_layout.addLayout(preset_row2)
        root.addWidget(dim_card)

        opt_card = QFrame()
        opt_card.setObjectName("Card")
        opt_layout = QVBoxLayout(opt_card)
        opt_layout.setContentsMargins(14, 12, 14, 12)
        opt_layout.setSpacing(8)

        self.chk_top_notch = QCheckBox("MacBook notch style (attached to top edge)")
        self.chk_top_notch.setChecked(self.notch.style_mode == "top_notch")
        self.chk_top_notch.toggled.connect(
            lambda checked: self.notch._set_style("top_notch" if checked else "capsule")
        )

        self.chk_suppress = QCheckBox("Hide Windows notifications (show only in notch)")
        self.chk_suppress.setChecked(self.notch.suppress_windows_notifs)
        self.chk_suppress.toggled.connect(self.notch._toggle_suppress_notifs)

        self.chk_startup = QCheckBox("Run at startup")
        self.chk_startup.setChecked(is_run_at_startup())
        self.chk_startup.toggled.connect(self.notch._toggle_startup)

        opt_layout.addWidget(self.chk_top_notch)
        opt_layout.addWidget(self.chk_suppress)
        opt_layout.addWidget(self.chk_startup)
        root.addWidget(opt_card)

        footer = QHBoxLayout()
        btn_reset = QPushButton("Reset to Default")
        btn_reset.clicked.connect(lambda: self._apply_preset(1.0, 1.0, 1.0))
        btn_close = QPushButton("Done")
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_reset)
        footer.addStretch(1)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self._update_readout()

    def _add_slider_row(self, parent_layout, title: str, lo: int, hi: int, val: int, callback):
        row = QHBoxLayout()
        lbl_name = QLabel(title)
        lbl_val = QLabel(f"{val}%")
        lbl_val.setFixedWidth(44)
        lbl_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(lbl_name)
        row.addStretch(1)
        row.addWidget(lbl_val)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(val)
        slider.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        slider.valueChanged.connect(callback)

        parent_layout.addLayout(row)
        parent_layout.addWidget(slider)
        return slider, lbl_val

    def _apply_preset(self, wr: float, hr: float, sc: float):
        for sl, v in ((self.sl_w, wr), (self.sl_h, hr), (self.sl_s, sc)):
            sl.blockSignals(True)
            sl.setValue(int(round(v * 100)))
            sl.blockSignals(False)
        self._on_dim_changed()

    def _on_dim_changed(self):
        wr = self.sl_w.value() / 100.0
        hr = self.sl_h.value() / 100.0
        sc = self.sl_s.value() / 100.0
        self.lbl_w.setText(f"{self.sl_w.value()}%")
        self.lbl_h.setText(f"{self.sl_h.value()}%")
        self.lbl_s.setText(f"{self.sl_s.value()}%")
        self.notch.set_dimensions(wr, hr, sc)
        self._update_readout()

    def _update_readout(self):
        idle_w = round(186.0 * self.notch.width_ratio * self.notch.scale)
        idle_h = round(30.0 * self.notch.height_ratio * self.notch.scale)
        ratio = idle_w / max(1, idle_h)
        self.readout_lbl.setText(
            f"Idle size: {idle_w} × {idle_h} px   |   Aspect ratio: {ratio:.1f} : 1"
        )

    def sync_from_notch(self):
        self.chk_top_notch.blockSignals(True)
        self.chk_top_notch.setChecked(self.notch.style_mode == "top_notch")
        self.chk_top_notch.blockSignals(False)

        self.chk_suppress.blockSignals(True)
        self.chk_suppress.setChecked(self.notch.suppress_windows_notifs)
        self.chk_suppress.blockSignals(False)

        self.chk_startup.blockSignals(True)
        self.chk_startup.setChecked(is_run_at_startup())
        self.chk_startup.blockSignals(False)

        self._apply_preset(self.notch.width_ratio, self.notch.height_ratio, self.notch.scale)


# ==========================================
# پنجره اصلی DynamicNotch
# ==========================================

class DynamicNotchWindow(QWidget):
    BASE_IDLE_W = 186.0
    BASE_IDLE_H = 30.0

    def __init__(self):
        super().__init__()

        self.cfg = load_config()
        self.style_mode = self.cfg["style_mode"]
        self.suppress_windows_notifs = self.cfg["suppress_windows_notifs"]
        self.width_ratio = self.cfg["width_ratio"]
        self.height_ratio = self.cfg["height_ratio"]
        self.scale = self.cfg["scale"]

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self.W_MAX = 600
        self.H_MAX = 240
        self._recalc_window_bounds()

        self.is_hovered = False
        self._last_clock_str = ""
        self._menu_or_dialog_open = False
        self.settings_dialog: NotchSettingsDialog | None = None

        self.media_data = {"active": False, "playing": False, "title": "", "artist": "", "art": b""}
        self.album_image = QImage()

        self.hud_active = False
        self.hud_title = ""
        self.hud_subtitle = ""
        self.hud_color = QColor("#30D158")
        self.hud_timer = QTimer(self)
        self.hud_timer.setSingleShot(True)
        self.hud_timer.timeout.connect(self._clear_hud)

        self.notif_active = False
        self.notif_data = {
            "app": "", "title": "", "body": "",
            "avatar_image": QImage(), "avatar_circle": False,
            "hero_image": QImage(), "app_icon": QImage(), "source_pid": 0,
        }
        self.notif_close_rect = QRectF()
        self.notif_queue: deque[dict] = deque(maxlen=15)
        self._recent_notif_sig = ("", 0.0)
        self._last_native_app_time: dict[str, float] = {}
        self.notif_timer = QTimer(self)
        self.notif_timer.setSingleShot(True)
        self.notif_timer.timeout.connect(self._clear_notif)

        ew, eh = self._eff_scales()
        self.sp_w = SpringValue(self.BASE_IDLE_W * ew, stiffness=290.0, damping=23.0)
        self.sp_h = SpringValue(self.BASE_IDLE_H * eh, stiffness=290.0, damping=23.0)
        self.sp_r = SpringValue(14.0 * min(ew, eh), stiffness=290.0, damping=24.0)
        self.sp_y = SpringValue(0.0 if self.style_mode == "top_notch" else 10.0, stiffness=260.0, damping=24.0)
        self.sp_hover_alpha = SpringValue(0.0, stiffness=240.0, damping=24.0)

        self.btn_prev_rect = QRectF()
        self.btn_play_rect = QRectF()
        self.btn_next_rect = QRectF()
        self.hovered_btn = None

        self._last_time = time.perf_counter()
        self.anim_phase = 0.0
        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self._tick)
        self.render_timer.start(16)

        self._last_plugged = None
        self.sys_timer = QTimer(self)
        self.sys_timer.timeout.connect(self._poll_system)
        self.sys_timer.start(750)
        self._poll_system(initial=True)

        self.media_worker = MediaWorker()
        self.media_worker.media_updated.connect(self._on_media_update)
        self.media_worker.start()

        self.notif_worker = NotificationWorker()
        self.notif_worker.notification_received.connect(self._on_notification)
        self.notif_worker.start()

        self.popup_guard = CustomPopupGuardWorker(hide_original=self.suppress_windows_notifs)
        self.popup_guard.custom_popup_detected.connect(self._on_notification)
        self.popup_guard.start()

        self.win_suppressor = WindowsNotificationSuppressor(enabled=self.suppress_windows_notifs)
        self.win_suppressor.start()

        screen = QApplication.primaryScreen()
        if screen:
            screen.geometryChanged.connect(lambda _g: self._center_on_top())

        self._tray_icon: QSystemTrayIcon | None = None
        self._setup_tray()
        self._update_targets()

    def _eff_scales(self) -> tuple[float, float]:
        return self.width_ratio * self.scale, self.height_ratio * self.scale

    def _font_scale(self) -> float:
        ew, eh = self._eff_scales()
        return clamp((ew * eh) ** 0.5, 0.78, 1.35)

    def _recalc_window_bounds(self):
        ew, eh = self._eff_scales()
        self.W_MAX = max(460, int(math.ceil(420.0 * ew + 80.0)))
        self.H_MAX = max(190, int(math.ceil(165.0 * eh + 44.0)))
        self.resize(self.W_MAX, self.H_MAX)
        self._center_on_top()

    def set_dimensions(self, width_ratio: float, height_ratio: float, scale: float):
        self.width_ratio = clamp(width_ratio, 0.70, 1.60)
        self.height_ratio = clamp(height_ratio, 0.75, 1.50)
        self.scale = clamp(scale, 0.75, 1.50)
        self.cfg["width_ratio"] = round(self.width_ratio, 3)
        self.cfg["height_ratio"] = round(self.height_ratio, 3)
        self.cfg["scale"] = round(self.scale, 3)
        save_config(self.cfg)
        self._recalc_window_bounds()
        self._update_targets()
        self.update()

    def _center_on_top(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.geometry()
        x = geo.x() + (geo.width() - self.W_MAX) // 2
        y = geo.y()
        self.move(x, y)

    def showEvent(self, event):
        super().showEvent(event)
        self._ensure_topmost_noactivate()

    def _ensure_topmost_noactivate(self):
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (ex & WS_EX_NOACTIVATE):
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
        except Exception:
            pass

    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(build_app_qicon(), self)
        tray.setToolTip("DynamicNotch")
        tray.activated.connect(self._on_tray_activated)
        self._tray_icon = tray
        self._rebuild_tray_menu()
        tray.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._open_settings_dialog()

    def _rebuild_tray_menu(self):
        if not self._tray_icon:
            return
        menu = self._create_menu()
        self._tray_icon.setContextMenu(menu)

    def _poll_system(self, initial: bool = False):
        try:
            self_hwnd = int(self.winId())
        except Exception:
            self_hwnd = 0

        if is_fullscreen_active(self_hwnd):
            if self.isVisible():
                self.hide()
            return
        elif not self.isVisible():
            self.show()

        if not self._menu_or_dialog_open:
            self._ensure_topmost_noactivate()

        bat = psutil.sensors_battery()
        if bat is not None:
            if not initial and self._last_plugged is not None and bat.power_plugged != self._last_plugged:
                if bat.power_plugged:
                    self.show_hud("Charging", f"{bat.percent}%", QColor("#30D158"))
                else:
                    self.show_hud("On Battery", f"{bat.percent}%", QColor("#FF9F0A"))
            self._last_plugged = bat.power_plugged

    def show_hud(self, title: str, subtitle: str, color: QColor, duration_ms: int = 3000):
        self.hud_title = title
        self.hud_subtitle = subtitle
        self.hud_color = color
        self.hud_active = True
        self._update_targets()
        self.hud_timer.start(duration_ms)

    def _clear_hud(self):
        self.hud_active = False
        self._update_targets()

    def _on_notification(self, data: dict):
        now = time.monotonic()
        app_key = (data.get("app") or "").lower()

        if not data.get("from_custom_fallback"):
            self._last_native_app_time[app_key] = now
        else:
            # اگر همین برنامه نوتیف اصلی ویندوز هم فرستاده، fallback را نادیده بگیر
            if now - self._last_native_app_time.get(app_key, 0.0) < 2.0:
                return

        sig = f"{data.get('app')}|{data.get('title')}|{data.get('body')}"
        if sig == self._recent_notif_sig[0] and (now - self._recent_notif_sig[1]) < 1.0:
            return
        self._recent_notif_sig = (sig, now)

        # اگر نوتیف اصلی آمد و الان fallback همان برنامه باز است، بلافاصله جایگزینش کن
        if (
            self.notif_active
            and self.notif_data.get("from_custom_fallback")
            and not data.get("from_custom_fallback")
            and (self.notif_data.get("app") or "").lower() == app_key
        ):
            self._display_notification(data)
            return

        if self.notif_active:
            self.notif_queue.append(data)
            self.update()
            return

        self._display_notification(data)

    def _display_notification(self, data: dict):
        self.notif_data = {
            "app": data.get("app", "Windows"),
            "title": data.get("title", ""),
            "body": data.get("body", ""),
            "avatar_image": data.get("avatar_image", QImage()),
            "avatar_circle": bool(data.get("avatar_circle", False)),
            "hero_image": data.get("hero_image", QImage()),
            "app_icon": data.get("app_icon", QImage()),
            "source_pid": int(data.get("source_pid", 0) or 0),
            "from_custom_fallback": bool(data.get("from_custom_fallback", False)),
        }
        if self.notif_data["app_icon"].isNull():
            icon_img, _, _ = ICON_RESOLVER.resolve(
                primary_id="", app_name=self.notif_data["app"], source_pid=self.notif_data["source_pid"]
            )
            self.notif_data["app_icon"] = icon_img

        self.notif_active = True
        self._update_targets()
        self.update()
        if not self.is_hovered:
            self.notif_timer.start(4800)

    def _advance_or_dismiss_notif(self):
        self.notif_timer.stop()
        if self.notif_queue:
            next_data = self.notif_queue.popleft()
            self._display_notification(next_data)
            return
        self.notif_active = False
        self._update_targets()
        self.update()

    def _clear_notif(self):
        if self.is_hovered:
            return
        self._advance_or_dismiss_notif()

    def _on_media_update(self, data: dict):
        old_art = self.media_data.get("art", b"")
        self.media_data = data
        if data["art"] and data["art"] != old_art:
            img = QImage.fromData(data["art"])
            if not img.isNull():
                self.album_image = img
        elif not data["art"]:
            self.album_image = QImage()
        self._update_targets()

    def _notif_needs_two_body_lines(self) -> bool:
        body = self.notif_data.get("body", "")
        if not body:
            return False
        return ("\n" in body) or (len(body) > 42)

    def _update_targets(self):
        ew, eh = self._eff_scales()
        em = min(ew, eh)
        top_offset = 0.0 if self.style_mode == "top_notch" else 10.0
        self.sp_y.target = top_offset
        self.sp_hover_alpha.target = 1.0 if self.is_hovered else 0.0

        if self.notif_active:
            body = self.notif_data.get("body", "")
            two_lines = ("\n" in body) or (len(body) > 42)
            base_h = 104.0 if two_lines else (88.0 if body else 72.0)
            self.sp_w.target = 388.0 * ew
            self.sp_h.target = base_h * eh
            self.sp_r.target = 22.0 * em
        elif self.is_hovered and self.media_data["active"]:
            self.sp_w.target = 384.0 * ew
            self.sp_h.target = 124.0 * eh
            self.sp_r.target = 26.0 * em
        elif self.hud_active:
            self.sp_w.target = 260.0 * ew
            self.sp_h.target = 44.0 * eh
            self.sp_r.target = 18.0 * em
        elif self.media_data["active"]:
            self.sp_w.target = 250.0 * ew
            self.sp_h.target = 36.0 * eh
            self.sp_r.target = 16.0 * em
        elif self.is_hovered:
            self.sp_w.target = 200.0 * ew
            self.sp_h.target = 38.0 * eh
            self.sp_r.target = 16.0 * em
        else:
            self.sp_w.target = self.BASE_IDLE_W * ew
            self.sp_h.target = self.BASE_IDLE_H * eh
            self.sp_r.target = 14.0 * em

    def _current_pill_rect(self) -> QRectF:
        w = max(80.0, self.sp_w.value)
        h = max(20.0, self.sp_h.value)
        x = (self.W_MAX - w) / 2.0
        y = max(0.0, self.sp_y.value)
        return QRectF(x, y, w, h)

    def _tick(self):
        now = time.perf_counter()
        dt = min(now - self._last_time, 0.033)
        self._last_time = now

        if self.is_hovered:
            local_pos = self.mapFromGlobal(QCursor.pos())
            hit_rect = self._current_pill_rect().adjusted(-12, -10, 12, 12)
            if not hit_rect.contains(QPointF(local_pos)):
                self.is_hovered = False
                self.hovered_btn = None
                self.setCursor(Qt.CursorShape.ArrowCursor)
                if self.notif_active:
                    self.notif_timer.start(1400)
                self._update_targets()

        moving = False
        moving |= self.sp_w.step(dt)
        moving |= self.sp_h.step(dt)
        moving |= self.sp_r.step(dt)
        moving |= self.sp_y.step(dt)
        moving |= self.sp_hover_alpha.step(dt)

        if self.media_data["playing"] and not self.notif_active:
            self.anim_phase += dt * 7.5
            moving = True

        if self.is_hovered and not self.notif_active and not self.hud_active and not self.media_data["active"]:
            cur_clock = time.strftime("%H:%M:%S")
            if cur_clock != self._last_clock_str:
                self._last_clock_str = cur_clock
                moving = True

        if moving:
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        pill = self._current_pill_rect()
        if pill.contains(pos) and not self.is_hovered:
            self.is_hovered = True
            self._last_clock_str = time.strftime("%H:%M:%S")
            if self.notif_active:
                self.notif_timer.stop()
            self._update_targets()

        self.hovered_btn = None
        if self.notif_active and pill.contains(pos):
            if self.notif_close_rect.contains(pos):
                self.hovered_btn = "notif_close"
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.update()
            return

        if self.is_hovered and self.media_data["active"]:
            if self.btn_prev_rect.contains(pos):
                self.hovered_btn = "prev"
            elif self.btn_play_rect.contains(pos):
                self.hovered_btn = "toggle"
            elif self.btn_next_rect.contains(pos):
                self.hovered_btn = "next"

        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hovered_btn else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self.notif_active and self._current_pill_rect().contains(pos):
                if self.notif_close_rect.contains(pos):
                    self._advance_or_dismiss_notif()
                else:
                    src_pid = self.notif_data.get("source_pid", 0)
                    src_app = self.notif_data.get("app", "")
                    self._advance_or_dismiss_notif()
                    if src_pid or src_app:
                        focus_process_main_window(src_pid, src_app)
                return

            if self.is_hovered and self.media_data["active"]:
                if self.btn_prev_rect.contains(pos):
                    self.media_worker.send_command("prev")
                elif self.btn_play_rect.contains(pos):
                    self.media_worker.send_command("toggle")
                elif self.btn_next_rect.contains(pos):
                    self.media_worker.send_command("next")

        elif event.button() == Qt.MouseButton.RightButton:
            self._open_context_menu(event.globalPosition().toPoint())

    def _create_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background-color: #1C1C1E; color: #FFFFFF; border: 1px solid #333; border-radius: 8px; padding: 4px; }
            QMenu::item { padding: 6px 16px; border-radius: 5px; }
            QMenu::item:selected { background-color: #0A84FF; }
        """)
        a_settings = QAction("Settings && Aspect Ratio...", self)
        a_notch = QAction("MacBook Notch Style", self, checkable=True, checked=(self.style_mode == "top_notch"))
        a_capsule = QAction("Floating Capsule Style", self, checkable=True, checked=(self.style_mode == "capsule"))
        a_suppress = QAction("Hide Windows Notifications", self, checkable=True, checked=self.suppress_windows_notifs)
        a_startup = QAction("Run at Startup", self, checkable=True, checked=is_run_at_startup())
        a_test_notif = QAction("Test Notification", self)
        a_test_hud = QAction("Test Battery HUD", self)
        a_quit = QAction("Quit", self)

        a_settings.triggered.connect(self._open_settings_dialog)
        a_notch.triggered.connect(lambda: self._set_style("top_notch"))
        a_capsule.triggered.connect(lambda: self._set_style("capsule"))
        a_suppress.triggered.connect(self._toggle_suppress_notifs)
        a_startup.triggered.connect(self._toggle_startup)
        a_test_notif.triggered.connect(self._trigger_test_notification)
        a_test_hud.triggered.connect(lambda: self.show_hud("Charging", "85%", QColor("#30D158")))
        a_quit.triggered.connect(self._quit_app)

        menu.addAction(a_settings)
        menu.addSeparator()
        menu.addAction(a_notch)
        menu.addAction(a_capsule)
        menu.addSeparator()
        menu.addAction(a_suppress)
        menu.addAction(a_startup)
        menu.addSeparator()
        menu.addAction(a_test_notif)
        menu.addAction(a_test_hud)
        menu.addSeparator()
        menu.addAction(a_quit)
        return menu

    def _trigger_test_notification(self):
        icon_img, _, pid = ICON_RESOLVER.resolve(primary_id="Telegram.TelegramDesktop", app_name="Telegram")
        self._on_notification({
            "app": "Telegram",
            "title": "Test notification",
            "body": "Text and app icon are rendered directly from the source in full quality.",
            "avatar_image": QImage(),
            "avatar_circle": True,
            "hero_image": QImage(),
            "app_icon": icon_img,
            "source_pid": pid,
            "from_custom_fallback": False,
        })

    def _open_context_menu(self, global_pos):
        self._menu_or_dialog_open = True
        try:
            menu = self._create_menu()
            menu.exec(global_pos)
        finally:
            self._menu_or_dialog_open = False

    def _open_settings_dialog(self):
        if self.settings_dialog is None:
            self.settings_dialog = NotchSettingsDialog(self)
        else:
            self.settings_dialog.sync_from_notch()
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _toggle_startup(self, checked: bool):
        ok = set_run_at_startup(checked)
        if ok:
            self.show_hud(
                "Startup",
                "ON" if checked else "OFF",
                QColor("#30D158") if checked else QColor("#FF9F0A"),
                duration_ms=2200,
            )
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.sync_from_notch()

    def _toggle_suppress_notifs(self, checked: bool):
        self.suppress_windows_notifs = bool(checked)
        self.popup_guard.hide_original = self.suppress_windows_notifs
        self.win_suppressor.set_enabled(self.suppress_windows_notifs)
        self.cfg["suppress_windows_notifs"] = self.suppress_windows_notifs
        self.cfg["hide_original"] = self.suppress_windows_notifs
        save_config(self.cfg)
        self._rebuild_tray_menu()
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.sync_from_notch()

    def _set_style(self, mode: str):
        self.style_mode = mode
        self.cfg["style_mode"] = mode
        save_config(self.cfg)
        self._update_targets()
        self._rebuild_tray_menu()
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.sync_from_notch()

    def cleanup(self):
        try:
            self.win_suppressor.stop()
        except Exception:
            pass
        try:
            self.media_worker.stop()
        except Exception:
            pass
        try:
            self.notif_worker.stop()
        except Exception:
            pass
        try:
            self.popup_guard.stop()
        except Exception:
            pass

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def _quit_app(self):
        self.cleanup()
        if self._tray_icon:
            self._tray_icon.hide()
        QApplication.quit()

    def _build_notch_path(self, rect: QRectF, r: float) -> QPainterPath:
        path = QPainterPath()
        r = max(4.0, min(r, rect.height() / 2.0, rect.width() / 2.0))

        if self.style_mode == "top_notch":
            ear = min(13.0, rect.height() * 0.42)
            x0, y0, x1, y1 = rect.left(), 0.0, rect.right(), rect.bottom()
            path.moveTo(x0 - ear, y0)
            path.cubicTo(x0 - ear * 0.25, y0, x0, y0 + ear * 0.25, x0, y0 + ear)
            path.lineTo(x0, y1 - r)
            path.cubicTo(x0, y1 - r * 0.45, x0 + r * 0.45, y1, x0 + r, y1)
            path.lineTo(x1 - r, y1)
            path.cubicTo(x1 - r * 0.45, y1, x1, y1 - r * 0.45, x1, y1 - r)
            path.lineTo(x1, y0 + ear)
            path.cubicTo(x1, y0 + ear * 0.25, x1 + ear * 0.25, y0, x1 + ear, y0)
            path.closeSubpath()
        else:
            path.addRoundedRect(rect, r, r)
        return path

    def _build_notch_rim_path(self, rect: QRectF, r: float) -> QPainterPath:
        r = max(4.0, min(r, rect.height() / 2.0, rect.width() / 2.0))
        if self.style_mode != "top_notch":
            p = QPainterPath()
            p.addRoundedRect(rect, r, r)
            return p
        rim = QPainterPath()
        ear = min(13.0, rect.height() * 0.42)
        x0, y0, x1, y1 = rect.left(), 0.0, rect.right(), rect.bottom()
        rim.moveTo(x0 - ear, y0)
        rim.cubicTo(x0 - ear * 0.25, y0, x0, y0 + ear * 0.25, x0, y0 + ear)
        rim.lineTo(x0, y1 - r)
        rim.cubicTo(x0, y1 - r * 0.45, x0 + r * 0.45, y1, x0 + r, y1)
        rim.lineTo(x1 - r, y1)
        rim.cubicTo(x1 - r * 0.45, y1, x1, y1 - r * 0.45, x1, y1 - r)
        rim.lineTo(x1, y0 + ear)
        rim.cubicTo(x1, y0 + ear * 0.25, x1 + ear * 0.25, y0, x1 + ear, y0)
        return rim

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = self._current_pill_rect()
        r = max(6.0, self.sp_r.value)
        path = self._build_notch_path(rect, r)

        fill_color = QColor(0, 0, 0, 255) if self.style_mode == "top_notch" else QColor(8, 8, 10, 248)
        p.fillPath(path, fill_color)

        rim_alpha = 24 if self.style_mode == "top_notch" else 30
        p.setPen(QPen(QColor(255, 255, 255, rim_alpha), 1.0))
        p.drawPath(self._build_notch_rim_path(rect, r))

        p.setClipPath(path)

        if self.notif_active:
            ew, _ = self._eff_scales()
            alpha = clamp((rect.width() - 180.0 * ew) / max(40.0, 140.0 * ew), 0.0, 1.0)
            p.setOpacity(alpha)
            self._draw_source_notification(p, rect)
            p.setOpacity(1.0)
            return

        self.notif_close_rect = QRectF()
        expand_progress = clamp(
            (rect.height() - 48.0 * self._eff_scales()[1]) / max(20.0, 60.0 * self._eff_scales()[1]),
            0.0, 1.0
        )

        if self.hud_active and expand_progress < 0.3:
            self._draw_hud(p, rect)
            return

        if self.media_data["active"] and expand_progress > 0.15:
            p.setOpacity(expand_progress)
            self._draw_expanded_media(p, rect)
            p.setOpacity(1.0)
        elif self.media_data["active"]:
            compact_alpha = max(0.0, 1.0 - expand_progress * 4.0)
            p.setOpacity(compact_alpha)
            self._draw_compact_media(p, rect)
            p.setOpacity(1.0)
        else:
            hover_a = clamp(self.sp_hover_alpha.value, 0.0, 1.0)
            if self.is_hovered or hover_a > 0.03:
                fs = self._font_scale()
                clock_str = time.strftime("%H:%M:%S")
                p.setOpacity(hover_a)
                p.setPen(QColor(242, 242, 247))
                font = QFont("Segoe UI", max(8, int(round(11 * fs))), QFont.Weight.DemiBold)
                p.setFont(font)
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, clock_str)
                p.setOpacity(1.0)

    def _draw_clipped_image(self, p: QPainter, img: QImage, target: QRectF, circle: bool, radius: float):
        dpr = self.devicePixelRatioF()
        pix = make_hidpi_pixmap(img, target.width(), target.height(), dpr)
        if pix.isNull():
            return
        clip = QPainterPath()
        if circle:
            clip.addEllipse(target)
        else:
            clip.addRoundedRect(target, radius, radius)
        p.save()
        p.setClipPath(clip)
        p.drawPixmap(target.topLeft(), pix)
        p.restore()

    def _draw_source_notification(self, p: QPainter, rect: QRectF):
        """رندر ۱۰۰٪ نیتیو و برداری نوتیفیکیشن از منبع (آواتار شارپ + آیکون اصلی برنامه + متن برداری)"""
        ew, eh = self._eff_scales()
        em = min(ew, eh)
        fs = self._font_scale()

        app_name = self.notif_data.get("app", "Windows")
        title = self.notif_data.get("title", "")
        body = self.notif_data.get("body", "")
        avatar_img: QImage = self.notif_data.get("avatar_image", QImage())
        avatar_circle: bool = bool(self.notif_data.get("avatar_circle", False))
        hero_img: QImage = self.notif_data.get("hero_image", QImage())
        app_icon_img: QImage = self.notif_data.get("app_icon", QImage())

        pad_x = 16.0 * ew
        badge_size = clamp(46.0 * em, 32.0, 64.0)
        badge_rect = QRectF(rect.left() + pad_x, rect.center().y() - badge_size / 2.0, badge_size, badge_size)

        has_avatar = not avatar_img.isNull()
        has_app_icon = not app_icon_img.isNull()

        if has_avatar:
            self._draw_clipped_image(p, avatar_img, badge_rect, circle=avatar_circle, radius=12.0 * em)
            # حلقه ظریف دور آواتار
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if avatar_circle:
                p.drawEllipse(badge_rect)
            else:
                p.drawRoundedRect(badge_rect, 12.0 * em, 12.0 * em)

            # بج آیکون اصلی برنامه در گوشه پایین-راست آواتار (استایل نوتیفیکیشن مک)
            if has_app_icon:
                sub_s = clamp(18.0 * em, 14.0, 24.0)
                sub_rect = QRectF(
                    badge_rect.right() - sub_s + 2.0,
                    badge_rect.bottom() - sub_s + 2.0,
                    sub_s, sub_s
                )
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 255))
                p.drawEllipse(sub_rect.adjusted(-2.0, -2.0, 2.0, 2.0))
                self._draw_clipped_image(p, app_icon_img, sub_rect, circle=False, radius=sub_s * 0.28)
        elif has_app_icon:
            icon_s = clamp(42.0 * em, 30.0, 58.0)
            icon_rect = QRectF(
                badge_rect.center().x() - icon_s / 2.0,
                badge_rect.center().y() - icon_s / 2.0,
                icon_s, icon_s
            )
            self._draw_clipped_image(p, app_icon_img, icon_rect, circle=False, radius=10.0 * em)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#0A84FF"))
            p.drawRoundedRect(badge_rect, 12.0 * em, 12.0 * em)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Segoe UI", max(10, int(round(14 * fs))), QFont.Weight.Bold))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, (app_name[:1] or "N").upper())

        # دکمه بستن ظریف بالا-راست هنگام هاور + نشانگر صف
        right_edge = rect.right() - pad_x
        top_y = rect.top() + 11.0 * eh

        if self.is_hovered:
            cs = clamp(18.0 * em, 15.0, 22.0)
            self.notif_close_rect = QRectF(right_edge - cs, top_y - 1.0, cs, cs)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 55 if self.hovered_btn == "notif_close" else 28))
            p.drawEllipse(self.notif_close_rect)
            p.setPen(QPen(QColor(230, 230, 235), 1.4))
            cx, cy = self.notif_close_rect.center().x(), self.notif_close_rect.center().y()
            d = cs * 0.22
            p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
            p.drawLine(QPointF(cx + d, cy - d), QPointF(cx - d, cy + d))
            header_right = self.notif_close_rect.left() - 6.0
        else:
            self.notif_close_rect = QRectF()
            header_right = right_edge

        if self.notif_queue:
            bw = 26.0 * fs
            bh = 16.0 * fs
            q_rect = QRectF(header_right - bw, top_y, bw, bh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            p.drawRoundedRect(q_rect, bh / 2.0, bh / 2.0)
            p.setPen(QColor(235, 235, 240))
            p.setFont(QFont("Segoe UI", max(7, int(round(8 * fs))), QFont.Weight.Bold))
            p.drawText(q_rect, Qt.AlignmentFlag.AlignCenter, f"+{len(self.notif_queue)}")
            header_right = q_rect.left() - 6.0

        # پیش‌نمایش تصویر پیوست در سمت راست (در صورت وجود)
        content_right = right_edge
        if not hero_img.isNull():
            thumb_s = clamp(44.0 * em, 32.0, 58.0)
            thumb_rect = QRectF(right_edge - thumb_s, rect.center().y() - thumb_s / 2.0 + 4.0 * eh, thumb_s, thumb_s)
            self._draw_clipped_image(p, hero_img, thumb_rect, circle=False, radius=9.0 * em)
            p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(thumb_rect, 9.0 * em, 9.0 * em)
            content_right = thumb_rect.left() - 10.0 * ew

        tx = badge_rect.right() + 13.0 * ew
        tw = max(50.0, content_right - tx)
        header_w = max(40.0, header_right - tx)

        # نام برنامه منبع
        app_font = QFont("Segoe UI", max(7, int(round(8.5 * fs))), QFont.Weight.DemiBold)
        p.setFont(app_font)
        p.setPen(QColor("#8E8E93"))
        p.drawText(
            QRectF(tx, top_y, header_w, 15.0 * eh),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            app_name
        )

        # عنوان / فرستنده (رندر برداری شارپ)
        title_font = QFont("Segoe UI", max(8, int(round(10.5 * fs))), QFont.Weight.Bold)
        p.setFont(title_font)
        p.setPen(QColor("#FFFFFF"))
        title_rtl = is_rtl(title)
        title_align = (Qt.AlignmentFlag.AlignRight if title_rtl else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        elided_title = QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, int(tw))
        title_y = top_y + 16.0 * eh
        p.drawText(QRectF(tx, title_y, tw, 22.0 * eh), title_align, elided_title)

        # متن پیام (تا ۲ خط خوانا و شارپ)
        if body:
            body_font = QFont("Segoe UI", max(8, int(round(9.5 * fs))))
            p.setFont(body_font)
            p.setPen(QColor("#D6D6DC"))
            body_rtl = is_rtl(body)
            fm = QFontMetrics(body_font)
            body_y = title_y + 22.0 * eh
            avail_h = max(18.0 * eh, rect.bottom() - body_y - 9.0 * eh)

            raw_lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
            if len(raw_lines) == 1 and fm.horizontalAdvance(raw_lines[0]) > tw and avail_h >= 32.0 * eh:
                # شکستن تمیز خط اول به دو خط
                words = raw_lines[0].split(" ")
                line1, rest = "", []
                for idx, w_tok in enumerate(words):
                    cand = f"{line1} {w_tok}".strip() if line1 else w_tok
                    if fm.horizontalAdvance(cand) <= tw or not line1:
                        line1 = cand
                    else:
                        rest = words[idx:]
                        break
                raw_lines = [line1, " ".join(rest)] if rest else [line1]

            if len(raw_lines) >= 2 and avail_h >= 30.0 * eh:
                l1 = fm.elidedText(raw_lines[0], Qt.TextElideMode.ElideRight, int(tw))
                l2 = fm.elidedText(" ".join(raw_lines[1:]), Qt.TextElideMode.ElideRight, int(tw))
                if body_rtl:
                    l1 = "\u200f" + l1
                    l2 = "\u200f" + l2
                b_align = (Qt.AlignmentFlag.AlignRight if body_rtl else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
                line_h = min(19.0 * eh, avail_h / 2.0)
                p.drawText(QRectF(tx, body_y, tw, line_h), b_align, l1)
                p.drawText(QRectF(tx, body_y + line_h, tw, line_h), b_align, l2)
            else:
                single = fm.elidedText(" — ".join(raw_lines), Qt.TextElideMode.ElideRight, int(tw))
                if body_rtl:
                    single = "\u200f" + single
                b_align = (Qt.AlignmentFlag.AlignRight if body_rtl else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
                p.drawText(QRectF(tx, body_y, tw, min(22.0 * eh, avail_h)), b_align, single)

    def _draw_hud(self, p: QPainter, rect: QRectF):
        fs = self._font_scale()
        p.setFont(QFont("Segoe UI", max(8, int(round(10 * fs))), QFont.Weight.DemiBold))
        p.setPen(QColor(240, 240, 245))
        p.drawText(
            QRectF(rect.left() + 18, rect.top(), rect.width() * 0.55, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.hud_title
        )

        p.setPen(self.hud_color)
        p.drawText(
            QRectF(rect.right() - rect.width() * 0.42 - 18, rect.top(), rect.width() * 0.42, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.hud_subtitle
        )

    def _draw_rounded_art(self, p: QPainter, target: QRectF, radius: float):
        if not self.album_image.isNull():
            self._draw_clipped_image(p, self.album_image, target, circle=False, radius=radius)
        else:
            art_path = QPainterPath()
            art_path.addRoundedRect(target, radius, radius)
            p.save()
            p.setClipPath(art_path)
            p.fillRect(target, QColor("#2C2C2E"))
            p.setPen(QColor("#30D158") if self.media_data["playing"] else QColor("#8E8E93"))
            p.setFont(QFont("Segoe UI", max(8, int(target.height() * 0.45))))
            p.drawText(target, Qt.AlignmentFlag.AlignCenter, "♪")
            p.restore()

    def _draw_visualizer(self, p: QPainter, x: float, cy: float, active: bool):
        ew, eh = self._eff_scales()
        bar_w = max(2.0, 3.0 * ew)
        gap = max(2.0, 3.0 * ew)
        color = QColor("#30D158") if active else QColor("#636366")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for i in range(4):
            h = (5.0 + 9.0 * (0.5 + 0.5 * math.sin(self.anim_phase + i * 1.35))) * eh if active else 4.0 * eh
            bx = x + i * (bar_w + gap)
            p.drawRoundedRect(QRectF(bx, cy - h / 2.0, bar_w, h), bar_w / 2.0, bar_w / 2.0)

    def _draw_compact_media(self, p: QPainter, rect: QRectF):
        ew, eh = self._eff_scales()
        fs = self._font_scale()
        art_size = clamp(22.0 * min(ew, eh), 14.0, rect.height() - 8.0)
        art_rect = QRectF(rect.left() + 10 * ew, rect.center().y() - art_size / 2.0, art_size, art_size)
        self._draw_rounded_art(p, art_rect, 6.0)

        vis_w = 34.0 * ew
        text_w = max(30.0, rect.right() - art_rect.right() - vis_w - 16.0)
        text_rect = QRectF(art_rect.right() + 8 * ew, rect.top(), text_w, rect.height())
        font = QFont("Segoe UI", max(7, int(round(9 * fs))), QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(QColor(235, 235, 240))
        elided = QFontMetrics(font).elidedText(self.media_data["title"], Qt.TextElideMode.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        self._draw_visualizer(p, rect.right() - vis_w, rect.center().y(), self.media_data["playing"])

    def _draw_media_icon(self, p: QPainter, kind: str, b_rect: QRectF):
        cx, cy = b_rect.center().x(), b_rect.center().y()
        s = min(b_rect.width(), b_rect.height()) * 0.28
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))

        if kind == "toggle":
            if self.media_data["playing"]:
                bw = max(2.2, s * 0.42)
                bh = s * 1.65
                gap = s * 0.36
                p.drawRoundedRect(QRectF(cx - gap / 2.0 - bw, cy - bh / 2.0, bw, bh), 1.0, 1.0)
                p.drawRoundedRect(QRectF(cx + gap / 2.0, cy - bh / 2.0, bw, bh), 1.0, 1.0)
            else:
                tri = QPainterPath()
                tri.moveTo(cx - s * 0.55, cy - s * 0.9)
                tri.lineTo(cx + s * 0.95, cy)
                tri.lineTo(cx - s * 0.55, cy + s * 0.9)
                tri.closeSubpath()
                p.drawPath(tri)
        elif kind == "next":
            t1 = QPainterPath()
            t1.moveTo(cx - s * 0.85, cy - s * 0.72)
            t1.lineTo(cx + s * 0.15, cy)
            t1.lineTo(cx - s * 0.85, cy + s * 0.72)
            t1.closeSubpath()
            p.drawPath(t1)
            t2 = QPainterPath()
            t2.moveTo(cx + s * 0.05, cy - s * 0.72)
            t2.lineTo(cx + s * 0.95, cy)
            t2.lineTo(cx + s * 0.05, cy + s * 0.72)
            t2.closeSubpath()
            p.drawPath(t2)
        elif kind == "prev":
            t1 = QPainterPath()
            t1.moveTo(cx + s * 0.85, cy - s * 0.72)
            t1.lineTo(cx - s * 0.15, cy)
            t1.lineTo(cx + s * 0.85, cy + s * 0.72)
            t1.closeSubpath()
            p.drawPath(t1)
            t2 = QPainterPath()
            t2.moveTo(cx - s * 0.05, cy - s * 0.72)
            t2.lineTo(cx - s * 0.95, cy)
            t2.lineTo(cx - s * 0.05, cy + s * 0.72)
            t2.closeSubpath()
            p.drawPath(t2)

    def _draw_expanded_media(self, p: QPainter, rect: QRectF):
        ew, eh = self._eff_scales()
        fs = self._font_scale()
        pad = 16.0 * min(ew, eh)
        art_size = clamp(64.0 * min(ew, eh), 36.0, rect.height() * 0.56)
        art_rect = QRectF(rect.left() + pad, rect.top() + pad + 4 * eh, art_size, art_size)
        self._draw_rounded_art(p, art_rect, 14.0)

        text_x = art_rect.right() + 14 * ew
        text_w = max(40.0, rect.right() - text_x - 42 * ew)

        title_font = QFont("Segoe UI", max(8, int(round(11 * fs))), QFont.Weight.Bold)
        p.setFont(title_font)
        p.setPen(QColor("#FFFFFF"))
        title = QFontMetrics(title_font).elidedText(self.media_data["title"], Qt.TextElideMode.ElideRight, int(text_w))
        p.drawText(QRectF(text_x, art_rect.top() + 6 * eh, text_w, 22 * eh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        artist_font = QFont("Segoe UI", max(7, int(round(9 * fs))))
        p.setFont(artist_font)
        p.setPen(QColor("#98989D"))
        artist = QFontMetrics(artist_font).elidedText(self.media_data["artist"], Qt.TextElideMode.ElideRight, int(text_w))
        p.drawText(QRectF(text_x, art_rect.top() + 30 * eh, text_w, 20 * eh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, artist)

        self._draw_visualizer(p, rect.right() - 36 * ew, art_rect.top() + 26 * eh, self.media_data["playing"])

        btn_h = 26 * eh
        btn_y = rect.bottom() - btn_h - 8 * eh
        cx = rect.center().x()
        bw = 34 * ew
        self.btn_prev_rect = QRectF(cx - bw * 1.9, btn_y, bw, btn_h)
        self.btn_play_rect = QRectF(cx - bw * 0.55, btn_y, bw * 1.1, btn_h)
        self.btn_next_rect = QRectF(cx + bw * 0.9, btn_y, bw, btn_h)

        for key, b_rect in (
            ("prev", self.btn_prev_rect),
            ("toggle", self.btn_play_rect),
            ("next", self.btn_next_rect),
        ):
            if self.hovered_btn == key:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 35))
                p.drawRoundedRect(b_rect, 8, 8)
            self._draw_media_icon(p, key, b_rect)


if __name__ == "__main__":
    _instance_mutex = acquire_single_instance_lock()
    if _instance_mutex is None:
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("DynamicNotch")
    app.setWindowIcon(build_app_qicon())

    # If the app folder was moved/renamed, update the startup entry to the new path
    if getattr(sys, "frozen", False) and is_run_at_startup():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_READ) as _k:
                _cur, _ = winreg.QueryValueEx(_k, APP_NAME)
            if str(_cur) != get_startup_command():
                set_run_at_startup(True)
        except Exception:
            pass

    notch = DynamicNotchWindow()
    atexit.register(notch.cleanup)
    app.aboutToQuit.connect(notch.cleanup)
    notch.show()
    sys.exit(app.exec())
