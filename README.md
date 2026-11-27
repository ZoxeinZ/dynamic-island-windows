<img width="483" height="156" alt="Screenshot 2026-11-27 140717" src="https://github.com/user-attachments/assets/081b4b1c-9767-4bf1-894a-ae85fe02bf9f" />
<div align="center">
<img width="414" height="127" alt="Screenshot 2026-11-27 140755" src="https://github.com/user-attachments/assets/4158806d-0389-4266-a67c-b2f1ed8cdc4d" />
<div align="center">
<img width="372" height="96" alt="Screenshot 2026-11-27 140743" src="https://github.com/user-attachments/assets/965375b7-8c5d-4059-a079-237189b1d701" />
<div align="center">
<img width="510" height="207" alt="Screenshot 2026-11-27 140729" src="https://github.com/user-attachments/assets/19a42a71-75c8-4ce4-9d71-81fbeba83135" />
<div align="center">

# Dynamic Island Windows (`DynamicNotch`)

**A smooth 60 FPS, spring-animated Dynamic Island / Notch overlay for Windows.**

[![Download Release](https://img.shields.io/github/v/release/ZoxeinZ/dynamic-island-windows?label=Download%20.exe&style=for-the-badge&color=10B981&labelColor=0D1117)](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows_10%2F11-0A84FF?style=for-the-badge&logo=windows&labelColor=0D1117)](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest)
[![Python](https://img.shields.io/badge/Python-PySide6_%2B_WinRT-8B5CF6?style=for-the-badge&logo=python&logoColor=white&labelColor=0D1117)](#run-from-source)

</div>

---

## Features

- **60 FPS Spring Physics** — Sub-stepped spring animations for fluid resizing, rounding, and glow transitions.
- **Two Island Styles** — Switch anytime between **Top Notch** (macOS-style flush top notch with curved ears) and **Floating Capsule** (floating rounded pill).
- **Live Media Controls & Visualizer**
  - Integrates with Windows Media Controls (`WinRT`) plus desktop players (`MusicBee`, `VLC`, `PotPlayer`, `foobar2000`, `MPC-HC`, `MPC-BE`, `KMPlayer`, `AIMP`).
  - Compact pill with album art + animated 5-bar visualizer; hover to expand with blurred art backdrop, progress bar, and **Previous / Play-Pause / Next** controls.
- **Dual Notification Capture (with RTL Support)**
  - Monitors Windows Toast notifications (`wpndatabase.db`) with automatic RTL alignment for Persian/Arabic text.
  - Captures live floating toast cards from desktop apps (`Telegram` / `AyuGram` / `Kotatogram` / `64Gram` / `Unigram`, `Discord` / `Vesktop`, `Steam`, `WhatsApp`, `Viber`, `Bale`, `Eitaa`, `Rubika`), with an optional **Hide Original Popup** mode.
- **System HUD & Fullscreen Awareness**
  - Shows **Charging / On Battery** HUD alerts with battery percentage when plugging/unplugging power.
  - Hover over the idle pill to peek at the current time.
  - Automatically hides while fullscreen apps or games are active.
- **Lightweight & Configurable**
  - Single-instance lock, optional **Run at Windows Startup**, toggleable ambient **Glow Effect**, and persistent settings stored in `%APPDATA%\DynamicNotch\config.json`.

---

## Quick Download (Windows `.exe`)

1. Go to the [**Latest Release**](https://github.com/ZoxeinZ/dynamic-island-windows/releases/latest) page.
2. Download **`DynamicNotch.exe`**.
3. Run it — right-click the notch/pill at the top center of your screen to switch styles, enable startup, toggle **Hide Original Popup** / **Glow Effect**, or trigger built-in test notifications/media/HUD.

> **Note:** `DynamicNotch.exe` is currently unsigned, so Windows SmartScreen may prompt **"More info → Run anyway"** on first launch. You can verify the file's SHA-256 checksum listed in each release or build from source below.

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

**Dynamic Island Windows** یک ناچ / کپسول پویا و ۶۰ فریم‌برثانیه برای ویندوز است که در بالای صفحه قرار می‌گیرد:

- **دو حالت ظاهری:** ناچ چسبیده به لبه بالای صفحه (`Top Notch`) یا کپسول شناور (`Floating Capsule`)
- **کنترل موزیک و مدیا:** نمایش کاور آلبوم، اکولایزر زنده و دکمه‌های کنترل با هاور روی ناچ
- **نمایش نوتیفیکیشن‌ها (با پشتیبانی کامل از فارسی/راست‌چین):** دریافت اعلان‌های ویندوز و پاپ‌آپ برنامه‌هایی مثل تلگرام، دیسکورد، استیم، واتساپ (با امکان مخفی کردن پاپ‌آپ اصلی)
- **هوشمند و سبک:** مخفی‌شدن خودکار در حالت تمام‌صفحه (بازی/ویدئو)، نمایش وضعیت شارژ باتری و ساعت، و امکان اجرای خودکار هنگام روشن شدن ویندوز از منوی کلیک راست

</div>
