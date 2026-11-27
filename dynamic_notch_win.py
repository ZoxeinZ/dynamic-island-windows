import sys
import os
import json
import math
import time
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
import psutil

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QObject, Signal, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import (
    QPainter, QPainterPath, QColor, QFont, QPixmap,
    QImage, QCursor, QFontMetrics, QAction, QPen,
    QLinearGradient, QRadialGradient, QConicalGradient,
    QBrush, QPainterPathStroker
)
from PySide6.QtWidgets import QApplication, QWidget, QMenu, QGraphicsDropShadowEffect

# ── WinRT ─────────────────────────────────────────────────────────────────────
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    from winrt.windows.storage.streams import Buffer, InputStreamOptions, DataReader
    WINRT_AVAILABLE = True
except ImportError:
    WINRT_AVAILABLE = False

# ══════════════════════════════════════════════════════════════════════════════
# Constants & Config
# ══════════════════════════════════════════════════════════════════════════════
APP_NAME          = "DynamicNotchWin"
STARTUP_REG_PATH  = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR        = os.path.join(os.getenv("APPDATA") or tempfile.gettempdir(), "DynamicNotch")
CONFIG_PATH       = os.path.join(CONFIG_DIR, "config.json")

# Island OS colour palette
CLR_BG            = QColor(6, 6, 8, 252)        # almost‑black pill
CLR_ACCENT        = QColor(0x30, 0xD1, 0x58)    # Apple green
CLR_AMBER         = QColor(0xFF, 0x9F, 0x0A)
CLR_BLUE          = QColor(0x0A, 0x84, 0xFF)
CLR_WHITE         = QColor(255, 255, 255)
CLR_GREY1         = QColor(0x8E, 0x8E, 0x93)
CLR_GREY2         = QColor(0x98, 0x98, 0x9D)
CLR_GREY3         = QColor(0x2C, 0x2C, 0x2E)
CLR_SURFACE       = QColor(28, 28, 32, 240)

FONT_UI           = "Segoe UI"


def log(msg: str):
    if sys.stdout is not None:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def load_config() -> dict:
    default = {
        "style_mode":    "top_notch",
        "hide_original": False,
        "show_clock":    True,
        "glow_effect":   True,
    }
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    default.update(data)
    except Exception:
        pass
    return default


def save_config(cfg: dict):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_startup_command() -> str:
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
        log(f"[Startup] registry error: {e}")
        return False


def acquire_single_instance_lock():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype  = wintypes.HANDLE
    mutex = kernel32.CreateMutexW(None, False, "Local\\DynamicNotchWin_SingleInstance_v2")
    if ctypes.get_last_error() == 183:
        return None
    return mutex


# ══════════════════════════════════════════════════════════════════════════════
# Win32 API
# ══════════════════════════════════════════════════════════════════════════════
user32  = ctypes.windll.user32
gdi32   = ctypes.windll.gdi32
shell32 = ctypes.windll.shell32

GWL_STYLE       = -16
GWL_EXSTYLE     = -20
WS_CAPTION      = 0x00C00000
WS_EX_TOPMOST   = 0x00000008
WS_EX_TOOLWINDOW= 0x00000080
WS_EX_NOACTIVATE= 0x08000000
PW_RENDERFULLCONTENT = 0x00000002
SWP_NOSIZE      = 0x0001
SWP_NOZORDER    = 0x0004
SWP_NOACTIVATE  = 0x0010

user32.GetWindowDC.argtypes           = [wintypes.HWND]
user32.GetWindowDC.restype            = wintypes.HDC
user32.ReleaseDC.argtypes             = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype              = ctypes.c_int
user32.PrintWindow.argtypes           = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype            = wintypes.BOOL
user32.GetWindowRect.argtypes         = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype          = wintypes.BOOL
user32.IsWindowVisible.argtypes       = [wintypes.HWND]
user32.IsWindowVisible.restype        = wintypes.BOOL
user32.IsWindow.argtypes              = [wintypes.HWND]
user32.IsWindow.restype               = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype  = wintypes.DWORD
user32.SetWindowPos.argtypes          = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype           = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes    = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype     = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes= [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes          = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype           = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes          = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype           = wintypes.BOOL
gdi32.DeleteDC.argtypes              = [wintypes.HDC]
gdi32.DeleteDC.restype               = wintypes.BOOL
gdi32.GetDIBits.argtypes             = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
gdi32.GetDIBits.restype              = ctypes.c_int


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize",          wintypes.DWORD),
        ("biWidth",         wintypes.LONG),
        ("biHeight",        wintypes.LONG),
        ("biPlanes",        wintypes.WORD),
        ("biBitCount",      wintypes.WORD),
        ("biCompression",   wintypes.DWORD),
        ("biSizeImage",     wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed",       wintypes.DWORD),
        ("biClrImportant",  wintypes.DWORD),
    ]


def capture_hwnd_image(hwnd: int) -> QImage:
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return QImage()
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 10 or h <= 10 or w > 900 or h > 400:
        return QImage()
    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return QImage()
    mem_dc = old_bmp = bmp = None
    try:
        mem_dc  = gdi32.CreateCompatibleDC(hwnd_dc)
        bmp     = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
        old_bmp = gdi32.SelectObject(mem_dc, bmp)
        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(hwnd, mem_dc, 0)
        if not ok:
            return QImage()
        bmi = BITMAPINFOHEADER()
        bmi.biSize, bmi.biWidth, bmi.biHeight = ctypes.sizeof(BITMAPINFOHEADER), w, -h
        bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
        buf   = ctypes.create_string_buffer(w * h * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        if lines == 0:
            return QImage()
        raw = buf.raw
        if not any(raw[::max(4, len(raw) // 200)]):
            return QImage()
        img = QImage(raw, w, h, w * 4, QImage.Format.Format_RGB32)
        return img.copy()
    except Exception:
        return QImage()
    finally:
        if old_bmp and mem_dc:
            gdi32.SelectObject(mem_dc, old_bmp)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def is_fullscreen_active() -> bool:
    try:
        state = ctypes.c_int(0)
        if shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            return state.value in (2, 3, 4)
    except Exception:
        pass
    return False


def send_global_media_key(cmd: str):
    vk_map = {"toggle": 0xB3, "next": 0xB0, "prev": 0xB1}
    vk = vk_map.get(cmd)
    if vk:
        try:
            user32.keybd_event(vk, 0, 0x0001, 0)
            user32.keybd_event(vk, 0, 0x0001 | 0x0002, 0)
        except Exception:
            pass


def scan_desktop_players() -> dict | None:
    found = None
    suffix_players = [
        (" - MusicBee", "MusicBee"), (" - VLC media player", "VLC"),
        (" - PotPlayer", "PotPlayer"), (" - foobar2000", "foobar2000"),
        (" [foobar2000]", "foobar2000"), (" - MPC-HC", "MPC-HC"),
        (" - MPC-BE", "MPC-BE"), (" - KMPlayer", "KMPlayer"),
    ]
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def enum_cb(hwnd, _lp):
        nonlocal found
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0 or length > 300:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        win_title = buf.value.strip()
        if not win_title:
            return True
        for suffix, player_name in suffix_players:
            if win_title.endswith(suffix):
                raw = win_title[:-len(suffix)].strip()
                if not raw or raw.lower() == player_name.lower():
                    return True
                playing = True
                for tag in ("[Paused]", "(Paused)", "- Paused"):
                    if tag.lower() in raw.lower():
                        playing, raw = False, raw.replace(tag, "").strip()
                parts = [p.strip() for p in raw.split(" - ", 1)]
                title, artist = (parts[0], parts[1]) if " - " in raw else (raw, player_name)
                found = {"active": True, "playing": playing, "title": title,
                         "artist": artist, "art": b"", "source": "desktop", "progress": -1}
                return False
        cls_buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls_buf, 64)
        if cls_buf.value == "TAIMPMainForm" and win_title.lower() != "aimp":
            artist, title = ([p.strip() for p in win_title.split(" - ", 1)] + ["AIMP"])[:2] \
                if " - " in win_title else ("AIMP", win_title)
            found = {"active": True, "playing": True, "title": title,
                     "artist": artist, "art": b"", "source": "desktop", "progress": -1}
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
        path   = urllib.parse.unquote(parsed.path)
        if len(path) > 2 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return path.replace("/", "\\")
    return src


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red()   + (b.red()   - a.red())   * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue()  + (b.blue()  - a.blue())  * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


# ══════════════════════════════════════════════════════════════════════════════
# Spring Physics  (improved with sub-stepping for stability)
# ══════════════════════════════════════════════════════════════════════════════
class SpringValue:
    __slots__ = ("value", "target", "velocity", "stiffness", "damping")

    def __init__(self, initial: float, stiffness: float = 300.0, damping: float = 24.0):
        self.value     = float(initial)
        self.target    = float(initial)
        self.velocity  = 0.0
        self.stiffness = stiffness
        self.damping   = damping

    def set_immediate(self, v: float):
        self.value = self.target = float(v)
        self.velocity = 0.0

    def step(self, dt: float) -> bool:
        # sub-step for stability
        sub = max(1, int(dt / 0.008))
        sub_dt = dt / sub
        for _ in range(sub):
            force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
            self.velocity += force * sub_dt
            self.value    += self.velocity * sub_dt
        if abs(self.value - self.target) < 0.08 and abs(self.velocity) < 0.08:
            self.value    = self.target
            self.velocity = 0.0
            return False
        return True


# ══════════════════════════════════════════════════════════════════════════════
# Popup Sniffer
# ══════════════════════════════════════════════════════════════════════════════
class PopupSnifferWorker(QObject):
    popup_captured = Signal(dict)

    TARGET_APPS = {
        "telegram.exe":       "Telegram",
        "ayugram.exe":        "Telegram",
        "kotatogram.exe":     "Telegram",
        "64gram.exe":         "Telegram",
        "unigram.exe":        "Telegram",
        "discord.exe":        "Discord",
        "vesktop.exe":        "Discord",
        "steam.exe":          "Steam",
        "steamwebhelper.exe": "Steam",
        "whatsapp.exe":       "WhatsApp",
        "viber.exe":          "Viber",
        "bale.exe":           "Bale",
        "eitaa.exe":          "Eitaa",
        "rubika.exe":         "Rubika",
    }

    def __init__(self, hide_original: bool = False):
        super().__init__()
        self._running      = True
        self.hide_original = hide_original
        self._my_pid       = os.getpid()
        self._pid_cache: dict[int, str] = {}
        self._seen_hwnds: set[int]      = set()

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

    def _scan_popups(self) -> list[tuple[int, str]]:
        hits = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (ex & WS_EX_TOPMOST) or not (ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)):
                return True
            if user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CAPTION:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in (self._my_pid, 0):
                return True
            app_label = self.TARGET_APPS.get(self._get_proc_name(pid.value))
            if not app_label:
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w, h = rect.right - rect.left, rect.bottom - rect.top
            if not (190 <= w <= 620 and 52 <= h <= 230) or w < h * 1.35:
                return True
            hits.append((int(hwnd), app_label))
            return True

        try:
            user32.EnumWindows(WNDENUMPROC(cb), 0)
        except Exception:
            pass
        return hits

    def _loop(self):
        log("[Sniffer] popup sniffer started")
        for hwnd, _ in self._scan_popups():
            self._seen_hwnds.add(hwnd)
        while self._running:
            time.sleep(0.18)
            current       = self._scan_popups()
            current_hwnds = {h for h, _ in current}
            self._seen_hwnds &= current_hwnds
            for hwnd, app_label in current:
                if hwnd in self._seen_hwnds:
                    continue
                self._seen_hwnds.add(hwnd)
                time.sleep(0.16)
                if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
                    continue
                img = capture_hwnd_image(hwnd)
                if img.isNull():
                    time.sleep(0.14)
                    img = capture_hwnd_image(hwnd)
                if not img.isNull():
                    log(f"[Sniffer] captured [{app_label}]")
                    if self.hide_original:
                        user32.SetWindowPos(hwnd, 0, -4000, -4000, 0, 0,
                                            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                    self.popup_captured.emit({"mode": "card", "app": app_label, "card_image": img})

    def stop(self):
        self._running = False


# ══════════════════════════════════════════════════════════════════════════════
# Media Worker
# ══════════════════════════════════════════════════════════════════════════════
class MediaWorker(QObject):
    media_updated = Signal(dict)

    def __init__(self):
        super().__init__()
        self._loop         = None
        self._session      = None
        self._active_src   = None
        self._running      = True
        self._last_key     = ""
        self._cached_art   = b""
        self._art_retries  = 0

    def start(self):
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._poll())

    async def _poll(self):
        manager = None
        if WINRT_AVAILABLE:
            try:
                manager = await MediaManager.request_async()
            except Exception:
                pass

        while self._running:
            try:
                emitted    = False
                best_s     = None
                fallback_s = None

                if manager:
                    for s in manager.get_sessions():
                        try:
                            if s.get_playback_info().playback_status == PlaybackStatus.PLAYING:
                                best_s = s
                                break
                        except Exception:
                            continue
                    if not best_s:
                        fallback_s = manager.get_current_session()

                if best_s:
                    emitted = await self._emit_winrt(best_s, True)

                if not emitted:
                    desktop = scan_desktop_players()
                    if desktop:
                        self._session = None
                        self._active_src = "desktop"
                        self._last_key = self._cached_art = ""
                        self.media_updated.emit(desktop)
                        emitted = True

                if not emitted and fallback_s:
                    info = fallback_s.get_playback_info()
                    emitted = await self._emit_winrt(
                        fallback_s, info.playback_status == PlaybackStatus.PLAYING)

                if not emitted:
                    self._session = None
                    self._active_src = None
                    self._last_key = ""
                    self._cached_art = b""
                    self._art_retries = 0
                    self.media_updated.emit({
                        "active": False, "playing": False,
                        "title": "", "artist": "", "art": b"",
                        "source": None, "progress": -1,
                    })
            except Exception:
                pass
            await asyncio.sleep(0.4)

    async def _emit_winrt(self, session, is_playing: bool) -> bool:
        try:
            props  = await session.try_get_media_properties_async()
            title  = (props.title  or "").strip()
            artist = (props.artist or "").strip()
            if not title:
                return False

            key = f"{title}::{artist}"
            if key != self._last_key or (not self._cached_art and self._art_retries < 4):
                if key != self._last_key:
                    self._last_key = key
                    self._cached_art = b""
                    self._art_retries = 0
                art = await self._read_thumbnail(props.thumbnail)
                if art:
                    self._cached_art = art
                else:
                    self._art_retries += 1

            # Try to get progress from timeline
            progress = -1.0
            try:
                tl = session.get_timeline_properties()
                pos = tl.position.total_seconds()
                dur = tl.end_time.total_seconds()
                if dur > 0:
                    progress = pos / dur
            except Exception:
                pass

            self._session    = session
            self._active_src = "winrt"
            self.media_updated.emit({
                "active": True, "playing": is_playing,
                "title": title, "artist": artist or "Unknown Artist",
                "art": self._cached_art, "source": "winrt",
                "progress": progress,
            })
            return True
        except Exception:
            return False

    async def _read_thumbnail(self, thumb_ref) -> bytes:
        if not thumb_ref:
            return b""
        try:
            stream = await thumb_ref.open_read_async()
            size   = int(stream.size)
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
        if self._active_src == "winrt" and self._loop and self._session:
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


# ══════════════════════════════════════════════════════════════════════════════
# Notification Worker
# ══════════════════════════════════════════════════════════════════════════════
class NotificationWorker(QObject):
    notification_received = Signal(dict)

    def __init__(self):
        super().__init__()
        self._running  = True
        self._db_path  = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
        self._tmp_dir  = os.path.join(tempfile.gettempdir(), "dynamic_notch_wpn")
        self._last_id  = 0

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
            dst_db  = os.path.join(self._tmp_dir, "wpn.db")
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

    def _clean_app_name(self, primary_id: str) -> str:
        if not primary_id:
            return "Windows"
        low = primary_id.lower()
        for key, label in [
            ("telegram", "Telegram"), ("whatsapp", "WhatsApp"), ("discord", "Discord"),
            ("chrome", "Chrome"), ("msedge", "Edge"), ("firefox", "Firefox"),
            ("spotify", "Spotify"), ("steam", "Steam"), ("outlook", "Outlook"),
            ("mail", "Mail"), ("security", "Windows Security"), ("snipping", "Snipping Tool"),
        ]:
            if key in low:
                return label
        name = primary_id.split("!")[-1].split("\\")[-1].split("_")[0]
        if "." in name:
            name = name.split(".")[-1]
        return name[:18] or "Notification"

    def _parse_payload(self, payload) -> tuple[str, str, str]:
        if not payload:
            return "", "", ""
        xml_str = payload.decode("utf-8", errors="ignore") if isinstance(payload, (bytes, bytearray)) else str(payload)
        try:
            root   = ET.fromstring(xml_str)
            texts  = []
            icon_path = ""
            for elem in root.iter():
                tag = elem.tag.lower()
                if tag.endswith("text") and elem.text:
                    t = elem.text.strip()
                    if t:
                        texts.append(t)
                elif tag.endswith("image"):
                    local = uri_to_local_path(elem.attrib.get("src", ""))
                    if local and os.path.exists(local):
                        if elem.attrib.get("placement", "").lower() == "applogooverride" or not icon_path:
                            icon_path = local
            if not texts:
                return "", "", icon_path
            return texts[0], (" — ".join(texts[1:]) if len(texts) > 1 else ""), icon_path
        except Exception:
            return "", "", ""

    def _watch_loop(self):
        if not os.path.exists(self._db_path):
            return
        rows = self._query_db("SELECT MAX(Id) FROM Notification")
        if rows and rows[0][0] is not None:
            self._last_id = int(rows[0][0])
        log(f"[Notif] watching (last id: {self._last_id})")
        while self._running:
            time.sleep(0.6)
            rows = self._query_db(
                """
                SELECT n.Id, n.Type, n.Payload, h.PrimaryId
                FROM Notification n
                LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId
                WHERE n.Id > ? AND n.Payload IS NOT NULL
                ORDER BY n.Id ASC
                """,
                (self._last_id,),
            )
            for nid, ntype, payload, primary_id in rows:
                self._last_id = max(self._last_id, int(nid))
                if ntype and str(ntype).lower() not in ("toast", ""):
                    continue
                title, body, icon_path = self._parse_payload(payload)
                if title or body:
                    app_name = self._clean_app_name(primary_id)
                    log(f"[Notif] [{app_name}] {title}")
                    self.notification_received.emit({
                        "mode": "text", "app": app_name,
                        "title": title or app_name, "body": body, "icon_path": icon_path,
                    })

    def stop(self):
        self._running = False


# ══════════════════════════════════════════════════════════════════════════════
# Drawing helpers
# ══════════════════════════════════════════════════════════════════════════════

APP_COLORS = {
    "Telegram":  "#2AABEE",
    "WhatsApp":  "#25D366",
    "Discord":   "#5865F2",
    "Chrome":    "#FBBC04",
    "Steam":     "#1B6BA8",
    "Spotify":   "#1DB954",
    "Edge":      "#0078D4",
    "Firefox":   "#FF6611",
    "Outlook":   "#0078D4",
    "Mail":      "#0078D4",
    "Viber":     "#7360F2",
    "Rubika":    "#FF5A5F",
}


def _elide(text: str, font: QFont, width: int) -> str:
    return QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, width)


def _pill_path(rect: QRectF, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


def _notch_path(rect: QRectF, r: float) -> QPainterPath:
    """macOS‑style notch: connects flush to top edge with ear curves."""
    ear  = 11.0
    path = QPainterPath()
    x0, x1 = rect.left(), rect.right()
    y0, y1 = 0.0, rect.bottom()
    path.moveTo(x0 - ear, y0)
    path.quadTo(x0, y0, x0, y0 + ear)
    path.lineTo(x0, y1 - r)
    path.quadTo(x0, y1, x0 + r, y1)
    path.lineTo(x1 - r, y1)
    path.quadTo(x1, y1, x1, y1 - r)
    path.lineTo(x1, y0 + ear)
    path.quadTo(x1, y0, x1 + ear, y0)
    path.closeSubpath()
    return path


# ══════════════════════════════════════════════════════════════════════════════
# DynamicNotchWindow – main widget
# ══════════════════════════════════════════════════════════════════════════════
class DynamicNotchWindow(QWidget):

    # ── island size targets per state ──────────────────────────────────────
    _SIZES = {
        "idle":           (126,  30, 15),
        "hover_idle":     (175,  38, 18),
        "media_compact":  (235,  36, 18),
        "media_expanded": (390, 128, 28),
        "hud":            (250,  44, 20),
        "notif_text_sm":  (355,  68, 24),
        "notif_text_lg":  (365,  92, 24),
        "notif_card":     (376, 100, 24),   # h adjusted dynamically
    }

    def __init__(self):
        super().__init__()
        self.cfg = load_config()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self.W_MAX = 520
        self.H_MAX = 220
        self.resize(self.W_MAX, self.H_MAX)
        self._center_on_top()

        self.style_mode  = self.cfg.get("style_mode", "top_notch")
        self.glow_effect = self.cfg.get("glow_effect", True)

        # ── state flags ───────────────────────────────────────────────────
        self.is_hovered   = False
        self.hovered_btn  = None   # "prev"|"toggle"|"next"

        # media
        self.media_data   = {"active": False, "playing": False,
                              "title": "", "artist": "", "art": b"", "progress": -1}
        self.album_pixmap = QPixmap()
        self._blur_pixmap = QPixmap()      # pre-blurred art for bg

        # hud
        self.hud_active   = False
        self.hud_title    = ""
        self.hud_subtitle = ""
        self.hud_color    = CLR_ACCENT
        self.hud_icon     = ""             # emoji icon for hud
        self.hud_timer    = QTimer(self)
        self.hud_timer.setSingleShot(True)
        self.hud_timer.timeout.connect(self._clear_hud)

        # notification
        self.notif_active  = False
        self.notif_mode    = "text"
        self.notif_data    = {"app": "", "title": "", "body": "", "icon_path": ""}
        self.notif_pixmap  = QPixmap()
        self.card_pixmap   = QPixmap()
        self.notif_timer   = QTimer(self)
        self.notif_timer.setSingleShot(True)
        self.notif_timer.timeout.connect(self._clear_notif)

        # progress bar animation (smooth)
        self._progress_sp  = SpringValue(0.0, stiffness=80.0, damping=14.0)

        # ── spring values ─────────────────────────────────────────────────
        self.sp_w = SpringValue(126.0, stiffness=320.0, damping=25.0)
        self.sp_h = SpringValue( 30.0, stiffness=320.0, damping=25.0)
        self.sp_r = SpringValue( 15.0, stiffness=320.0, damping=26.0)
        self.sp_y = SpringValue(  0.0 if self.style_mode == "top_notch" else 10.0,
                                stiffness=270.0, damping=25.0)
        # glow intensity spring
        self.sp_glow = SpringValue(0.0, stiffness=120.0, damping=16.0)

        # button rects (updated each paint)
        self.btn_prev_rect = QRectF()
        self.btn_play_rect = QRectF()
        self.btn_next_rect = QRectF()

        # animation
        self._last_time  = time.perf_counter()
        self.anim_phase  = 0.0
        self.idle_phase  = 0.0   # slow breathe for idle dot
        self._frame      = 0

        # ── timers ────────────────────────────────────────────────────────
        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self._tick)
        self.render_timer.start(16)   # ~60 fps

        self.sys_timer = QTimer(self)
        self.sys_timer.timeout.connect(self._poll_system)
        self.sys_timer.start(1000)
        self._last_plugged = None
        self._poll_system(initial=True)

        # ── workers ───────────────────────────────────────────────────────
        self.media_worker = MediaWorker()
        self.media_worker.media_updated.connect(self._on_media_update)
        self.media_worker.start()

        self.notif_worker = NotificationWorker()
        self.notif_worker.notification_received.connect(self._on_notification)
        self.notif_worker.start()

        self.sniffer_worker = PopupSnifferWorker(
            hide_original=bool(self.cfg.get("hide_original", False)))
        self.sniffer_worker.popup_captured.connect(self._on_notification)
        self.sniffer_worker.start()

        self._update_targets()

    # ── geometry ──────────────────────────────────────────────────────────────
    def _center_on_top(self):
        screen = QApplication.primaryScreen().geometry()
        self.move(screen.x() + (screen.width() - self.W_MAX) // 2, screen.y())

    def _current_pill_rect(self) -> QRectF:
        w = max(80.0, self.sp_w.value)
        h = max(24.0, self.sp_h.value)
        x = (self.W_MAX - w) / 2.0
        y = max(0.0, self.sp_y.value)
        return QRectF(x, y, w, h)

    # ── system polling ────────────────────────────────────────────────────────
    def _poll_system(self, initial: bool = False):
        if is_fullscreen_active():
            if self.isVisible():
                self.hide()
            return
        elif not self.isVisible():
            self.show()

        bat = psutil.sensors_battery()
        if bat is not None:
            if not initial and self._last_plugged is not None and bat.power_plugged != self._last_plugged:
                if bat.power_plugged:
                    self.show_hud("Charging", f"{bat.percent:.0f}%", CLR_ACCENT)
                else:
                    self.show_hud("On Battery", f"{bat.percent:.0f}%", CLR_AMBER)
            self._last_plugged = bat.power_plugged

    # ── HUD ───────────────────────────────────────────────────────────────────
    def show_hud(self, title: str, subtitle: str, color: QColor, duration_ms: int = 3000):
        self.hud_title    = title
        self.hud_subtitle = subtitle
        self.hud_color    = color
        self.hud_active   = True
        self._update_targets()
        self.hud_timer.start(duration_ms)

    def _clear_hud(self):
        self.hud_active = False
        self._update_targets()

    # ── Notification ──────────────────────────────────────────────────────────
    def _on_notification(self, data: dict):
        self.notif_mode   = data.get("mode", "text")
        self.notif_data   = data
        self.notif_pixmap = QPixmap()
        self.card_pixmap  = QPixmap()

        if self.notif_mode == "card":
            img = data.get("card_image")
            if isinstance(img, QImage) and not img.isNull():
                self.card_pixmap = QPixmap.fromImage(img)
        else:
            icon_path = data.get("icon_path", "")
            if icon_path and os.path.exists(icon_path):
                pix = QPixmap(icon_path)
                if not pix.isNull():
                    self.notif_pixmap = pix

        self.notif_active = True
        self._update_targets()
        self.update()
        if not self.is_hovered:
            self.notif_timer.start(5000)

    def _clear_notif(self):
        if self.is_hovered:
            return
        self.notif_active = False
        self._update_targets()

    # ── Media ─────────────────────────────────────────────────────────────────
    def _on_media_update(self, data: dict):
        old_art = self.media_data.get("art", b"")
        self.media_data = data

        if data["art"] and data["art"] != old_art:
            img = QImage.fromData(data["art"])
            if not img.isNull():
                self.album_pixmap = QPixmap.fromImage(img)
                # pre-compute a small blurred version for bg
                small = img.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
                self._blur_pixmap = QPixmap.fromImage(small)
        elif not data["art"]:
            self.album_pixmap = QPixmap()
            self._blur_pixmap = QPixmap()

        # smooth progress target
        prog = data.get("progress", -1)
        if prog >= 0:
            self._progress_sp.target = float(prog)

        self._update_targets()

    # ── Spring targets ────────────────────────────────────────────────────────
    def _update_targets(self):
        self.sp_y.target = 0.0 if self.style_mode == "top_notch" else 10.0

        if self.notif_active:
            if self.notif_mode == "card" and not self.card_pixmap.isNull():
                tw   = 376.0
                iw   = tw - 24.0
                ratio = self.card_pixmap.height() / max(1, self.card_pixmap.width())
                ih   = max(64.0, min(130.0, iw * ratio))
                self.sp_w.target = tw
                self.sp_h.target = ih + 24.0
                self.sp_r.target = 24.0
            else:
                self.sp_w.target = 365.0
                self.sp_h.target = 92.0 if self.notif_data.get("body") else 72.0
                self.sp_r.target = 24.0
            self.sp_glow.target = 0.3
        elif self.is_hovered and self.media_data["active"]:
            self.sp_w.target = 390.0
            self.sp_h.target = 158.0
            self.sp_r.target = 28.0
            self.sp_glow.target = 0.6 if self.media_data["playing"] else 0.25
        elif self.hud_active:
            self.sp_w.target = 250.0
            self.sp_h.target = 44.0
            self.sp_r.target = 20.0
            self.sp_glow.target = 0.4
        elif self.media_data["active"]:
            self.sp_w.target = 240.0
            self.sp_h.target = 36.0
            self.sp_r.target = 18.0
            self.sp_glow.target = 0.2 if self.media_data["playing"] else 0.1
        elif self.is_hovered:
            self.sp_w.target = 175.0
            self.sp_h.target = 38.0
            self.sp_r.target = 18.0
            self.sp_glow.target = 0.15
        else:
            self.sp_w.target = 126.0
            self.sp_h.target = 30.0
            self.sp_r.target = 15.0
            self.sp_glow.target = 0.0

    # ── Tick ──────────────────────────────────────────────────────────────────
    def _tick(self):
        now = time.perf_counter()
        dt  = min(now - self._last_time, 0.033)
        self._last_time = now
        self._frame    += 1

        # check hover via cursor position
        if self.is_hovered:
            local = self.mapFromGlobal(QCursor.pos())
            hit   = self._current_pill_rect().adjusted(-14, -10, 14, 14)
            if not hit.contains(QPointF(local)):
                self.is_hovered  = False
                self.hovered_btn = None
                self.setCursor(Qt.CursorShape.ArrowCursor)
                if self.notif_active:
                    self.notif_timer.start(1200)
                self._update_targets()

        moving  = False
        moving |= self.sp_w.step(dt)
        moving |= self.sp_h.step(dt)
        moving |= self.sp_r.step(dt)
        moving |= self.sp_y.step(dt)
        moving |= self.sp_glow.step(dt)
        moving |= self._progress_sp.step(dt)

        if self.media_data["playing"] and not self.notif_active:
            self.anim_phase += dt * 7.5
            moving = True

        self.idle_phase += dt * 1.2
        moving |= (self._frame % 60 == 0)   # breathe dot refresh

        if moving:
            self.update()

    # ── Mouse events ──────────────────────────────────────────────────────────
    def mouseMoveEvent(self, event):
        pos  = event.position()
        pill = self._current_pill_rect()

        if pill.contains(pos) and not self.is_hovered:
            self.is_hovered = True
            if self.notif_active:
                self.notif_timer.stop()
            self._update_targets()

        self.hovered_btn = None
        if self.notif_active and pill.contains(pos):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return

        if self.is_hovered and self.media_data["active"]:
            if self.btn_prev_rect.contains(pos):
                self.hovered_btn = "prev"
            elif self.btn_play_rect.contains(pos):
                self.hovered_btn = "toggle"
            elif self.btn_next_rect.contains(pos):
                self.hovered_btn = "next"

        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hovered_btn
                       else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self.notif_active and self._current_pill_rect().contains(pos):
                self.notif_timer.stop()
                self.notif_active = False
                self._update_targets()
                return
            if self.is_hovered and self.media_data["active"]:
                for key, rect in [("prev", self.btn_prev_rect),
                                   ("toggle", self.btn_play_rect),
                                   ("next", self.btn_next_rect)]:
                    if rect.contains(pos):
                        self.media_worker.send_command(key)
                        break
        elif event.button() == Qt.MouseButton.RightButton:
            self._open_context_menu(event.globalPosition().toPoint())

    # ── Context menu ──────────────────────────────────────────────────────────
    def _open_context_menu(self, global_pos):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #1C1C1E;
                color: #FFFFFF;
                border: 1px solid #3A3A3C;
                border-radius: 10px;
                padding: 5px;
                font-family: "Segoe UI";
                font-size: 13px;
            }
            QMenu::item { padding: 7px 18px; border-radius: 6px; }
            QMenu::item:selected { background-color: #0A84FF; }
            QMenu::separator { height: 1px; background: #3A3A3C; margin: 4px 10px; }
        """)

        a_notch   = QAction("Top Notch  (macOS style)", self, checkable=True,
                             checked=(self.style_mode == "top_notch"))
        a_capsule = QAction("Floating Capsule",          self, checkable=True,
                             checked=(self.style_mode == "capsule"))
        a_startup = QAction("Run at Windows Startup",    self, checkable=True,
                             checked=is_run_at_startup())
        a_hide    = QAction("Hide Original Popup",       self, checkable=True,
                             checked=self.sniffer_worker.hide_original)
        a_glow    = QAction("Glow Effect",               self, checkable=True,
                             checked=self.glow_effect)
        a_tnotif  = QAction("Test Notification",         self)
        a_thud    = QAction("Test Battery HUD",          self)
        a_tmed    = QAction("Test Media",                self)
        a_quit    = QAction("Quit",                      self)

        a_notch.triggered.connect(lambda: self._set_style("top_notch"))
        a_capsule.triggered.connect(lambda: self._set_style("capsule"))
        a_startup.triggered.connect(self._toggle_startup)
        a_hide.triggered.connect(self._toggle_hide_original)
        a_glow.triggered.connect(self._toggle_glow)
        a_tnotif.triggered.connect(lambda: self._on_notification({
            "mode": "text", "app": "Telegram", "title": "ممد",
            "body": "سید بیا گیم ردیفه، همه آنلاینن!", "icon_path": "",
        }))
        a_thud.triggered.connect(lambda: self.show_hud("Charging", "85%", CLR_ACCENT))
        a_tmed.triggered.connect(lambda: self._on_media_update({
            "active": True, "playing": True,
            "title": "Blinding Lights", "artist": "The Weeknd",
            "art": b"", "source": "test", "progress": 0.42,
        }))
        a_quit.triggered.connect(self._quit_app)

        for a in (a_notch, a_capsule):
            menu.addAction(a)
        menu.addSeparator()
        for a in (a_startup, a_hide, a_glow):
            menu.addAction(a)
        menu.addSeparator()
        for a in (a_tnotif, a_thud, a_tmed):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(a_quit)
        menu.exec(global_pos)

    def _toggle_startup(self, checked: bool):
        ok = set_run_at_startup(checked)
        if ok:
            self.show_hud("Startup", "ON" if checked else "OFF",
                          CLR_ACCENT if checked else CLR_AMBER, duration_ms=2200)

    def _toggle_hide_original(self, checked: bool):
        self.sniffer_worker.hide_original = checked
        self.cfg["hide_original"] = checked
        save_config(self.cfg)

    def _toggle_glow(self, checked: bool):
        self.glow_effect = checked
        self.cfg["glow_effect"] = checked
        save_config(self.cfg)

    def _set_style(self, mode: str):
        self.style_mode = mode
        self.cfg["style_mode"] = mode
        save_config(self.cfg)
        self.sp_y.target = 0.0 if mode == "top_notch" else 10.0
        self._update_targets()

    def _quit_app(self):
        self.media_worker.stop()
        self.notif_worker.stop()
        self.sniffer_worker.stop()
        QApplication.quit()

    # ══════════════════════════════════════════════════════════════════════════
    # PAINTING
    # ══════════════════════════════════════════════════════════════════════════
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)

        rect = self._current_pill_rect()
        r    = max(8.0, self.sp_r.value)
        path = (_notch_path(rect, r) if self.style_mode == "top_notch"
                else _pill_path(rect, r))

        # ── Glow layer (drawn below the pill) ─────────────────────────────
        if self.glow_effect:
            g_alpha = self.sp_glow.value
            if g_alpha > 0.01:
                self._draw_glow(p, rect, g_alpha)

        # ── Pill background ───────────────────────────────────────────────
        # If album art available paint a subtle blurred art strip behind content
        if not self._blur_pixmap.isNull() and self.media_data["active"] and not self.notif_active:
            self._draw_art_bg(p, path, rect)
        else:
            p.fillPath(path, CLR_BG)

        # subtle border for capsule mode
        if self.style_mode == "capsule":
            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawPath(path)

        # ── Clip to pill shape ────────────────────────────────────────────
        p.setClipPath(path)

        # ── Content layer ─────────────────────────────────────────────────
        if self.notif_active:
            alpha = max(0.0, min(1.0, (rect.width() - 180.0) / 140.0))
            p.setOpacity(alpha)
            if self.notif_mode == "card" and not self.card_pixmap.isNull():
                self._draw_card_notification(p, rect)
            else:
                self._draw_text_notification(p, rect)
            p.setOpacity(1.0)
            return

        expand_prog = max(0.0, min(1.0, (rect.height() - 50.0) / 95.0))

        if self.hud_active and expand_prog < 0.3:
            self._draw_hud(p, rect)
            return

        if self.media_data["active"]:
            if expand_prog > 0.15:
                p.setOpacity(expand_prog)
                self._draw_expanded_media(p, rect)
                p.setOpacity(1.0)
            else:
                compact_alpha = max(0.0, 1.0 - expand_prog * 5.0)
                p.setOpacity(compact_alpha)
                self._draw_compact_media(p, rect)
                p.setOpacity(1.0)
        else:
            self._draw_idle(p, rect)

    # ── Glow ──────────────────────────────────────────────────────────────────
    def _draw_glow(self, p: QPainter, rect: QRectF, alpha: float):
        cx, cy = rect.center().x(), rect.center().y()
        rw, rh = rect.width() * 0.7, rect.height() * 1.6

        # Determine glow colour
        if self.hud_active:
            g_clr = self.hud_color
        elif self.media_data["active"] and self.media_data["playing"]:
            g_clr = CLR_ACCENT
        elif self.notif_active:
            app = self.notif_data.get("app", "")
            g_clr = QColor(APP_COLORS.get(app, "#0A84FF"))
        else:
            g_clr = QColor(80, 80, 100)

        grad = QRadialGradient(cx, cy + rh * 0.1, max(rw, rh))
        c0   = QColor(g_clr)
        c0.setAlphaF(alpha * 0.55)
        c1   = QColor(g_clr)
        c1.setAlphaF(0.0)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(1.0, c1)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, cy + rh * 0.08), rw, rh)

    # ── Art background ────────────────────────────────────────────────────────
    def _draw_art_bg(self, p: QPainter, path: QPainterPath, rect: QRectF):
        p.fillPath(path, CLR_BG)
        if self._blur_pixmap.isNull():
            return
        p.save()
        p.setClipPath(path)
        scaled = self._blur_pixmap.scaled(
            int(rect.width()), int(rect.height()),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        p.setOpacity(0.18)
        p.drawPixmap(int(rect.x()), int(rect.y()), scaled)
        # dark overlay so text is readable
        p.setOpacity(0.72)
        p.fillRect(rect, CLR_BG)
        p.setOpacity(1.0)
        p.restore()

    # ── Idle state ────────────────────────────────────────────────────────────
    def _draw_idle(self, p: QPainter, rect: QRectF):
        if self.is_hovered:
            # show time when hovered
            now_t    = time.localtime()
            time_str = f"{now_t.tm_hour:02d}:{now_t.tm_min:02d}"
            p.setFont(QFont(FONT_UI, 9, QFont.Weight.DemiBold))
            p.setPen(QColor(210, 210, 215))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, time_str)
        # else: completely empty / pure black pill – no dot

    # ── HUD ───────────────────────────────────────────────────────────────────
    def _draw_hud(self, p: QPainter, rect: QRectF):
        # small drawn icon on the left
        icon_s = 16.0
        icon_x = rect.left() + 14
        icon_y = rect.center().y() - icon_s / 2.0
        icon_r = QRectF(icon_x, icon_y, icon_s, icon_s)
        self._draw_hud_icon(p, icon_r, self.hud_color)

        # title text
        p.setFont(QFont(FONT_UI, 10, QFont.Weight.DemiBold))
        p.setPen(QColor(240, 240, 245))
        p.drawText(QRectF(icon_x + icon_s + 7, rect.top(), 130, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self.hud_title)
        # right: value coloured
        p.setFont(QFont(FONT_UI, 11, QFont.Weight.Bold))
        p.setPen(self.hud_color)
        p.drawText(QRectF(rect.right() - 76, rect.top(), 64, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   self.hud_subtitle)

    def _draw_hud_icon(self, p: QPainter, rect: QRectF, color: QColor):
        """Draw a battery / bolt icon depending on hud_color."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = rect.center().x(), rect.center().y()
        w,  h  = rect.width(),       rect.height()

        if self.hud_color == CLR_ACCENT:
            # Lightning bolt (charging)
            bolt = QPainterPath()
            bolt.moveTo(cx + w * 0.1,  cy - h * 0.48)
            bolt.lineTo(cx - w * 0.22, cy + h * 0.04)
            bolt.lineTo(cx + w * 0.08, cy + h * 0.04)
            bolt.lineTo(cx - w * 0.1,  cy + h * 0.48)
            bolt.lineTo(cx + w * 0.26, cy - h * 0.04)
            bolt.lineTo(cx + w * 0.0,  cy - h * 0.04)
            bolt.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawPath(bolt)
        else:
            # Battery body
            bw, bh = w * 0.72, h * 0.46
            bx = cx - bw / 2
            by = cy - bh / 2
            pen = QPen(color, 1.5)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
            # nub
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(bx + bw, cy - h * 0.1, w * 0.1, h * 0.2), 1.0, 1.0)
            # fill bar (low battery = amber, medium)
            fill_pct = 0.35
            p.drawRoundedRect(QRectF(bx + 2, by + 2, (bw - 4) * fill_pct, bh - 4), 1.5, 1.5)
        p.restore()

    # ── Custom media control icons (pure QPainter, no emoji) ─────────────────
    def _draw_media_icon(self, p: QPainter, key: str, rect: QRectF, color: QColor):
        """Draw prev / toggle / next icons with QPainter paths — no fonts/emoji."""
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        cx = rect.center().x()
        cy = rect.center().y()

        if key == "toggle":
            if self.media_data["playing"]:
                # Pause — two rounded rectangles
                bar_w, bar_h = 3.5, 13.0
                gap = 4.0
                for dx in (-gap / 2 - bar_w, gap / 2):
                    p.drawRoundedRect(
                        QRectF(cx + dx, cy - bar_h / 2, bar_w, bar_h), 1.5, 1.5)
            else:
                # Play — filled triangle pointing right
                tri = QPainterPath()
                s   = 11.0
                tri.moveTo(cx - s * 0.4,  cy - s * 0.5)
                tri.lineTo(cx + s * 0.6,  cy)
                tri.lineTo(cx - s * 0.4,  cy + s * 0.5)
                tri.closeSubpath()
                p.drawPath(tri)

        elif key == "prev":
            # Two left-pointing triangles (skip-back shape)
            s = 7.0
            for ox in (3.5, -2.0):
                tri = QPainterPath()
                tri.moveTo(cx + ox + s * 0.4,  cy - s * 0.55)
                tri.lineTo(cx + ox - s * 0.6,  cy)
                tri.lineTo(cx + ox + s * 0.4,  cy + s * 0.55)
                tri.closeSubpath()
                p.drawPath(tri)
            # vertical bar on left
            p.drawRoundedRect(QRectF(cx - 7.5, cy - 5.5, 2.5, 11.0), 1.0, 1.0)

        elif key == "next":
            # Two right-pointing triangles (skip-forward shape)
            s = 7.0
            for ox in (-3.5, 2.0):
                tri = QPainterPath()
                tri.moveTo(cx + ox - s * 0.4,  cy - s * 0.55)
                tri.lineTo(cx + ox + s * 0.6,  cy)
                tri.lineTo(cx + ox - s * 0.4,  cy + s * 0.55)
                tri.closeSubpath()
                p.drawPath(tri)
            # vertical bar on right
            p.drawRoundedRect(QRectF(cx + 5.0, cy - 5.5, 2.5, 11.0), 1.0, 1.0)

        p.restore()

    # ── Visualizer bars ───────────────────────────────────────────────────────
    def _draw_visualizer(self, p: QPainter, x: float, cy: float, active: bool):
        bar_w  = 2.5
        gap    = 2.5
        color  = CLR_ACCENT if active else CLR_GREY1
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for i in range(5):
            h = (4.0 + 10.0 * (0.5 + 0.5 * math.sin(self.anim_phase + i * 1.1))) if active else 3.5
            bx = x + i * (bar_w + gap)
            p.drawRoundedRect(QRectF(bx, cy - h / 2.0, bar_w, h), 1.2, 1.2)

    # ── Custom note icon (no font/emoji) ─────────────────────────────────────
    def _draw_note_icon(self, p: QPainter, rect: QRectF, color: QColor):
        """Draw a simple musical note with QPainter lines/ellipses."""
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        cx = rect.center().x()
        cy = rect.center().y()
        s  = rect.height() * 0.22   # scale unit

        # note head (filled ellipse, slightly tilted)
        p.drawEllipse(QPointF(cx - s * 0.5, cy + s * 1.1), s * 1.0, s * 0.75)
        # stem
        pen = QPen(color, max(1.0, s * 0.55))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(cx + s * 0.45, cy + s * 0.5),
                   QPointF(cx + s * 0.45, cy - s * 1.5))
        # flag
        flag = QPainterPath()
        flag.moveTo(cx + s * 0.45, cy - s * 1.5)
        flag.cubicTo(cx + s * 2.2,  cy - s * 1.5,
                     cx + s * 2.0,  cy - s * 0.2,
                     cx + s * 0.45, cy - s * 0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(flag)
        p.restore()

    # ── Album art ─────────────────────────────────────────────────────────────
    def _draw_rounded_art(self, p: QPainter, target: QRectF, radius: float):
        art_path = QPainterPath()
        art_path.addRoundedRect(target, radius, radius)
        p.save()
        p.setClipPath(art_path)
        if not self.album_pixmap.isNull():
            scaled = self.album_pixmap.scaled(
                int(target.width() * 2), int(target.height() * 2),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(target, scaled, QRectF(scaled.rect()))
        else:
            p.fillRect(target, CLR_GREY3)
            # draw a small musical note with QPainter
            self._draw_note_icon(p, target,
                                 CLR_ACCENT if self.media_data["playing"] else CLR_GREY1)
        p.restore()
        # subtle border
        p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        p.drawRoundedRect(target, radius, radius)

    # ── Compact media ─────────────────────────────────────────────────────────
    def _draw_compact_media(self, p: QPainter, rect: QRectF):
        art_s = 22.0
        art_r = QRectF(rect.left() + 10, rect.center().y() - art_s / 2.0, art_s, art_s)
        self._draw_rounded_art(p, art_r, 6.0)

        viz_x = rect.right() - 38
        font  = QFont(FONT_UI, 9, QFont.Weight.DemiBold)
        tw    = viz_x - art_r.right() - 14
        p.setFont(font)
        p.setPen(QColor(235, 235, 240))
        elided = _elide(self.media_data["title"], font, int(tw))
        p.drawText(QRectF(art_r.right() + 8, rect.top(), tw, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        self._draw_visualizer(p, viz_x, rect.center().y(), self.media_data["playing"])

    # ── Expanded media ────────────────────────────────────────────────────────
    def _draw_expanded_media(self, p: QPainter, rect: QRectF):
        pad      = 16.0
        art_s    = 76.0
        art_rect = QRectF(rect.left() + pad, rect.top() + pad, art_s, art_s)
        self._draw_rounded_art(p, art_rect, 16.0)

        tx   = art_rect.right() + 14
        tw   = rect.right() - tx - 44

        # title
        tfont = QFont(FONT_UI, 11, QFont.Weight.Bold)
        p.setFont(tfont)
        p.setPen(CLR_WHITE)
        title  = _elide(self.media_data["title"], tfont, int(tw))
        p.drawText(QRectF(tx, art_rect.top() + 4, tw, 24),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        # artist
        afont = QFont(FONT_UI, 9)
        p.setFont(afont)
        p.setPen(CLR_GREY2)
        artist = _elide(self.media_data["artist"], afont, int(tw))
        p.drawText(QRectF(tx, art_rect.top() + 30, tw, 20),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, artist)

        # visualizer (top-right corner)
        self._draw_visualizer(p, rect.right() - 42, art_rect.top() + 28,
                               self.media_data["playing"])

        # ── progress bar ──────────────────────────────────────────────────
        prog = self._progress_sp.value
        bar_y  = art_rect.bottom() + 10
        bar_x  = rect.left() + pad
        bar_w  = rect.width() - pad * 2
        bar_h  = 3.0

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 1.5, 1.5)
        if prog >= 0:
            fill_w = bar_w * max(0.0, min(1.0, prog))
            p.setBrush(CLR_ACCENT if self.media_data["playing"] else CLR_GREY1)
            p.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 1.5, 1.5)
            # scrubber dot
            if prog > 0.01:
                p.setBrush(CLR_WHITE)
                p.drawEllipse(QPointF(bar_x + fill_w, bar_y + bar_h / 2), 4.0, 4.0)

        # ── control buttons ───────────────────────────────────────────────
        btn_y  = bar_y + 14
        btn_h  = 28.0
        cx     = rect.center().x()
        self.btn_prev_rect = QRectF(cx - 70, btn_y, 34, btn_h)
        self.btn_play_rect = QRectF(cx - 20, btn_y, 40, btn_h)
        self.btn_next_rect = QRectF(cx + 34, btn_y, 34, btn_h)

        for key, b_rect in [("prev", self.btn_prev_rect),
                             ("toggle", self.btn_play_rect),
                             ("next", self.btn_next_rect)]:
            # hover bg
            if self.hovered_btn == key:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 40))
                p.drawRoundedRect(b_rect, 9, 9)
            clr = CLR_WHITE if self.hovered_btn == key else QColor(220, 220, 225)
            self._draw_media_icon(p, key, b_rect, clr)

    # ── Text notification ─────────────────────────────────────────────────────
    def _draw_text_notification(self, p: QPainter, rect: QRectF):
        app_name = self.notif_data.get("app", "Windows")
        title    = self.notif_data.get("title", "")
        body     = self.notif_data.get("body", "")

        badge_s = 46.0
        badge_r = QRectF(rect.left() + 14, rect.center().y() - badge_s / 2.0, badge_s, badge_s)

        if not self.notif_pixmap.isNull():
            clip = QPainterPath()
            clip.addRoundedRect(badge_r, 12.0, 12.0)
            p.save()
            p.setClipPath(clip)
            sc = self.notif_pixmap.scaled(
                int(badge_s * 2), int(badge_s * 2),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(badge_r, sc, QRectF(sc.rect()))
            p.restore()
        else:
            clr = QColor(APP_COLORS.get(app_name, "#0A84FF"))
            p.setPen(Qt.PenStyle.NoPen)
            # gradient badge
            grad = QLinearGradient(badge_r.topLeft(), badge_r.bottomRight())
            lighter = QColor(clr)
            lighter.setAlphaF(0.8)
            grad.setColorAt(0.0, lighter)
            grad.setColorAt(1.0, clr)
            p.setBrush(grad)
            p.drawRoundedRect(badge_r, 13.0, 13.0)
            p.setPen(CLR_WHITE)
            p.setFont(QFont(FONT_UI, 15, QFont.Weight.Bold))
            p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, app_name[0].upper())

        tx   = badge_r.right() + 12
        tw   = rect.right() - tx - 14
        ty   = rect.top() + 11

        # app label
        p.setFont(QFont(FONT_UI, 7, QFont.Weight.DemiBold))
        p.setPen(CLR_GREY1)
        p.drawText(QRectF(tx, ty, tw, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   app_name.upper())

        # title
        tfont = QFont(FONT_UI, 10, QFont.Weight.Bold)
        p.setFont(tfont)
        p.setPen(CLR_WHITE)
        talign = (Qt.AlignmentFlag.AlignRight if is_rtl(title) else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        p.drawText(QRectF(tx, ty + 16, tw, 22), talign, _elide(title, tfont, int(tw)))

        if body:
            bfont = QFont(FONT_UI, 9)
            p.setFont(bfont)
            p.setPen(QColor(200, 200, 205))
            balign = (Qt.AlignmentFlag.AlignRight if is_rtl(body) else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
            p.drawText(QRectF(tx, ty + 40, tw, 20), balign, _elide(body, bfont, int(tw)))

        # animated accent line at bottom
        line_alpha = int(140 + 60 * math.sin(self.idle_phase * 2))
        app_clr = QColor(APP_COLORS.get(app_name, "#0A84FF"))
        app_clr.setAlpha(line_alpha)
        p.setPen(QPen(app_clr, 2.0))
        p.drawLine(QPointF(rect.left() + 8, rect.bottom() - 1),
                   QPointF(rect.right() - 8, rect.bottom() - 1))

    # ── Card notification ─────────────────────────────────────────────────────
    def _draw_card_notification(self, p: QPainter, rect: QRectF):
        pad = 12.0
        tgt = QRectF(rect.left() + pad, rect.top() + pad,
                     rect.width() - pad * 2, rect.height() - pad * 2)
        clip = QPainterPath()
        clip.addRoundedRect(tgt, 15.0, 15.0)
        p.save()
        p.setClipPath(clip)
        sc = self.card_pixmap.scaled(
            int(tgt.width() * 2), int(tgt.height() * 2),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        p.drawPixmap(tgt, sc, QRectF(sc.rect()))
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 35), 1.0))
        p.drawRoundedRect(tgt, 15.0, 15.0)


# ══════════════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    _mutex = acquire_single_instance_lock()
    if _mutex is None:
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    notch = DynamicNotchWindow()
    notch.show()
    sys.exit(app.exec())
