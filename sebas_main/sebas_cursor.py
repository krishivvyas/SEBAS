"""Sebas's glove: a pen-and-ink drawing of a white-gloved hand pointing at a spot on
the screen, in the interface's hand-drawn style (wobbly doubled ink lines that
"boil", cross-hatched shading, a sketchy gold ring, a taped paper label).

Run as its own process by custom_tools/mouse.py: ``python sebas_cursor.py X Y SECONDS
LABEL``, X and Y in physical screen pixels. The frames are drawn with Pillow and shown
in a per-pixel-alpha layered window that is click-through, never takes the focus and
stays off the taskbar. It closes itself after SECONDS, or when its parent ends it.
"""

from __future__ import annotations

import ctypes
import math
import random
import sys
import time
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFont

W, H = 340, 230      # window size in pixels
PAD = 38             # the target sits PAD px in from the top and from one side
S = 3                # supersampling for smooth ink
INK, PAPER, GOLD, TAPE = (35, 28, 23), (251, 246, 234), (181, 134, 44), (214, 196, 150)
FRAMES = 24          # one loop: a tap and a pulse
FRAME_S = 0.045


# --------------------------------------------------------------------------- drawing

def _glove_shapes(sign: int, push: float) -> dict[str, list[tuple[float, float]]]:
    """Outlines of the hand, tip at (0,0) before placing; trailing down-right (sign 1) or down-left."""
    finger = [(-5, 7), (-3, 1), (0, 0), (3, 1), (5, 7), (5, 40)]
    palm = [(5, 40), (11, 35), (18, 37), (24, 41), (28, 49), (27, 63), (20, 73), (-4, 73), (-11, 65), (-17, 53),
            (-19, 45), (-13, 42), (-6, 49), (-5, 40)]
    cuff = [(-6, 73), (22, 73), (23, 87), (-7, 87)]
    knuckles = [(5, 47), (11, 45), (18, 47), (24, 51)]
    nail = [(-2.5, 6), (0, 4), (2.5, 6)]
    shade = [(12, 52), (27, 49), (27, 63), (20, 73), (6, 73)]  # the hand's shadow side, for hatching
    shapes = {"hand": finger + palm[1:], "cuff": cuff, "knuckles": knuckles, "nail": nail, "shade": shade}
    a = math.radians(-38) * sign
    c, s = math.cos(a), math.sin(a)
    back = (7 - push) * 1.3
    tip_x = PAD if sign > 0 else W - PAD
    out = {}
    for key, pts in shapes.items():
        pts = [(x * 1.3, y * 1.3) for x, y in pts]
        pts = [(-x, y) for x, y in pts] if sign < 0 else pts
        out[key] = [(tip_x + x * c - (y + back) * s, PAD + x * s + (y + back) * c) for x, y in pts]
    return out


def _wobble(points, rng, amount=0.9, closed=True, step=4.0):
    """Resample a polyline every few pixels and jitter it smoothly: a hand-drawn line."""
    pts = list(points) + ([points[0]] if closed else [])
    out = []
    phase, freq = rng.uniform(0, 6.3), rng.uniform(0.15, 0.3)
    walked = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(seg / step))
        nx, ny = (-(y1 - y0) / seg, (x1 - x0) / seg) if seg else (0, 0)
        for i in range(n):
            t = i / n
            off = amount * math.sin(phase + (walked + seg * t) * freq) + rng.uniform(-0.25, 0.25) * amount
            out.append((x0 + (x1 - x0) * t + nx * off, y0 + (y1 - y0) * t + ny * off))
        walked += seg
    out.append(pts[-1])
    return out


def _sc(points):
    return [(x * S, y * S) for x, y in points]


def _ink_line(draw, points, rng, width=2.0, closed=True, colour=INK):
    """The contour, then a lighter searching pass a hair off it."""
    main = _wobble(points, rng, 0.7, closed)
    draw.line(_sc(main), fill=colour + (255,), width=round(width * S), joint="curve")
    dx, dy = rng.uniform(-1.1, 1.1), rng.uniform(-1.1, 1.1)
    ghost = [(x + dx, y + dy) for x, y in _wobble(points, rng, 1.0, closed)]
    draw.line(_sc(ghost), fill=colour + (80,), width=round(width * 0.5 * S), joint="curve")


def _hatch(size, polygon, rng, angle=55, spacing=3.2, alpha=170):
    """Hand hatching clipped to a polygon, on its own layer."""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).polygon(_sc(polygon), fill=255)
    d = ImageDraw.Draw(layer)
    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
    cx, cy, r = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(max(xs) - min(xs), max(ys) - min(ys))
    a = math.radians(angle)
    u, n = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))
    o = -r
    while o < r:
        px, py = cx + n[0] * o, cy + n[1] * o
        j = lambda: rng.uniform(-0.5, 0.5)
        d.line(_sc([(px - u[0] * r + j(), py - u[1] * r + j()), (px + u[0] * r + j(), py + u[1] * r + j())]),
               fill=INK + (alpha,), width=max(1, round(0.7 * S)))
        o += spacing * rng.uniform(0.85, 1.15)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    return layer


def _font(size):
    for name in ("Inkfree.ttf", "segoepr.ttf", "comic.ttf"):
        try:
            return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(sign: int, label: str, frame: int) -> Image.Image:
    """One frame of the glove, premultiplied BGRA-ready RGBA at window size."""
    rng = random.Random(1000 + (frame // 3) % 3)  # the line "boils" every three frames
    t = frame / FRAMES
    push = 5 * max(0.0, math.sin(t * 2 * math.pi))
    pulse = 0.5 + 0.5 * math.sin(t * 2 * math.pi)
    size = (W * S, H * S)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    tx = PAD if sign > 0 else W - PAD

    # the target: a sketchy gold ring drawn twice, and an ink dot
    for k, (rr, wd, al) in enumerate(((15 + 5 * pulse, 2.0, 230), (17 + 5 * pulse, 1.0, 120))):
        ring = [(tx + rr * math.cos(i / 40 * 2 * math.pi + k), PAD + rr * math.sin(i / 40 * 2 * math.pi + k)) for i in range(40)]
        d.line(_sc(_wobble(ring, rng, 0.8, True, 3)), fill=GOLD + (al,), width=round(wd * S), joint="curve")
    d.ellipse([(tx - 2.6) * S, (PAD - 2.6) * S, (tx + 2.6) * S, (PAD + 2.6) * S], fill=INK + (255,))

    g = _glove_shapes(sign, push)
    d.polygon(_sc(g["cuff"]), fill=PAPER + (255,))
    d.polygon(_sc(g["hand"]), fill=PAPER + (255,))
    img.alpha_composite(_hatch(size, g["shade"], rng, angle=60 if sign > 0 else 120))
    img.alpha_composite(_hatch(size, g["cuff"], rng, angle=-30, spacing=4.2, alpha=110))
    d = ImageDraw.Draw(img)
    _ink_line(d, g["cuff"], rng, 1.9)
    _ink_line(d, g["hand"], rng, 2.1)
    _ink_line(d, g["knuckles"], rng, 1.1, closed=False)
    _ink_line(d, g["nail"], rng, 0.9, closed=False)

    if label:
        font = _font(16 * S)
        box = d.textbbox((0, 0), label, font=font)
        tw, th = (box[2] - box[0]) / S, (box[3] - box[1]) / S
        lx = tx + 40 if sign > 0 else tx - 40 - tw - 20
        ly = PAD + 122
        card = [(lx, ly), (lx + tw + 20, ly + 1.5), (lx + tw + 19, ly + th + 16), (lx - 1, ly + th + 15)]
        d.polygon(_sc(card), fill=PAPER + (255,))
        _ink_line(d, card, rng, 1.6)
        tape = [(lx + tw / 2 - 8, ly - 6), (lx + tw / 2 + 24, ly - 8), (lx + tw / 2 + 25, ly + 4), (lx + tw / 2 - 7, ly + 6)]
        d.polygon(_sc(tape), fill=TAPE + (200,))
        d.text(((lx + 10) * S - box[0], (ly + 7) * S - box[1]), label, font=font, fill=INK + (255,))

    return img.resize((W, H), Image.LANCZOS)


# --------------------------------------------------------------------------- the layered window

class _BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _bgra_premultiplied(img: Image.Image) -> bytes:
    r, g, b, a = img.split()
    r, g, b = (ImageChops.multiply(ch, a) for ch in (r, g, b))
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


def main() -> None:
    x, y, seconds = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
    label = " ".join(sys.argv[4:])[:40]
    user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # coordinates are physical pixels
    except (AttributeError, OSError):
        pass
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.CreateWindowExW.restype = wintypes.HWND
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    user32.GetDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.HANDLE, wintypes.DWORD]
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.HDC,
                                           ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                       wintypes.HINSTANCE, ctypes.c_void_p]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    screen_w = user32.GetSystemMetrics(0)
    sign = -1 if x > screen_w - W else 1  # near the right edge the hand comes from the left
    left = x - PAD if sign > 0 else x - (W - PAD)
    top = y - PAD

    frames = [_bgra_premultiplied(render(sign, label, f)) for f in range(FRAMES)]

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]

    hinst = kernel32.GetModuleHandleW(None)
    cls = WNDCLASSW(0, proc, 0, 0, hinst, None, None, None, None, "SebasGlove")
    user32.RegisterClassW(ctypes.byref(cls))
    ex = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # layered, click-through, topmost, no taskbar, no focus
    hwnd = user32.CreateWindowExW(ex, "SebasGlove", "Sebas glove", 0x80000000, left, top, W, H, None, None, hinst, None)

    screen_dc = user32.GetDC(None)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    info = _BMIH(ctypes.sizeof(_BMIH), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    bitmap = gdi32.CreateDIBSection(mem_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    gdi32.SelectObject(mem_dc, bitmap)
    blend = _BLEND(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel alpha
    dst, size, src = wintypes.POINT(left, top), wintypes.SIZE(W, H), wintypes.POINT(0, 0)
    user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE

    msg = wintypes.MSG()
    started = time.monotonic()
    n = 0
    while time.monotonic() - started < seconds:
        ctypes.memmove(bits, frames[n % FRAMES], W * H * 4)
        user32.UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(dst), ctypes.byref(size), mem_dc,
                                   ctypes.byref(src), 0, ctypes.byref(blend), 2)
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        n += 1
        time.sleep(FRAME_S)
    user32.DestroyWindow(hwnd)


if __name__ == "__main__":
    main()
