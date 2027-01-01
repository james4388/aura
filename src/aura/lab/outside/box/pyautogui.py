"""The few of pyautogui's functions that OSWorld's tasks use to get a desktop ready, done with xdotool."""

import subprocess
import time

NAMES = {"enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "down": "Down", "up": "Up", "left": "Left", "right": "Right", "tab": "Tab", "space": "space", "delete": "Delete", "backspace": "BackSpace",
         "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next", "win": "super"}


def _x(*a):
    subprocess.run(["xdotool", *map(str, a)], check=True, timeout=30)


def _to(x, y):
    if x is not None and y is not None:
        _x("mousemove", int(x), int(y))


def click(x=None, y=None, clicks=1, interval=0.0, button="left", **_):
    _to(x, y)
    _x("click", "--repeat", clicks, {"left": 1, "middle": 2, "right": 3}[button])


def doubleClick(x=None, y=None, **_):
    click(x, y, 2)


def moveTo(x=None, y=None, *_, **__):
    _to(x, y)


def mouseDown(x=None, y=None, **_):
    _to(x, y)
    _x("mousedown", 1)


def mouseUp(x=None, y=None, **_):
    _to(x, y)
    _x("mouseup", 1)


def scroll(clicks, *_, **__):
    _x("click", "--repeat", abs(int(clicks)), 4 if clicks > 0 else 5)


def press(keys, presses=1, interval=0.0, **_):
    for k in ([keys] if isinstance(keys, str) else keys) * presses:
        _x("key", NAMES.get(k.lower(), k))
        time.sleep(interval)


def hotkey(*keys, **_):
    _x("key", "+".join(NAMES.get(k.lower(), k) for k in keys))


def write(text, interval=0.0, **_):
    _x("type", "--delay", max(8, int(1000 * interval)), "--", text)


typewrite = write
