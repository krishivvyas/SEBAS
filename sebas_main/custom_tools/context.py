"""What "this" means: the program in front, its window, and the text selected in it.

"Explain this", "fix this error", "summarise this", "translate that": the user
is pointing at what is in front of them. whats_in_front answers with

- the program and window title in front (Sebas's own window is skipped),
- the text selected there, read through Windows UI Automation (nothing is
  typed into the program and the clipboard is left alone),
- and, when nothing is selected, Gemini's reading of a screenshot of that one
  window, with the user's question.

Every request is also stamped with the program in front (sebas_brain), so the
model knows when to call this.
"""

from __future__ import annotations

import ctypes
import io
import logging
import threading

from openjarvis.core.registry import ToolRegistry

from custom_tools import desk
from custom_tools._base import SebasTool, ToolError

logger = logging.getLogger("sebas.tools")

_MAX_SELECTION = 6000
_TEXT_PATTERN, _VALUE_PATTERN = 10014, 10002
_uia_lock = threading.Lock()


def front_window() -> dict | None:
    """The top window that is not Sebas's own."""
    for window in desk.list_windows():
        if not desk._own(window["hwnd"]):
            return window
    return None


def _uia():
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation

    return comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)


def _selection_of(element) -> str:
    from comtypes.gen.UIAutomationClient import IUIAutomationTextPattern

    try:
        pattern = element.GetCurrentPattern(_TEXT_PATTERN)
        if not pattern:
            return ""
        ranges = pattern.QueryInterface(IUIAutomationTextPattern).GetSelection()
        parts = [ranges.GetElement(i).GetText(_MAX_SELECTION) for i in range(ranges.Length)]
        return "\n".join(p for p in parts if p and p.strip()).strip()
    except Exception:
        return ""


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("hwndActive", ctypes.c_void_p),
                ("hwndFocus", ctypes.c_void_p), ("hwndCapture", ctypes.c_void_p), ("hwndMenuOwner", ctypes.c_void_p),
                ("hwndMoveSize", ctypes.c_void_p), ("hwndCaret", ctypes.c_void_p),
                ("rcCaret", ctypes.c_long * 4)]


def _edit_selection(hwnd: int) -> str:
    """Classic edit boxes (Win32 Edit / RichEdit: old Notepad, dialogs, WinForms): read-only
    messages for the selection range and the text. Nothing is typed into the program."""
    user32 = ctypes.windll.user32
    user32.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p,
                                           ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    thread = user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), None)
    info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if not user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.hwndFocus:
        return ""
    focus = info.hwndFocus
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(ctypes.c_void_p(focus), name, 128)
    if "edit" not in name.value.lower():
        return ""
    result = ctypes.c_size_t()

    def send(msg, wparam=0, lparam=None) -> int:
        ok = user32.SendMessageTimeoutW(ctypes.c_void_p(focus), msg, wparam, lparam, 0x2, 500, ctypes.byref(result))
        return result.value if ok else 0

    start, end = ctypes.c_uint32(), ctypes.c_uint32()
    send(0x00B0, ctypes.addressof(start), ctypes.addressof(end))  # EM_GETSEL
    if end.value <= start.value:
        return ""
    length = send(0x000E)  # WM_GETTEXTLENGTH
    if not length or length > 2_000_000:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    send(0x000D, length + 1, ctypes.addressof(buffer))  # WM_GETTEXT
    text = buffer.value.replace("\r\n", "\r")  # RichEdit counts a line break as one character
    return text[start.value:end.value].replace("\r", "\n").strip()


def selected_text(window: dict) -> str:
    """The text selected in ``window``, or "" (also when the program does not expose it)."""
    with _uia_lock:
        try:
            uia = _uia()
            focused = uia.GetFocusedElement()
            if focused is not None and focused.CurrentProcessId == window.get("pid", desk._pid(window["hwnd"])):
                text = _selection_of(focused)
                if text:
                    return text[:_MAX_SELECTION]
            # Focus is elsewhere (Sebas's own window, after typing to him): look inside the window
            root = uia.ElementFromHandle(window["hwnd"])
            condition = uia.CreatePropertyCondition(30040, True)  # IsTextPatternAvailable
            found = root.FindAll(4, condition)  # TreeScope_Descendants
            for i in range(min(found.Length, 25)):
                text = _selection_of(found.GetElement(i))
                if text:
                    return text[:_MAX_SELECTION]
        except Exception:
            logger.debug("No selection could be read through UI Automation", exc_info=True)
    try:
        return _edit_selection(window["hwnd"])[:_MAX_SELECTION]
    except Exception:
        logger.debug("No selection could be read from an edit box", exc_info=True)
    return ""


def window_png(hwnd: int, max_side: int = 1600) -> bytes:
    """A screenshot of one window (physical pixels), for Gemini."""
    from PIL import ImageGrab

    from custom_tools import mouse

    left, top, right, bottom = mouse.window_rect(hwnd)
    if right - left < 40 or bottom - top < 40:
        raise ToolError("That window is too small to read.")
    image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def read_window(png: bytes, question: str, app: str, title: str) -> str:
    from custom_tools.assist import gemini_vision

    prompt = (f"This is the window of {app or 'a program'} titled '{title}' on the user's laptop. "
              f"The user is looking at it and asks: \"{question or 'what is this?'}\" "
              "Answer that directly and briefly from what is visible, as notes for a butler who will "
              "speak the answer: if it is an error, say what it means and the likely fix; if it is code, "
              "explain or fix the part in view; if it is a document or page, summarise the part in view. "
              "Quote short exact text where it matters.")
    return gemini_vision(png, prompt)


@ToolRegistry.register("whats_in_front")
class WhatsInFrontTool(SebasTool):
    name = "whats_in_front"
    acts_on_laptop = True
    timeout_seconds = 90.0
    description = (
        "What the user means by 'this' or 'that': the program and window in front, the text selected in "
        "it, and (if nothing is selected) a reading of that window. Use it first for 'explain this', 'fix "
        "this error', 'summarise this', 'translate that', 'what does this mean', 'reply to this' and the "
        "like, when the user has not said what 'this' is. Pass the user's question."
    )
    parameters = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "What the user asked about it, in their words."},
            "look": {"type": "boolean",
                     "description": "Read the window even if text is selected (for something visual). Default false."},
        },
        "required": ["question"],
    }

    def run(self, question: str, look: bool = False) -> str:
        window = front_window()
        if window is None:
            raise ToolError("No program is open in front of you.")
        app, title = window.get("app") or "", (window.get("title") or "")[:120]
        header = f"In front: {app or 'a program'}, window '{title}'."
        selection = "" if look else selected_text(window)
        if selection:
            more = " (cut short)" if len(selection) >= _MAX_SELECTION else ""
            return f"{header}\nSelected text{more}:\n{selection}"
        reading = read_window(window_png(window["hwnd"]), question, app, title)
        return f"{header} Nothing is selected, so I read the window:\n{reading}"
