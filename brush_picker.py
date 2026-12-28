# SPDX-License-Identifier: CC0-1.0
# Brush Picker for SculptForge is dedicated to the public domain under CC0 1.0 Universal.
# See brush_picker_LICENSE.txt or https://creativecommons.org/publicdomain/zero/1.0/
"""Brush Picker for SculptForge (Windows).

A pie-style brush picker with as many slots as you like (rings of brushes around the cursor),
for when the 8-slot radial menus are not enough. Each slot shows the brush's thumbnail with its name below.

  * Adds the action "Brush Picker" (id brushpicker.open). Give it a key in Edit > Preferences > Hotkeys,
    or put it in a radial menu slot (Edit > Preferences > Input > Radial Menus).
  * Hold the key: the picker opens around the cursor; point at a brush and let go of the key to use it (let go over
    nothing to just close). Or tap the key without moving and click a brush; pressing the key again then works as
    holding it does. Esc, a right click, the centre button or a click outside closes it. "hold_to_pick": false in brush_picker.json turns holding off (tap and click only).
  * Core brushes (Standard, Clay, Move...) have no script command, so the picker selects them by pressing their key
    in Preferences > Hotkeys for you (your own binding, or else the Blender key style's default). A core brush with
    no key shows dimmed until you give it one. Keys are pressed into SculptForge's window, so a text field there
    that has the keyboard (the console's input line) would get them instead.
  * Settings and the brush list are in brush_picker.json next to this script (created on first run):
      brushes      brush names in order: library brushes (your own and the built-in pack) and core brushes
      item_size    thumbnail diameter in pixels at 100% Windows scaling
      single_ring  true: every brush on one ring
      opacity      10-100 (percent)
      thumbnails   false: plain circles with the name inside, no thumbnails
    The picker reads the file each time it opens.
  * Thumbnails are rendered by SculptForge's own headless renderer (sculptforge-cli) in the background,
    a sphere with one stroke of the brush, and kept in brush_picker_thumbs/. A brush without one yet shows its
    initials until it's ready. "Rebuild thumbnails" in File > Script > Brush Picker renders them again
    (after you change a brush's recipe).

Uses only the Python standard library (ctypes + Win32/GDI+), so nothing has to be installed.
"""
import base64
import ctypes
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import sculptforge as sf

PICKER_ID = "brushpicker"
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else sf.scripts_folder()
CONFIG = os.path.join(HERE, "brush_picker.json")
THUMBS = os.path.join(HERE, "brush_picker_thumbs")

DEFAULT_CONFIG = {
    "_help": "brushes: library brush names in order, inner ring first. item_size: thumbnail diameter in pixels at "
             "100% scaling. single_ring: true puts every brush on one ring (it grows to fit). opacity: 10-100 "
             "(percent). thumbnails: false shows plain circles. Changes apply the next time the picker opens.",
    "item_size": 25,
    "single_ring": True,
    "opacity": 75,
    "thumbnails": True,
    "hold_to_pick": True,
    "brushes": [],
}
HOLD_TAP_SECONDS = 0.25   # a key let go sooner than this, the pointer still, was a tap: the picker stays open for a click
HOLD_MOVE_PIXELS = 8      # (at 100% scaling) the pointer moved further than this: a quick flick to a brush, not a tap

# Your default list: used when brush_picker.json is missing or unreadable, and by "Reset to default list".
DEFAULT_BRUSHES = [
    "Standard", "Clay", "Clay Block", "Move", "Smooth", "Inflate", "Pinch", "Flatten", "Crease",
    "Broad Relax", "Soft Pinch",
]

if sys.platform != "win32":
    raise RuntimeError("Brush Picker uses the Win32 API and runs on Windows only.")

# --------------------------------------------------------------------------- Win32 declarations
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdiplus = ctypes.WinDLL("gdiplus")
shlwapi = ctypes.WinDLL("shlwapi")

LRESULT = ctypes.c_ssize_t
HCURSOR = HICON = HBRUSH = wintypes.HANDLE
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", HICON), ("hCursor", HCURSOR), ("hbrBackground", HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", HICON)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wintypes.BOOL), ("SuppressExternalCodecs", wintypes.BOOL)]


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, list(args)
    return fn


_sig(user32.DefWindowProcW, LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.RegisterClassExW, wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
_sig(user32.UnregisterClassW, wintypes.BOOL, wintypes.LPCWSTR, wintypes.HINSTANCE)
_sig(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
     wintypes.LPVOID)
_sig(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_sig(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.SetFocus, wintypes.HWND, wintypes.HWND)
_sig(user32.SetLayeredWindowAttributes, wintypes.BOOL, wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD)
_sig(user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
     wintypes.UINT)
_sig(user32.TranslateMessage, wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wintypes.MSG))
_sig(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
_sig(user32.MonitorFromPoint, wintypes.HANDLE, wintypes.POINT, wintypes.DWORD)
_sig(user32.GetMonitorInfoW, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(MONITORINFO))
_sig(user32.BeginPaint, wintypes.HDC, wintypes.HWND, ctypes.POINTER(PAINTSTRUCT))
_sig(user32.EndPaint, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(PAINTSTRUCT))
_sig(user32.InvalidateRect, wintypes.BOOL, wintypes.HWND, wintypes.LPVOID, wintypes.BOOL)
_sig(user32.LoadCursorW, HCURSOR, wintypes.HINSTANCE, wintypes.LPVOID)
_sig(user32.IsWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.DrawTextW, ctypes.c_int, wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT),
     wintypes.UINT)
_sig(user32.FillRect, ctypes.c_int, wintypes.HDC, ctypes.POINTER(wintypes.RECT), HBRUSH)
_sig(user32.GetForegroundWindow, wintypes.HWND)
_sig(user32.SetActiveWindow, wintypes.HWND, wintypes.HWND)
_sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
_sig(user32.ScreenToClient, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.POINT))
_sig(user32.keybd_event, None, wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
_sig(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
_sig(kernel32.GetModuleFileNameW, wintypes.DWORD, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
_sig(gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
_sig(gdi32.CreateCompatibleBitmap, wintypes.HBITMAP, wintypes.HDC, ctypes.c_int, ctypes.c_int)
_sig(gdi32.SelectObject, wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
_sig(gdi32.DeleteObject, wintypes.BOOL, wintypes.HGDIOBJ)
_sig(gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)
_sig(gdi32.BitBlt, wintypes.BOOL, wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
     ctypes.c_int, ctypes.c_int, wintypes.DWORD)
_sig(gdi32.CreateSolidBrush, HBRUSH, wintypes.COLORREF)
_sig(gdi32.CreatePen, wintypes.HPEN, ctypes.c_int, ctypes.c_int, wintypes.COLORREF)
_sig(gdi32.Ellipse, wintypes.BOOL, wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
_sig(gdi32.SetBkMode, ctypes.c_int, wintypes.HDC, ctypes.c_int)
_sig(gdi32.SetTextColor, wintypes.COLORREF, wintypes.HDC, wintypes.COLORREF)
_sig(gdi32.CreateFontW, wintypes.HFONT, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
     wintypes.DWORD, wintypes.LPCWSTR)
try:
    _sig(user32.GetDpiForWindow, wintypes.UINT, wintypes.HWND)
except AttributeError:  # Windows 8.1 and older
    user32.GetDpiForWindow = None

VP = ctypes.c_void_p
_sig(gdiplus.GdiplusStartup, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(GdiplusStartupInput), VP)
_sig(gdiplus.GdipCreateBitmapFromStream, ctypes.c_int, VP, ctypes.POINTER(VP))
_sig(gdiplus.GdipDisposeImage, ctypes.c_int, VP)
_sig(gdiplus.GdipGetImageWidth, ctypes.c_int, VP, ctypes.POINTER(ctypes.c_uint))
_sig(gdiplus.GdipGetImageHeight, ctypes.c_int, VP, ctypes.POINTER(ctypes.c_uint))
_sig(gdiplus.GdipCreateFromHDC, ctypes.c_int, wintypes.HDC, ctypes.POINTER(VP))
_sig(gdiplus.GdipDeleteGraphics, ctypes.c_int, VP)
_sig(gdiplus.GdipSetSmoothingMode, ctypes.c_int, VP, ctypes.c_int)
_sig(gdiplus.GdipSetInterpolationMode, ctypes.c_int, VP, ctypes.c_int)
_sig(gdiplus.GdipSetPixelOffsetMode, ctypes.c_int, VP, ctypes.c_int)
_sig(gdiplus.GdipCreatePath, ctypes.c_int, ctypes.c_int, ctypes.POINTER(VP))
_sig(gdiplus.GdipDeletePath, ctypes.c_int, VP)
_sig(gdiplus.GdipAddPathEllipse, ctypes.c_int, VP, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
_sig(gdiplus.GdipSetClipPath, ctypes.c_int, VP, VP, ctypes.c_int)
_sig(gdiplus.GdipResetClip, ctypes.c_int, VP)
_sig(gdiplus.GdipDrawImageRectRect, ctypes.c_int, VP, VP, ctypes.c_float, ctypes.c_float, ctypes.c_float,
     ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_int, VP, VP, VP)
_sig(gdiplus.GdipCreateSolidFill, ctypes.c_int, ctypes.c_uint32, ctypes.POINTER(VP))
_sig(gdiplus.GdipFillEllipse, ctypes.c_int, VP, VP, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
_sig(gdiplus.GdipDeleteBrush, ctypes.c_int, VP)
_sig(gdiplus.GdipCreatePen1, ctypes.c_int, ctypes.c_uint32, ctypes.c_float, ctypes.c_int, ctypes.POINTER(VP))
_sig(gdiplus.GdipDrawEllipse, ctypes.c_int, VP, VP, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
_sig(gdiplus.GdipDeletePen, ctypes.c_int, VP)
_sig(shlwapi.SHCreateMemStream, VP, ctypes.c_char_p, ctypes.c_uint)

WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED = 0x8, 0x80, 0x80000
LWA_COLORKEY, LWA_ALPHA = 0x1, 0x2
SW_SHOW = 5
PM_REMOVE = 1
SRCCOPY = 0x00CC0020
WM_DESTROY, WM_PAINT, WM_ACTIVATE, WM_KEYDOWN, WM_MOUSEMOVE = 0x2, 0xF, 0x6, 0x100, 0x200
WM_LBUTTONUP, WM_RBUTTONUP, WM_ERASEBKGND, WM_CLOSE = 0x202, 0x205, 0x14, 0x10
VK_ESCAPE = 0x1B
IDC_ARROW = 32512
DT_CENTER, DT_WORDBREAK, DT_CALCRECT, DT_NOPREFIX, DT_VCENTER, DT_SINGLELINE = 0x1, 0x10, 0x400, 0x800, 0x4, 0x20
DT_END_ELLIPSIS = 0x8000
MONITOR_DEFAULTTONEAREST = 2
CREATE_NO_WINDOW = 0x08000000


def rgb(r, g, b):
    return r | (g << 8) | (b << 16)


def argb(colorref, a=255):
    r, g, b = colorref & 0xFF, (colorref >> 8) & 0xFF, (colorref >> 16) & 0xFF
    return (a << 24) | (r << 16) | (g << 8) | b


KEY = rgb(255, 0, 255)            # transparent colour key
C_DISC = rgb(32, 34, 44)          # backdrop
C_ITEM = rgb(52, 56, 72)
C_ITEM_HOT = rgb(240, 136, 46)    # SculptForge accent
C_ITEM_ACTIVE = rgb(110, 140, 210)
C_EDGE = rgb(90, 96, 118)
C_TEXT = rgb(225, 225, 230)
C_TEXT_HOT = rgb(20, 20, 24)
C_DIM = rgb(150, 152, 165)

# Keep Win32 callbacks and GDI+ alive across script reloads.
_keep = getattr(sf, "_brush_picker_keep", [])
sf._brush_picker_keep = _keep
CLASS_NAME = "SculptForgeBrushPicker"

if not getattr(sf, "_brush_picker_gdiplus", None):
    _tok = ctypes.c_size_t()
    _si = GdiplusStartupInput(1, None, False, False)
    if gdiplus.GdiplusStartup(ctypes.byref(_tok), ctypes.byref(_si), None) == 0:
        sf._brush_picker_gdiplus = _tok.value


# --------------------------------------------------------------------------- configuration
def load_config():
    if not os.path.exists(CONFIG):
        cfg = dict(DEFAULT_CONFIG)
        cfg["brushes"] = list(DEFAULT_BRUSHES)
        with open(CONFIG, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
        return cfg
    try:
        with open(CONFIG, encoding="utf-8") as fh:
            cfg = json.load(fh)
        if not isinstance(cfg, dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError) as e:   # a typo in the file: fall back to the default list, leave the file alone
        print(f"Brush Picker: brush_picker.json can't be read ({e}); using the default list until it's fixed.")
        cfg = dict(DEFAULT_CONFIG)
        cfg["brushes"] = list(DEFAULT_BRUSHES)
        return cfg
    for k in ("item_size", "single_ring", "opacity", "thumbnails", "hold_to_pick"):
        cfg.setdefault(k, DEFAULT_CONFIG[k])
    cfg.setdefault("brushes", [])
    return cfg


def library_brushes():
    """[(name, source)] from brush_library, e.g. ('Broad Relax', 'user')."""
    out = []
    try:
        text = sf.run("brush_library")
    except Exception:
        return out
    for line in str(text).splitlines():
        line = line.strip()
        if ":" not in line or "[" not in line or not line.split(":", 1)[0].isdigit():
            continue
        rest = line.split(":", 1)[1].strip()
        name, _, src = rest.rpartition("[")
        out.append((name.strip(), src.rstrip("]").strip()))
    return out


def default_brushes():
    lib = library_brushes()
    mine = [n for n, s in lib if s != "built-in"]
    builtin = [n for n, s in lib if s == "built-in"]
    return (mine + [n for n in builtin if n not in mine])[:24]


# --------------------------------------------------------------------------- core brushes (key bridge)
# SculptForge's core tools have no script command, only an action with a key. The picker selects one by pressing
# that key for you: your own binding from Preferences > Hotkeys (read from ui.json), or else the Blender key style's
# default. name -> (action id, default key in the Blender key style or None)
CORE_BRUSHES = {
    "Standard": ("brush.standard", "V"),
    "Clay": ("brush.clay", None),
    "Clay Block": ("brush.clayblock", "C"),
    "Move": ("brush.move", "G"),
    "Smooth": ("brush.smooth", "S"),
    "Inflate": ("brush.inflate", "I"),
    "Pinch": ("brush.pinch", "P"),
    "Flatten": ("brush.flatten", "Shift+T"),
    "Crease": ("brush.crease", "Shift+C"),
    "Sharp Crease": ("brush.sharpcrease", None),
    "Trim": ("brush.trim", None),
    "Tendril": ("brush.tendril", "K"),
    "Elastic Tendril": ("brush.kelvinsnake", None),
    "Layer": ("brush.layer", None),
    "Nudge": ("brush.nudge", None),
    "Cloth": ("brush.cloth", None),
    "KelvinGrab": ("brush.kelvingrab", None),
    "KelvinScale": ("brush.kelvinscale", None),
    "KelvinTwist": ("brush.kelvintwist", None),
    "Morph": ("brush.morph", None),
}
TEXTURE_FIRST = {"Smooth", "Flatten", "Trim"}   # show nothing on a clean sphere


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


_CORE_BY_NORM = {_norm(k): k for k in CORE_BRUSHES}


def core_name(name):
    """The core brush's canonical name, or None for anything else."""
    return _CORE_BY_NORM.get(_norm(name))


UI_JSON = os.path.join(os.environ.get("APPDATA", ""), "SculptForge", "SculptForge", "ui.json")
_ui_cache = {"mtime": None, "shortcuts": {}, "style": ""}


def _ui_settings():
    try:
        mtime = os.path.getmtime(UI_JSON)
        if mtime != _ui_cache["mtime"]:
            with open(UI_JSON, encoding="utf-8") as fh:
                d = json.load(fh)
            _ui_cache.update(mtime=mtime, shortcuts=d.get("shortcuts", {}) or {},
                             style=(d.get("prefs", {}) or {}).get("inputStyle", ""))
    except Exception:
        pass
    return _ui_cache


def core_key(name):
    """The key that selects this core brush, as SculptForge writes it ("F13", "Shift+T"), or None."""
    cn = core_name(name)
    if not cn:
        return None
    action, blender_default = CORE_BRUSHES[cn]
    ui = _ui_settings()
    if action in ui["shortcuts"]:
        return ui["shortcuts"][action] or None      # your binding ("" = you removed it)
    return blender_default if ui["style"] == "blender" else None


_VK_NAMED = {"SPACE": 0x20, "TAB": 0x09, "HOME": 0x24, "END": 0x23, "INSERT": 0x2D, "DELETE": 0x2E, "PAGE UP": 0x21,
             "PAGEUP": 0x21, "PAGE DOWN": 0x22, "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
             "DOWN": 0x28, "NUMPAD PLUS": 0x6B, "NUMPAD MINUS": 0x6D, "NUMPAD MULTIPLY": 0x6A, "NUMPAD *": 0x6A,
             "NUMPAD DIVIDE": 0x6F, "NUMPAD /": 0x6F, "NUMPAD .": 0x6E, "NUMPAD DECIMAL": 0x6E, ";": 0xBA, "=": 0xBB,
             ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE}
_VK_MODS = {"SHIFT": 0x10, "CTRL": 0x11, "CONTROL": 0x11, "ALT": 0x12}


def parse_key(spec):
    """'Shift+F13' -> ([0x10], 0x7C); None when the key isn't understood."""
    parts = [p.strip() for p in spec.split("+")]
    if spec.endswith("++"):          # "Ctrl++"
        parts = parts[:-2] + ["+"]
    mods, key = [], parts[-1].upper()
    for m in parts[:-1]:
        if m.upper() not in _VK_MODS:
            return None
        mods.append(_VK_MODS[m.upper()])
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        vk = ord(key)
    elif re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", key):
        vk = 0x70 + int(key[1:]) - 1
    elif re.fullmatch(r"NUMPAD [0-9]", key):
        vk = 0x60 + int(key[-1])
    elif key in _VK_NAMED:
        vk = _VK_NAMED[key]
    else:
        return None
    return mods, vk


def press_key(spec):
    parsed = parse_key(spec)
    if not parsed:
        return False
    mods, vk = parsed
    for m in mods:
        user32.keybd_event(m, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)
    for m in reversed(mods):
        user32.keybd_event(m, 0, 2, 0)
    return True


# --------------------------------------------------------------------------- thumbnails
def thumb_path(name):
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "_", name).strip() or "brush"
    return os.path.join(THUMBS, safe + ".png")


def cli_path():
    buf = ctypes.create_unicode_buffer(1024)
    kernel32.GetModuleFileNameW(None, buf, 1024)
    for d in (os.path.dirname(buf.value), r"C:\Program Files\SculptForge\bin"):
        p = os.path.join(d, "sculptforge-cli.exe")
        if os.path.exists(p):
            return p
    return None


S_CURVE = "-0.6,0.25,2 -0.25,0.45,2 0.1,0.05,2 0.35,-0.35,2 0.65,-0.15,2"


class ThumbMaker:
    """Renders missing thumbnails with sculptforge-cli --mcp on a background thread.
    The thread never touches the open scene: it only talks to its own headless SculptForge."""

    def __init__(self):
        self.thread = None
        self.queue = []
        self.failed = set()
        self.lock = threading.Lock()
        self.proc = None

    def request(self, names):
        with self.lock:
            for n in names:
                if n not in self.queue and n not in self.failed and not os.path.exists(thumb_path(n)):
                    self.queue.append(n)
            if self.queue and not (self.thread and self.thread.is_alive()):
                self.thread = threading.Thread(target=self._run, name="BrushPickerThumbs", daemon=True)
                self.thread.start()

    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def _run(self):
        cli = cli_path()
        if not cli:
            print("Brush Picker: sculptforge-cli.exe not found; thumbnails are off.")
            return
        os.makedirs(THUMBS, exist_ok=True)
        try:
            self.proc = subprocess.Popen([cli, "--mcp", "--no-ai"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
                                         creationflags=CREATE_NO_WINDOW)
            self._id = 0
            self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "brush-picker", "version": "1"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            while True:
                with self.lock:
                    if not self.queue:
                        break
                    name = self.queue.pop(0)
                try:
                    self._render(name)
                except Exception as e:
                    self.failed.add(name)
                    print(f"Brush Picker: no thumbnail for '{name}': {e}")
        except Exception as e:
            print("Brush Picker: thumbnail renderer stopped:", e)
        finally:
            if self.proc:
                try:
                    self.proc.stdin.close()
                    self.proc.wait(timeout=10)
                except Exception:
                    self.proc.kill()
            self.proc = None

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def _rpc(self, method, params):
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("renderer closed")
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("id") == self._id:
                if "error" in r:
                    raise RuntimeError(r["error"].get("message", "error"))
                return r.get("result", {})

    def _tool(self, _command, **args):
        res = self._rpc("tools/call", {"name": _command, "arguments": args})
        if res.get("isError"):
            raise RuntimeError(" ".join(c.get("text", "") for c in res.get("content", [])))
        return res.get("content", [])

    def _needs_texture(self, name):
        """Smoothing and levelling brushes show nothing on a clean sphere: rough it up first."""
        try:
            code = "".join(c.get("text", "") for c in self._tool("brush_code", name=name)).strip()
            data = code.split("sfbrush1:", 1)[1]
            recipe = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
        except Exception:
            return False
        flat = recipe.get("plane") in ("flatten", "scrape", "fill") and recipe.get("planeAmount", 0) >= 0.4
        return (recipe.get("smooth", 0) >= 0.5 or flat) and abs(recipe.get("depth", 0)) <= 0.2

    def _render(self, name):
        self._tool("new_sphere", subdivisions=7)
        cn = core_name(name)
        if cn:   # core tools: the stroke command takes them by name
            if cn in TEXTURE_FIRST:
                self._tool("noise_apply", scale=40, strength=0.6)
            self._tool("stroke", brush=cn, points=S_CURVE, radius=0.22, strength=0.9)
        else:
            self._tool("brush_use", name=name)
            if self._needs_texture(name):
                self._tool("noise_apply", scale=40, strength=0.6)
            self._tool("stroke", points=S_CURVE, radius=0.22, strength=0.9)
        for c in self._tool("viewport_image", preset="front", size=192, zoom=1.8):
            if c.get("type") == "image":
                tmp = thumb_path(name) + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(base64.b64decode(c["data"]))
                os.replace(tmp, thumb_path(name))
                return
        raise RuntimeError("no picture came back")


def load_image(path):
    """A GDI+ bitmap from a PNG, read into memory so the file stays free to be replaced."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    buf = ctypes.create_string_buffer(data, len(data))
    stream = shlwapi.SHCreateMemStream(buf, len(data))
    if not stream:
        return None
    img = VP()
    if gdiplus.GdipCreateBitmapFromStream(stream, ctypes.byref(img)) != 0:
        return None
    _keep.append(stream)  # GDI+ reads from the stream for as long as the image lives
    return img


# --------------------------------------------------------------------------- layout
def layout(n, cell, single_ring=False, centre_r=None):
    """Cell centres (relative to the middle) for n cells about `cell` wide: rings fill inner first,
    or with single_ring every cell on one ring, as wide as it needs to be."""
    gap = cell * 0.10
    centre_r = cell * 0.45 if centre_r is None else centre_r
    pts, ring_r = [], centre_r + gap + cell * 0.55
    if single_ring and n:
        ring_r = max(ring_r, n * (cell + gap) / (2 * math.pi))
        step = 2 * math.pi / n
        for i in range(n):
            a = -math.pi / 2 + i * step
            pts.append((ring_r * math.cos(a), ring_r * math.sin(a)))
        return pts, ring_r + cell * 0.5
    left = n
    while left > 0:
        cap = max(4, int(2 * math.pi * ring_r // (cell + gap)))
        k = min(cap, left)
        step = 2 * math.pi / k
        for i in range(k):
            a = -math.pi / 2 + i * step   # first cell at the top, clockwise
            pts.append((ring_r * math.cos(a), ring_r * math.sin(a)))
        left -= k
        ring_r += cell + gap
    outer = (ring_r - gap - cell * 0.5) if n else centre_r
    return pts, outer


# --------------------------------------------------------------------------- the popup
class Picker:
    def __init__(self):
        self.hwnd = None
        self.timer = None
        self.items, self.pts = [], []
        self.hot = -1
        self.size = 84
        self.alpha = 255
        self.hole = 0
        self.w = self.h = 0
        self.cx = self.cy = 0
        self.close_r = 30
        self.label_h = 0
        self.label_w = 0
        self.thumbs_on = True
        self.font = None
        self.small = None
        self.initials_font = None
        self.active_name = None
        self.pending = None
        self.pending_wait = 0
        self.key_vk = None    # the picker's own key, when hold_to_pick is on
        self.hold_vk = None   # that key, while it is held
        self.pressed_again = False
        self.opened_at = 0.0
        self.opened_pos = (0, 0)
        self.move_px = HOLD_MOVE_PIXELS
        self.images = {}      # name -> (GDI+ image, mtime)
        self.selectable = []
        self.keys = []
        self.ticks = 0

    # ---- window class
    def ensure_class(self):
        hinst = kernel32.GetModuleHandleW(None)
        user32.UnregisterClassW(CLASS_NAME, hinst)  # a reloaded script brings a new window procedure
        proc = WNDPROC(self.wndproc)
        _keep.append(proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.lpszClassName = CLASS_NAME
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())
        return hinst

    # ---- thumbnails
    def image_for(self, name):
        p = thumb_path(name)
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            return None
        have = self.images.get(name)
        if have and have[1] == mtime:
            return have[0]
        img = load_image(p)
        if have and have[0]:
            gdiplus.GdipDisposeImage(have[0])
        self.images[name] = (img, mtime)
        return img

    def drop_images(self):
        for img, _ in self.images.values():
            if img:
                gdiplus.GdipDisposeImage(img)
        self.images.clear()

    # ---- open / close
    def open(self):
        if self.hwnd and user32.IsWindow(self.hwnd):
            if self.hold_vk and time.monotonic() - self.opened_at < 0.5:
                return   # the held key repeating before the picker took the keyboard: not a second press
            self.close()
            return
        cfg = load_config()
        # Hold to pick: when the picker's own key is what opened it (it's down right now), letting go of it picks
        # the brush under the pointer. A quick tap leaves the picker open for a click instead.
        self.key_vk = self.hold_vk = None
        self.pressed_again = False
        self.opened_at = time.monotonic()
        if cfg.get("hold_to_pick", True):
            spec = _ui_settings()["shortcuts"].get(f"script.py.{PICKER_ID}.open")
            parsed = parse_key(spec) if spec else None
            self.key_vk = parsed[1] if parsed else None
            if self.key_down():
                self.hold_vk = self.key_vk
        self.items = [b for b in cfg.get("brushes", []) if isinstance(b, str) and b.strip()]
        if not self.items:
            print("Brush Picker: brush_picker.json lists no brushes.")
            return
        # Library brushes are picked with brush_use. Core tools (Standard, Clay, Move...) have no command, so the
        # picker presses their key; one without a key, or a name that is neither, is shown dimmed.
        lib = {n.lower() for n, _ in library_brushes()}
        self.keys = [core_key(n) if (core_name(n) and n.lower() not in lib) else None for n in self.items]
        self.selectable = [bool(k) or (not lib) or n.lower() in lib for n, k in zip(self.items, self.keys)]
        self.thumbs_on = bool(cfg.get("thumbnails", True)) and bool(getattr(sf, "_brush_picker_gdiplus", None))
        if self.thumbs_on:
            thumbs.request([n for n, ok in zip(self.items, self.selectable) if ok or core_name(n)])

        owner = sf.ui.main_window_handle() or None
        dpi = user32.GetDpiForWindow(owner) if (user32.GetDpiForWindow and owner) else 96
        scale = (dpi or 96) / 96.0
        self.move_px = HOLD_MOVE_PIXELS * scale
        self.size = max(24, int(cfg.get("item_size", 84) * scale))
        font_px = max(10, int(11 * scale))
        if self.thumbs_on:
            self.label_h = int(font_px * 2.5)                 # two lines below the thumbnail
            self.label_w = int(max(self.size * 1.25, 64 * scale))
            cell = max(self.label_w, self.size + self.label_h)
        else:
            self.label_h = self.label_w = 0
            cell = self.size
        self.close_r = max(14 * scale, self.size * 0.4)
        pts, outer = layout(len(self.items), cell, bool(cfg.get("single_ring", False)), self.close_r)
        try:
            opacity = float(cfg.get("opacity", 100))
        except (TypeError, ValueError):
            opacity = 100.0
        self.alpha = int(round(255 * min(100.0, max(10.0, opacity)) / 100))
        half = int(outer + 14 * scale)
        self.w = self.h = 2 * half
        self.cx = self.cy = half
        self.pts = [(self.cx + x, self.cy + y) for x, y in pts]
        # No see-through hole in the middle: a click there would land on the model (a stray stroke) and close the
        # picker. The whole disc catches clicks; Opacity still lets the model show through.
        self.hole = 0
        self.hot = -1
        self.pending = None
        self.font = gdi32.CreateFontW(-font_px, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.small = gdi32.CreateFontW(-int(18 * scale), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.initials_font = gdi32.CreateFontW(-max(10, int(self.size * 0.3)), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0,
                                               "Segoe UI")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        self.opened_pos = (pt.x, pt.y)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST), ctypes.byref(mi))
        wa = mi.rcWork
        x = min(max(pt.x - half, wa.left), wa.right - self.w)
        y = min(max(pt.y - half, wa.top), wa.bottom - self.h)

        hinst = self.ensure_class()
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED, CLASS_NAME, "Brush Picker",
                                           WS_POPUP, x, y, self.w, self.h, owner, None, hinst, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        user32.SetLayeredWindowAttributes(self.hwnd, KEY, self.alpha, LWA_COLORKEY | LWA_ALPHA)
        user32.ShowWindow(self.hwnd, SW_SHOW)
        user32.SetForegroundWindow(self.hwnd)
        user32.SetFocus(self.hwnd)
        # Always a new timer: SculptForge stops one whose callback failed, and a picker without one never sees the key let go.
        if self.timer is not None:
            sf.ui.cancel_timer(self.timer)
        self.timer = sf.ui.timer(self.pump, 15)

    def key_down(self):
        return bool(self.key_vk and user32.GetAsyncKeyState(self.key_vk) & 0x8000)

    def pointer_moved(self):
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return math.hypot(pt.x - self.opened_pos[0], pt.y - self.opened_pos[1]) > self.move_px

    def pointer_hit(self):
        """The slot under the pointer right now (works without mouse movement, and for a hovering pen)."""
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.ScreenToClient(self.hwnd, ctypes.byref(pt))
        return self.hit(pt.x, pt.y)

    def track_hold(self):
        h = self.pointer_hit()
        if h != self.hot:
            self.hot = h
            user32.InvalidateRect(self.hwnd, None, False)
        if self.key_down():
            return   # still held
        self.hold_vk = None
        if (time.monotonic() - self.opened_at < HOLD_TAP_SECONDS and not self.pressed_again
                and not self.pointer_moved()):
            return   # a tap: stay open, pick with a click (or with the key again: watch_key)
        if h >= 0 and self.selectable[h]:
            self.pending = (self.items[h], self.keys[h])
        self.close()   # let go over nothing (or a dimmed slot): just close

    def watch_key(self):
        """The picker is open with its key up (a tap, or the key was let go before a busy SculptForge could open it):
        pressing the key again holds it as usual, and letting go then always picks or closes."""
        if self.key_down() and user32.GetForegroundWindow() in (self.hwnd, sf.ui.main_window_handle()):
            self.hold_vk, self.pressed_again, self.opened_at = self.key_vk, True, time.monotonic()

    def give_focus_back(self):
        """Make SculptForge's main window the active one with the keyboard. Windows doesn't always do this by
        itself when the picker closes, and then a core brush's key would go nowhere."""
        main = sf.ui.main_window_handle()
        if not main:
            return True   # no window handle to give the keyboard to (headless): nothing to wait for
        if user32.GetForegroundWindow() != main:
            user32.SetForegroundWindow(main)
        user32.SetActiveWindow(main)
        user32.SetFocus(main)
        return user32.GetForegroundWindow() == main

    def close(self, give_back=True):
        hwnd, self.hwnd = self.hwnd, None
        if hwnd and user32.IsWindow(hwnd):
            if give_back and user32.GetForegroundWindow() == hwnd:
                self.give_focus_back()   # before the popup goes, so the activation passes straight to SculptForge
            user32.DestroyWindow(hwnd)
        for f in (self.font, self.small, self.initials_font):
            if f:
                gdi32.DeleteObject(f)
        self.font = self.small = self.initials_font = None

    # ---- message pump, run by SculptForge between frames on its main thread
    def pump(self):
        try:
            self.step()
        except Exception as e:   # (an error that got out would stop the timer, and the picker would hang open)
            print("Brush Picker:", e)

    def step(self):
        msg = wintypes.MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self.hwnd and not self.hold_vk:
            self.watch_key()
        if self.hwnd and self.hold_vk:
            self.track_hold()   # may pick: before the pending pick below is handled
        if self.pending is not None:
            name, key = self.pending
            if key and not self.give_focus_back():
                # a core brush's key needs SculptForge to have the keyboard: wait a few frames for it
                self.pending_wait += 1
                if self.pending_wait < 40:
                    return
                print(f"Brush Picker: SculptForge didn't get the keyboard back, so {name}'s key ({key}) wasn't "
                      "pressed. Click the canvas once and try again.")
                self.pending, self.pending_wait = None, 0
                return
            self.pending, self.pending_wait = None, 0
            self.use(name, key)
        self.ticks += 1
        if self.hwnd and self.thumbs_on and self.ticks % 20 == 0 and thumbs.busy():
            user32.InvalidateRect(self.hwnd, None, False)   # show thumbnails as they finish
        if not self.hwnd and self.timer is not None:
            sf.ui.cancel_timer(self.timer)
            self.timer = None

    def use(self, name, key=None):
        if key:   # a core brush: press its key in SculptForge's window
            main = sf.ui.main_window_handle()
            if main and user32.GetForegroundWindow() != main:
                user32.SetForegroundWindow(main)
            if press_key(key):
                self.active_name = name
            else:
                print(f"Brush Picker: can't press '{key}' for {name}. Give it a plain key or an F-key in "
                      "Preferences > Hotkeys.")
            return
        try:
            sf.run("brush_use", name=name)
            self.active_name = name
        except Exception as e:  # a brush that was renamed or deleted
            print(f"Brush Picker: couldn't use '{name}': {e}")

    # ---- geometry of one cell
    def thumb_centre(self, i):
        px, py = self.pts[i]
        return px, py - self.label_h / 2

    def label_rect(self, i):
        tx, ty = self.thumb_centre(i)
        top = ty + self.size / 2 + 2
        return (tx - self.label_w / 2, top, tx + self.label_w / 2, top + self.label_h)

    # ---- hit test
    def hit(self, x, y):
        r = self.size / 2
        for i in range(len(self.pts)):
            tx, ty = self.thumb_centre(i)
            if (x - tx) ** 2 + (y - ty) ** 2 <= r * r:
                return i
            if self.label_h:
                l, t, rr, b = self.label_rect(i)
                if l <= x <= rr and t <= y <= b:
                    return i
        if (x - self.cx) ** 2 + (y - self.cy) ** 2 <= self.close_r ** 2:
            return -2  # close button
        return -1

    # ---- window procedure
    def wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_PAINT:
                self.paint(hwnd)
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_MOUSEMOVE:
                x, y = ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value
                h = self.hit(x, y)
                if h != self.hot:
                    self.hot = h
                    user32.InvalidateRect(hwnd, None, False)
                return 0
            if msg == WM_LBUTTONUP:
                x, y = ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value
                h = self.hit(x, y)
                if h >= 0 and not self.selectable[h]:
                    name = self.items[h]
                    if core_name(name):
                        print(f"Brush Picker: '{name}' has no key, and the picker selects core brushes by pressing "
                              "their key. Give it one in Edit > Preferences > Hotkeys, then open the picker again.")
                    else:
                        print(f"Brush Picker: there's no brush called '{name}'. Check its spelling in "
                              "brush_picker.json (names as the Brush panel shows them).")
                    return 0
                if h >= 0:
                    self.pending = (self.items[h], self.keys[h])
                if h != -1:
                    self.close()
                return 0
            if msg == WM_RBUTTONUP or (msg == WM_KEYDOWN and wp == VK_ESCAPE):
                self.close()
                return 0
            if msg == WM_ACTIVATE and (wp & 0xFFFF) == 0:  # lost focus: a click outside
                if self.hwnd == hwnd:
                    self.close(give_back=False)
                return 0
            if msg == WM_CLOSE:
                self.close()
                return 0
        except Exception as e:
            print("Brush Picker:", e)
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # ---- drawing (double-buffered; GDI+ for smooth circles and thumbnails, GDI for text)
    def paint(self, hwnd):
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        mem = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, self.w, self.h)
        old_bmp = gdi32.SelectObject(mem, bmp)
        bg = gdi32.CreateSolidBrush(KEY)
        user32.FillRect(mem, ctypes.byref(wintypes.RECT(0, 0, self.w, self.h)), bg)
        gdi32.DeleteObject(bg)
        gdi32.SetBkMode(mem, 1)  # transparent text

        # backdrop (GDI, so its edge against the colour key stays crisp, with no pink fringe)
        self.gdi_circle(mem, self.cx, self.cy, self.w / 2 - 2, C_DISC, C_EDGE)
        if self.hole:
            self.gdi_circle(mem, self.cx, self.cy, self.hole, KEY, C_EDGE)
            self.gdi_circle(mem, self.cx, self.cy, self.close_r + 6, C_DISC, C_EDGE)

        g = VP()
        gdiplus.GdipCreateFromHDC(mem, ctypes.byref(g))
        gdiplus.GdipSetSmoothingMode(g, 4)        # anti-alias
        gdiplus.GdipSetInterpolationMode(g, 7)    # high-quality bicubic
        gdiplus.GdipSetPixelOffsetMode(g, 4)

        # centre close button
        self.fill_circle(g, self.cx, self.cy, self.close_r, C_ITEM_HOT if self.hot == -2 else C_ITEM)
        self.text(mem, "\u2715", (self.cx - self.close_r, self.cy - self.close_r, self.cx + self.close_r,
                                  self.cy + self.close_r), C_TEXT_HOT if self.hot == -2 else C_DIM, self.small,
                  single=True)

        r = self.size / 2
        for i, name in enumerate(self.items):
            tx, ty = self.thumb_centre(i)
            if not self.selectable[i]:
                self.fill_circle(g, tx, ty, r, C_DISC)
                self.ring(g, tx, ty, r, C_ITEM, 1)
                if self.thumbs_on:
                    self.text(mem, initials(name), (tx - r, ty - r, tx + r, ty + r), C_ITEM, self.initials_font,
                              single=True)
                    self.text(mem, name, self.label_rect(i), C_EDGE, self.font)
                else:
                    w = self.size * 0.86
                    self.text(mem, name, (tx - w / 2, ty - r, tx + w / 2, ty + r), C_EDGE, self.font, centred=True)
                continue
            hot, active = i == self.hot, name == self.active_name
            img = self.image_for(name) if self.thumbs_on else None
            if img:
                self.draw_thumb(g, img, tx, ty, r)
            else:
                self.fill_circle(g, tx, ty, r, C_ITEM_HOT if (hot and not self.thumbs_on) else C_ITEM)
            ring = C_ITEM_HOT if hot else (C_ITEM_ACTIVE if active else C_EDGE)
            self.ring(g, tx, ty, r, ring, 3 if (hot or active) else 1)
            if self.thumbs_on:
                if not img:
                    self.text(mem, initials(name), (tx - r, ty - r, tx + r, ty + r), C_DIM, self.initials_font,
                              single=True)
                self.text(mem, name, self.label_rect(i), C_ITEM_HOT if hot else C_TEXT, self.font)
            else:
                w = self.size * 0.86
                self.text(mem, name, (tx - w / 2, ty - r, tx + w / 2, ty + r), C_TEXT_HOT if hot else C_TEXT,
                          self.font, centred=True)

        gdiplus.GdipDeleteGraphics(g)
        gdi32.BitBlt(hdc, 0, 0, self.w, self.h, mem, 0, 0, SRCCOPY)
        gdi32.SelectObject(mem, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.EndPaint(hwnd, ctypes.byref(ps))

    @staticmethod
    def gdi_circle(dc, x, y, r, fill, edge):
        br = gdi32.CreateSolidBrush(fill)
        pen = gdi32.CreatePen(0, 1, edge)
        ob, op = gdi32.SelectObject(dc, br), gdi32.SelectObject(dc, pen)
        gdi32.Ellipse(dc, int(x - r), int(y - r), int(x + r + 1), int(y + r + 1))
        gdi32.SelectObject(dc, ob)
        gdi32.SelectObject(dc, op)
        gdi32.DeleteObject(br)
        gdi32.DeleteObject(pen)

    @staticmethod
    def fill_circle(g, x, y, r, color):
        br = VP()
        gdiplus.GdipCreateSolidFill(argb(color), ctypes.byref(br))
        gdiplus.GdipFillEllipse(g, br, x - r, y - r, 2 * r, 2 * r)
        gdiplus.GdipDeleteBrush(br)

    @staticmethod
    def ring(g, x, y, r, color, width):
        pen = VP()
        gdiplus.GdipCreatePen1(argb(color), float(width), 2, ctypes.byref(pen))
        gdiplus.GdipDrawEllipse(g, pen, x - r, y - r, 2 * r, 2 * r)
        gdiplus.GdipDeletePen(pen)

    @staticmethod
    def draw_thumb(g, img, x, y, r):
        w, h = ctypes.c_uint(), ctypes.c_uint()
        gdiplus.GdipGetImageWidth(img, ctypes.byref(w))
        gdiplus.GdipGetImageHeight(img, ctypes.byref(h))
        # the sphere fills about 94% of the rendered square: crop to it
        side = min(w.value, h.value) * 0.94
        sx, sy = (w.value - side) / 2, (h.value - side) / 2
        path = VP()
        gdiplus.GdipCreatePath(0, ctypes.byref(path))
        gdiplus.GdipAddPathEllipse(path, x - r, y - r, 2 * r, 2 * r)
        gdiplus.GdipSetClipPath(g, path, 0)
        gdiplus.GdipDrawImageRectRect(g, img, x - r, y - r, 2 * r, 2 * r, sx, sy, side, side, 2, None, None, None)
        gdiplus.GdipResetClip(g)
        gdiplus.GdipDeletePath(path)

    @staticmethod
    def text(dc, s, rect, color, font, single=False, centred=False):
        of = gdi32.SelectObject(dc, font)
        gdi32.SetTextColor(dc, color)
        l, t, r, b = (int(round(v)) for v in rect)
        if single:
            rc = wintypes.RECT(l, t, r, b)
            user32.DrawTextW(dc, s, -1, ctypes.byref(rc), DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
        else:
            calc = wintypes.RECT(0, 0, r - l, 0)
            user32.DrawTextW(dc, s, -1, ctypes.byref(calc), DT_CENTER | DT_WORDBREAK | DT_CALCRECT | DT_NOPREFIX)
            th = min(calc.bottom - calc.top, b - t)
            top = t + ((b - t) - th) // 2 if centred else t
            rc = wintypes.RECT(l, top, r, top + th)
            user32.DrawTextW(dc, s, -1, ctypes.byref(rc), DT_CENTER | DT_WORDBREAK | DT_NOPREFIX | DT_END_ELLIPSIS)
        gdi32.SelectObject(dc, of)


def initials(name):
    parts = [p for p in re.split(r"[\s_-]+", name) if p]
    return ("".join(p[0] for p in parts[:2]) or name[:2]).upper()


# --------------------------------------------------------------------------- register with SculptForge
_old = getattr(sf, "_brush_picker", None)
if _old is not None:
    try:
        _old.close()
        _old.drop_images()
        if _old.timer is not None:
            sf.ui.cancel_timer(_old.timer)
    except Exception:
        pass
# A fresh renderer each time the script runs, so a changed script's rendering code is used (an older renderer
# that is still busy finishes on its own thread).
thumbs = ThumbMaker()
sf._brush_picker_thumbs = thumbs
picker = Picker()
sf._brush_picker = picker


def _open():
    picker.open()


def _edit():
    load_config()  # make sure the file exists
    os.startfile(CONFIG)


def _reload():
    cfg = load_config()
    if cfg.get("thumbnails", True):
        thumbs.request(cfg["brushes"])
    print(f"Brush Picker: {len(cfg['brushes'])} brushes in {CONFIG}")


def _rebuild():
    picker.drop_images()
    if os.path.isdir(THUMBS):
        for f in os.listdir(THUMBS):
            if f.endswith(".png"):
                try:
                    os.remove(os.path.join(THUMBS, f))
                except OSError:
                    pass
    thumbs.failed.clear()
    cfg = load_config()
    thumbs.request(cfg["brushes"])
    print(f"Brush Picker: rendering {len(cfg['brushes'])} thumbnails in the background.")


def _save_list(cfg, brushes):
    """Replace the brush list, keeping the one before it so 'Undo last list change' can bring it back."""
    cfg["previous_brushes"] = list(cfg.get("brushes", []))
    cfg["brushes"] = list(brushes)
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)


def _add_all():
    cfg = load_config()
    have = set(cfg["brushes"])
    added = [n for n, _ in library_brushes() if n not in have]
    _save_list(cfg, cfg["brushes"] + added)
    print(f"Brush Picker: added {len(added)} brushes ({len(cfg['brushes'])} in all). "
          "'Undo last list change' takes them out again.")


def _add_core():
    cfg = load_config()
    have = {_norm(n) for n in cfg["brushes"]}
    added = [n for n in CORE_BRUSHES if _norm(n) not in have]
    _save_list(cfg, cfg["brushes"] + added)
    unbound = [n for n in added if not core_key(n)]
    print(f"Brush Picker: added {len(added)} core brushes." +
          (f" These have no key yet, so they show dimmed until you give them one in Preferences > Hotkeys: "
           f"{', '.join(unbound)}." if unbound else ""))


def _reset_default():
    cfg = load_config()
    _save_list(cfg, DEFAULT_BRUSHES)
    print(f"Brush Picker: back to the default list ({', '.join(DEFAULT_BRUSHES)}). 'Undo last list change' "
          "brings back the previous list.")


def _undo_list():
    cfg = load_config()
    prev = cfg.get("previous_brushes")
    if not prev:
        print("Brush Picker: there's no earlier list to go back to.")
        return
    _save_list(cfg, prev)  # swaps, so a second Undo redoes
    print(f"Brush Picker: back to the previous list ({len(cfg['brushes'])} brushes).")


sf.ui.action(f"{PICKER_ID}.open", "Brush Picker", _open, icon="brush",
             help="Open a pie of brushes around the cursor, with as many slots as brush_picker.json lists.")
sf.ui.action(f"{PICKER_ID}.edit", "Brush Picker: edit brush list", _edit, icon="settings",
             help="Open brush_picker.json in your text editor.")
panel = sf.ui.panel(PICKER_ID, "Brush Picker")
panel.label("A pie of brushes around the cursor. Give 'Brush Picker' a key in Preferences > Hotkeys, "
            "or put it in a radial menu slot.")
panel.button(f"{PICKER_ID}.open")
panel.button(label="Edit brush list", callback=_edit)
panel.button(label="Reload brush list", callback=_reload)
panel.button(label="Add every library brush", callback=_add_all)
panel.button(label="Add core brushes", callback=_add_core)
panel.button(label="Reset to default list", callback=_reset_default)
panel.button(label="Undo last list change", callback=_undo_list)
panel.button(label="Rebuild thumbnails", callback=_rebuild)
_cfg = load_config()
if _cfg.get("thumbnails", True):
    thumbs.request(_cfg["brushes"])   # render any missing ones in the background now
print(f"Brush Picker ready: {len(_cfg['brushes'])} brushes. Brush list: {CONFIG}")
