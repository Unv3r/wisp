"""Injects mouse and keyboard input on Windows with SendInput.

Keys arrive as browser KeyboardEvent.code values (physical key positions) and
are sent as hardware scan codes, so the remote computer's own keyboard layout
decides which character is typed. A Turkish Q keyboard on both sides just works.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MAX_TEXT = 2000  # characters per "text" event

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int


# KeyboardEvent.code -> (scan code, extended?)
_SCAN: dict[str, tuple[int, bool]] = {
    "Escape": (0x01, False), "Minus": (0x0C, False), "Equal": (0x0D, False),
    "Backspace": (0x0E, False), "Tab": (0x0F, False), "BracketLeft": (0x1A, False),
    "BracketRight": (0x1B, False), "Enter": (0x1C, False), "ControlLeft": (0x1D, False),
    "Semicolon": (0x27, False), "Quote": (0x28, False), "Backquote": (0x29, False),
    "ShiftLeft": (0x2A, False), "Backslash": (0x2B, False), "Comma": (0x33, False),
    "Period": (0x34, False), "Slash": (0x35, False), "ShiftRight": (0x36, False),
    "NumpadMultiply": (0x37, False), "AltLeft": (0x38, False), "Space": (0x39, False),
    "CapsLock": (0x3A, False), "NumLock": (0x45, False), "ScrollLock": (0x46, False),
    "Numpad7": (0x47, False), "Numpad8": (0x48, False), "Numpad9": (0x49, False),
    "NumpadSubtract": (0x4A, False), "Numpad4": (0x4B, False), "Numpad5": (0x4C, False),
    "Numpad6": (0x4D, False), "NumpadAdd": (0x4E, False), "Numpad1": (0x4F, False),
    "Numpad2": (0x50, False), "Numpad3": (0x51, False), "Numpad0": (0x52, False),
    "NumpadDecimal": (0x53, False), "IntlBackslash": (0x56, False), "F11": (0x57, False),
    "F12": (0x58, False), "IntlRo": (0x73, False), "IntlYen": (0x7D, False),
    # extended keys
    "NumpadEnter": (0x1C, True), "ControlRight": (0x1D, True), "NumpadDivide": (0x35, True),
    "PrintScreen": (0x37, True), "AltRight": (0x38, True), "Home": (0x47, True),
    "ArrowUp": (0x48, True), "PageUp": (0x49, True), "ArrowLeft": (0x4B, True),
    "ArrowRight": (0x4D, True), "End": (0x4F, True), "ArrowDown": (0x50, True),
    "PageDown": (0x51, True), "Insert": (0x52, True), "Delete": (0x53, True),
    "MetaLeft": (0x5B, True), "MetaRight": (0x5C, True), "ContextMenu": (0x5D, True),
}
for _i, _d in enumerate("1234567890"):
    _SCAN[f"Digit{_d}"] = (0x02 + _i, False)
for _row, _start in (("QWERTYUIOP", 0x10), ("ASDFGHJKL", 0x1E), ("ZXCVBNM", 0x2C)):
    for _i, _ch in enumerate(_row):
        _SCAN[f"Key{_ch}"] = (_start + _i, False)
for _i in range(10):
    _SCAN[f"F{_i + 1}"] = (0x3B + _i, False)

# browser MouseEvent.button -> (down flag, up flag, mouseData)
_BUTTONS = {
    0: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    1: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
    2: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    3: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 1),  # back
    4: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 2),  # forward
}


def _send(*inputs: INPUT) -> None:
    array = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return inp


def _key(scan: int, extended: bool, up: bool) -> INPUT:
    flags = KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(0, scan, flags, 0, 0)
    return inp


def _unicode(unit: int, up: bool) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(0, unit, flags, 0, 0)
    return inp


def type_text(text: str) -> None:
    """Types text as Unicode characters, independent of the keyboard layout.

    Used for phone keyboards, which report characters rather than physical keys.
    """
    for ch in text[:MAX_TEXT]:
        if ch == "\n":
            scan = _SCAN["Enter"]
            _send(_key(*scan, up=False), _key(*scan, up=True))
        elif ch == "\t":
            scan = _SCAN["Tab"]
            _send(_key(*scan, up=False), _key(*scan, up=True))
        elif ch == "\r":
            continue
        else:
            data = ch.encode("utf-16-le")
            units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
            _send(*[_unicode(u, up=False) for u in units], *[_unicode(u, up=True) for u in units])


class Injector:
    """Applies viewer input events to the captured monitor."""

    def __init__(self, monitor: dict) -> None:
        # monitor: {"left", "top", "width", "height"} in physical desktop pixels
        self.monitor = monitor
        self.keys: set[str] = set()
        self.buttons: set[int] = set()

    def _move(self, nx: float, ny: float) -> None:
        nx = min(max(float(nx), 0.0), 1.0)
        ny = min(max(float(ny), 0.0), 1.0)
        x = self.monitor["left"] + nx * (self.monitor["width"] - 1)
        y = self.monitor["top"] + ny * (self.monitor["height"] - 1)
        # Absolute coordinates are 0..65535 across the whole virtual desktop.
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) - 1, 1)
        vh = max(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) - 1, 1)
        ax = round((x - vx) * 65535 / vw)
        ay = round((y - vy) * 65535 / vh)
        _send(_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, ax, ay))

    def handle(self, event: dict) -> None:
        kind = event.get("t")
        if kind == "mm":
            self._move(event["x"], event["y"])
        elif kind in ("md", "mu"):
            spec = _BUTTONS.get(event.get("b"))
            if spec is None:
                return
            if kind == "md":
                if "x" in event:
                    self._move(event["x"], event["y"])
                self.buttons.add(event["b"])
                _send(_mouse(spec[0], data=spec[2]))
            elif event["b"] in self.buttons:
                self.buttons.discard(event["b"])
                _send(_mouse(spec[1], data=spec[2]))
        elif kind == "wh":
            dy = int(event.get("dy", 0))
            dx = int(event.get("dx", 0))
            # Browsers report ~100 px per wheel notch; Windows expects 120 per notch.
            if dy:
                _send(_mouse(MOUSEEVENTF_WHEEL, data=round(-dy * WHEEL_DELTA / 100)))
            if dx:
                _send(_mouse(MOUSEEVENTF_HWHEEL, data=round(dx * WHEEL_DELTA / 100)))
        elif kind == "text":
            type_text(str(event.get("s", "")))
        elif kind in ("kd", "ku"):
            code = str(event.get("c", ""))
            spec = _SCAN.get(code)
            if spec is None:
                return
            if kind == "kd":
                self.keys.add(code)
                _send(_key(*spec, up=False))
            elif code in self.keys:
                self.keys.discard(code)
                _send(_key(*spec, up=True))

    def release_all(self) -> None:
        """Lifts every key and button this viewer pressed, so nothing stays stuck."""
        for code in list(self.keys):
            self.handle({"t": "ku", "c": code})
        for button in list(self.buttons):
            self.handle({"t": "mu", "b": button})
