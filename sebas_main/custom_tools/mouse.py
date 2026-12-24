"""Hands on the mouse: point at, click on, and scroll, by description.

- point_at     finds something on the screen ("the Save button") and shows Sebas's
               glove pointing at it for a few seconds. Nothing is clicked.
- click_on     finds it, shows the glove on it, and asks; only the user's yes clicks
               (risky, through sebas_actions). The interface shows a Yes / Not now card.
- scroll_page  scrolls the window in use (or a named one) up, down, left or right.

Finding is a screenshot of the main screen read by Gemini, which returns the
element's box. Coordinates are physical pixels throughout: the screenshot is,
and the cursor is moved inside a per-monitor-DPI-aware block, so display scaling
does not shift the click. Clicks are refused on Sebas's own window.
"""

from __future__ import annotations

import contextlib
import ctypes
import io
import json
import re
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult

import sebas_actions
from custom_tools import _base, desk
from custom_tools._base import SebasTool, ToolError

_CURSOR_SCRIPT = Path(__file__).resolve().parents[1] / "sebas_cursor.py"
_POINT_SECONDS = 6
_INPUT_MOUSE = 0
_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_MOVE, _WHEEL, _HWHEEL, _NOTCH = 0x0001, 0x0800, 0x1000, 120


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("pad", ctypes.c_byte * 32)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


# --------------------------------------------------------------------------- low level (tests replace these)

@contextlib.contextmanager
def _physical():
    """Run the block per-monitor DPI aware, so cursor positions are physical pixels."""
    user32 = ctypes.windll.user32
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        old = None
    try:
        yield
    finally:
        if old:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))


def _send_mouse(events: list[tuple[int, int]]) -> None:
    """Each event is (flags, mouseData)."""
    array = (_INPUT * len(events))()
    for slot, (flags, data) in zip(array, events):
        slot.type = _INPUT_MOUSE
        slot.mi = _MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, None)
    if ctypes.windll.user32.SendInput(len(events), array, ctypes.sizeof(_INPUT)) != len(events):
        raise ToolError("Windows blocked the mouse (a window running as administrator is in front).")


def cursor_pos() -> tuple[int, int]:
    point = wintypes.POINT()
    with _physical():
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def move_to(x: int, y: int) -> None:
    with _physical():
        ctypes.windll.user32.SetCursorPos(int(x), int(y))


def window_at(x: int, y: int) -> int:
    with _physical():
        hwnd = ctypes.windll.user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    return ctypes.windll.user32.GetAncestor(hwnd, 2) if hwnd else 0  # the top-level window


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    with _physical():
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def grab_screen() -> tuple[bytes, tuple[int, int]]:
    """The main screen as PNG (at most 1600 px wide, for the model) and its full size in physical pixels."""
    from PIL import ImageGrab

    image = ImageGrab.grab(all_screens=False)
    size = image.size
    image.thumbnail((1600, 1600))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue(), size


def ask_vision(image_png: bytes, prompt: str) -> str:
    from google.genai import types

    from custom_tools.assist import gemini_once

    return gemini_once([types.Part.from_bytes(data=image_png, mime_type="image/png"), prompt],
                       need="Finding things on the screen", json_mode=True)


# --------------------------------------------------------------------------- the glove

_glove: subprocess.Popen | None = None


def show_glove(x: int, y: int, seconds: float, label: str = "") -> None:
    """Point the glove at (x, y) for a while; replaces any glove already showing."""
    global _glove
    hide_glove()
    try:
        _glove = subprocess.Popen([sys.executable, str(_CURSOR_SCRIPT), str(int(x)), str(int(y)), str(seconds), label],
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        _glove = None  # the glove is a courtesy; the action does not depend on it


def hide_glove() -> None:
    global _glove
    if _glove is not None and _glove.poll() is None:
        _glove.terminate()
    _glove = None


# --------------------------------------------------------------------------- finding

_LOCATE_PROMPT = """This is a screenshot of a Windows laptop. Find the on-screen element the user means, \
so it can be pointed at or clicked: {target}

Answer with JSON only:
{{"found": true or false,
  "box_2d": [ymin, xmin, ymax, xmax] of the element, each 0-1000 (normalised to the image),
  "label": the element's visible text, or a 2-4 word name for it,
  "app": the program it is in,
  "note": if not found, or if several things match equally well, say so in one short sentence}}
Pick the single best match: the clickable control itself, not a label next to it. If it is not \
visible on the screen, found is false."""


def locate(target: str) -> dict[str, Any]:
    """Where the described thing is: {x, y (physical pixels), label, app, where (in words)}."""
    target = (target or "").strip()
    if not target:
        raise ToolError("Say what to find, e.g. 'the Save button' or 'the search box'.")
    image, (width, height) = grab_screen()
    raw = ask_vision(image, _LOCATE_PROMPT.format(target=target))
    match = re.search(r"\{.*\}", raw or "", re.S)
    try:
        found = json.loads(match.group(0) if match else raw)
    except (json.JSONDecodeError, TypeError):
        raise ToolError("I could not make out the screen just now; do ask again.") from None
    if not found.get("found"):
        raise ToolError(f"I cannot see {target} on the screen. {found.get('note') or ''}".strip())
    box = found.get("box_2d") or []
    if len(box) != 4:
        raise ToolError("I could not pin down where it is; do describe it differently.")
    ymin, xmin, ymax, xmax = (max(0.0, min(1000.0, float(v))) for v in box)
    x, y = round((xmin + xmax) / 2000 * width), round((ymin + ymax) / 2000 * height)
    col = "left" if x < width / 3 else "right" if x > 2 * width / 3 else "middle"
    row = "top" if y < height / 3 else "bottom" if y > 2 * height / 3 else "middle"
    where = "the middle of the screen" if col == row == "middle" else f"the {row} {col} of the screen"
    return {"x": x, "y": y, "label": str(found.get("label") or target)[:60], "app": str(found.get("app") or "")[:40],
            "where": where, "note": str(found.get("note") or "")}


def _refuse_own(x: int, y: int) -> None:
    hwnd = window_at(x, y)
    if hwnd and desk._own(hwnd):
        raise ToolError("That is in my own window; I will not click on myself. Use the buttons there directly.")


# --------------------------------------------------------------------------- tools

def _emit(kind: str, **data: Any) -> None:
    try:
        from sebas_events import emit

        emit(kind, **data)
    except Exception:
        pass


@ToolRegistry.register("point_at")
class PointAtTool(SebasTool):
    name = "point_at"
    acts_on_laptop = True  # reads the screen
    timeout_seconds = 120.0
    description = (
        "Find something on the screen and point at it with Sebas's glove for a few seconds, without "
        "clicking: 'where is the save button?', 'show me the search box'."
    )
    parameters = {
        "type": "object",
        "properties": {"target": {"type": "string", "description": "What to find, as the user described it."}},
        "required": ["target"],
    }

    def run(self, target: str) -> str:
        spot = locate(target)
        show_glove(spot["x"], spot["y"], _POINT_SECONDS, spot["label"])
        app = f" in {spot['app']}" if spot["app"] else ""
        return f"Pointing at '{spot['label']}'{app}, at {spot['where']}." + (f" ({spot['note']})" if spot["note"] else "")


@ToolRegistry.register("click_on")
class ClickOnTool(SebasTool):
    name = "click_on"
    risky = True  # a click can send, buy or delete: every one needs the user's yes
    timeout_seconds = 120.0
    description = (
        "Click on something on the screen, found by description: 'click Save', 'click the blue Sign in "
        "button', 'double-click the Reports folder'. Sebas's glove points at it and the user must say yes "
        "before the click. One click per call; for typing into a box afterwards use type_text."
    )
    parameters = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "What to click, as the user described it."},
            "button": {"type": "string", "enum": ["left", "right"], "description": "Default left; right opens a context menu."},
            "double": {"type": "boolean", "description": "Double-click (opening a file or folder). Default false."},
        },
        "required": ["target"],
    }

    def execute(self, **params: Any) -> ToolResult:
        if _base.REMOTE_REQUEST:
            return ToolResult(tool_name=self.name, success=False,
                              content="Clicking needs someone at the laptop to watch the glove and say yes; not from afar.")
        params = {k: v for k, v in params.items() if not k.startswith("_")}  # only Sebas sets the spot
        try:
            spot = locate(params.get("target", ""))
            _refuse_own(spot["x"], spot["y"])
        except ToolError as exc:
            return ToolResult(tool_name=self.name, content=str(exc), success=False)
        kind = "Double-click" if params.get("double") else "Right-click" if params.get("button") == "right" else "Click"
        app = f" in {spot['app']}" if spot["app"] else ""
        summary = f"{kind} '{spot['label']}'{app} ({spot['where']}); the glove is pointing at it."
        show_glove(spot["x"], spot["y"], sebas_actions.CONFIRM_SECONDS, f"{spot['label']}?")
        _emit("hand", phase="ask", text=f"May I {kind.lower()} {spot['label']}{app}?")

        def settled(outcome: str, text: str, ok: bool) -> None:
            hide_glove()
            _emit("hand", phase="done" if outcome == "yes" else "cancel")

        parked = {**params, "_at": [spot["x"], spot["y"]], "_label": spot["label"]}
        return ToolResult(tool_name=self.name, content=sebas_actions.request(self.name, parked, summary, on_settled=settled))

    def run(self, target: str, button: str = "left", double: bool = False, _at: list | None = None, _label: str = "") -> str:
        if _at:
            x, y = int(_at[0]), int(_at[1])
        else:
            spot = locate(target)
            x, y, _label = spot["x"], spot["y"], spot["label"]
        _refuse_own(x, y)
        down, up = _FLAGS["right" if button == "right" else "left"]
        move_to(x, y)
        time.sleep(0.08)
        clicks = 2 if double else 1
        for n in range(clicks):
            _send_mouse([(down, 0), (up, 0)])
            if n + 1 < clicks:
                time.sleep(0.06)
        what = _label or target
        sebas_actions.log("click_on", f"{'double-' if double else 'right-' if button == 'right' else ''}clicked '{what}' at {x},{y}")
        return f"{'Double-clicked' if double else 'Right-clicked' if button == 'right' else 'Clicked'} '{what}'."


@ToolRegistry.register("scroll_page")
class ScrollPageTool(SebasTool):
    name = "scroll_page"
    acts_on_laptop = True
    description = (
        "Scroll the window in use (or a named program's window) up, down, left or right: 'scroll down', "
        "'scroll up a lot', 'scroll Chrome down'. The mouse returns to where it was afterwards."
    )
    parameters = {
        "type": "object",
        "properties": {
            "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
            "amount": {"type": "integer", "description": "Wheel notches, 1-30 (default 5; 'a lot' is about 15)."},
            "app": {"type": "string", "description": "A program to scroll instead of the window in use."},
        },
        "required": ["direction"],
    }

    def run(self, direction: str, amount: int = 5, app: str = "") -> str:
        if direction not in ("up", "down", "left", "right"):
            raise ToolError("Direction must be up, down, left or right.")
        if app:
            window = desk._target(app)
            hwnd = window["hwnd"]
            desk.focus(hwnd)
        else:
            hwnd = desk.foreground()
        if not hwnd:
            raise ToolError("No window is in use to scroll.")
        if desk._own(hwnd):
            raise ToolError("My own window is in front. Click into the page you want scrolled, then ask by voice.")
        notches = max(1, min(int(amount or 5), 30))
        left, top, right, bottom = window_rect(hwnd)
        home = cursor_pos()
        move_to((left + right) // 2, (top + bottom) // 2)
        _send_mouse([(_MOVE, 0)])  # a real move, so the window under the cursor knows it is there
        time.sleep(0.15)  # a wheel sent the instant the cursor lands is lost (live test, 2026-12-24)
        flag = _HWHEEL if direction in ("left", "right") else _WHEEL
        step = _NOTCH if direction in ("up", "right") else -_NOTCH
        for _ in range(notches):
            _send_mouse([(flag, step)])
            time.sleep(0.04)
        time.sleep(0.2)  # let the wheel land before the cursor goes back, or it scrolls whatever is there
        move_to(*home)
        return f"Scrolled {direction} {notches} notch{'es' if notches != 1 else ''} in '{desk._title(hwnd)[:50]}'."
