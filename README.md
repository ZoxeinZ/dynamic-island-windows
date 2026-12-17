<div align="center">

<img src="./DynamicNotch.png" width="96" height="96" alt="DynamicNotch Icon" />

# Dynamic Island Windows (`DynamicNotch`)

**A smooth 60 FPS, spring-animated MacBook Notch / Dynamic Island overlay for Windows 10 & 11.**

[![Download Release](https://img.shields.io/github/v/release/ZoxeinZ/dynamic-island-windows?label=Download%20.exe&style=for-the-badge&color=10B981&labelColor=0D1117)](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11-0A84FF?style=for-the-badge&logo=windows&labelColor=0D1117)](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest)
[![Python](https://img.shields.io/badge/Python-PySide6_%2B_WinRT-8B5CF6?style=for-the-badge&logo=python&logoColor=white&labelColor=0D1117)](#run-from-source)

</div>

---

## Screenshots

<p align="center">
  <img width="414" alt="DynamicNotch preview 1" src="https://github.com/user-attachments/assets/4158806d-0389-4266-a67c-b2f1ed8cdc4d" />
  <br />
  <img width="372" alt="DynamicNotch preview 2" src="https://github.com/user-attachments/assets/965375b7-8c5d-4059-a079-237189b1d701" />
  <br />
  <img width="510" alt="DynamicNotch preview 3" src="https://github.com/user-attachments/assets/19a42a71-75c8-4ce4-9d71-81fbeba83135" />
</p>

---

## Features

- **MacBook Notch & Floating Capsule Styles** — Switch anytime between **MacBook Notch Style** (flush with the top screen edge using smooth cubic Bézier ears) and **Floating Capsule Style** (rounded floating pill), animated with 60 FPS spring physics.
- **Live Settings & Aspect Ratio Dialog** — Fine-tune **Width** (`70%–160%`), **Height** (`75%–150%`), and **Overall Scale** (`75%–150%`) with real-time pixel/aspect-ratio readout and built-in presets (*MacBook Default*, *Wide & Slim*, *Compact*, *Large*).
- **Native HiDPI Vector Notifications (with RTL Support)**
  - Reads Windows notifications directly from the notification database (`wpndatabase.db`) with deduplication and queuing (`+N` badge).
  - Extracts crisp **128×128 HiDPI app icons** directly from Windows (`AppUserModelId` / running executables), renders circular or rounded sender avatars with macOS-style corner app badges, hero image previews, and crisp 2-line text with automatic Persian/Arabic RTL alignment.
  - Click any notification to focus its source app window, or hover and press `×` to dismiss/advance the queue.
- **Instant Windows Toast Suppression (No Focus Assist Needed)**
  - Cloaks native Windows toast banners instantly via `SetWinEventHook` + `DWMWA_CLOAK` so notifications appear exclusively inside the notch without triggering Do Not Disturb.
  - Includes a **Custom Popup Guard** for desktop apps with custom toast windows (`Telegram`, `AyuGram`, `Kotatogram`, `64Gram`, `Unigram`, `Discord`, `Vesktop`, `Steam`, `WhatsApp`, `Viber`, `Bale`, `Eitaa`, `Rubika`).
- **Live Media Controls & Equalizer**
  - Integrates with Windows Media Controls (`WinRT`) plus desktop players (`MusicBee`, `VLC`, `PotPlayer`, `foobar2000`, `MPC-HC`, `MPC-BE`, `KMPlayer`, `AIMP`).
  - Compact mode shows HiDPI album art, track title, and animated 4-bar equalizer; hover to expand with **Previous / Play-Pause / Next** vector controls.
- **System Tray, Live Clock, Battery HUD & Smart Fullscreen Auto-Hide**
  - System Tray icon with full context menu (double-click to open Settings).
  - Hover over the idle notch to view a live `HH:MM:SS` clock.
  - Battery **Charging / On Battery** HUD notifications when plugging or unplugging power.
  - Smart primary-monitor fullscreen detection hides the notch automatically during fullscreen games/videos without falsely hiding on an empty desktop.
  - Single-instance lock, **Run at Startup** (auto-updates registry path if the `.exe` is moved/renamed), and persistent settings in `%APPDATA%\DynamicNotch\config.json`.

---

## Quick Download (Windows `.exe`)

1. Open the [**Latest Release**](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest) page.
2. Download **`DynamicNotch.exe`**.
3. Run it — right-click the notch (or the System Tray icon) to open **Settings & Aspect Ratio**, switch styles, toggle **Hide Windows Notifications** or **Run at Startup**, and test notifications/HUD.

> **Tip for Telegram / Desktop Messengers:** For full sender avatars and complete message text inside the notch, enable **Use Windows notifications** in your messenger's notification settings.

> **Note:** `DynamicNotch.exe` is currently unsigned, so Windows SmartScreen may show **"More info → Run anyway"** on first launch. You can verify the SHA-256 checksum published on each release page or build from source below.

---

## Run from Source

```powershell
git clone https://github.com/ZoxeinZ/dynamic-island-windows.git
cd dynamic-island-windows
pip install -r requirements.txt
python dynamic_notch_win.py
```

### Build `.exe` with PyInstaller

```powershell
pip install pyinstaller
pyinstaller DynamicNotch.spec
```

The standalone executable will be generated at `dist\DynamicNotch.exe`.

---

<div dir="rtl" align="right">

### نسخه فارسی (خلاصه)

**Dynamic Island Windows (`DynamicNotch`)** یک ناچ / کپسول پویا و ۶۰ فریم‌برثانیه برای ویندوز ۱۰ و ۱۱ است که با انیمیشن فنری نرم در بالای صفحه قرار می‌گیرد:

- **تنظیم زنده ابعاد و نسبت تصویر:** تغییر عرض، ارتفاع و مقیاس کلی به‌صورت لحظه‌ای از پنجره **Settings & Aspect Ratio** (با ۴ پیش‌تنظیم آماده)
- **نمایش ۱۰۰٪ برداری و باکیفیت نوتیفیکیشن‌ها (با پشتیبانی کامل از فارسی/راست‌چین):** استخراج آیکون اصلی ۱۲۸×۱۲۸ برنامه‌ها، نمایش آواتار فرستنده و تصویر پیوست، صف اعلان‌ها (`+N`) و فوکوس روی پنجره برنامه با کلیک روی نوتیفیکیشن
- **مخفی‌سازی آنی بنر نوتیفیکیشن ویندوز:** مسدودکردن فوری بنر گوشه ویندوز بدون فعال کردن Do Not Disturb تا اعلان‌ها فقط داخل ناچ دیده شوند (به‌همراه مدیریت پاپ‌آپ‌های اختصاصی تلگرام، دیسکورد، استیم، واتساپ، بله، ایتا و روبیکا)
- **کنترل موزیک و مدیا:** نمایش کاور آلبوم، اکولایزر زنده و دکمه‌های کنترل با هاور روی ناچ (WinRT و پلیرهای دسکتاپ)
- **آیکون System Tray و امکانات هوشمند:** نمایش ساعت زنده روی هاور، اعلان شارژ باتری، مخفی‌شدن هوشمند در بازی‌ها و ویدئوهای تمام‌صفحه، و اجرای خودکار هنگام روشن شدن ویندوز

</div>
