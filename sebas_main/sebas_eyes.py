"""Sebas's eyes: the webcam, glanced at every few seconds.

- Presence: he knows your face (taught once, "Sebas, learn my face"). When you walk
  away he mutes the microphone and holds his announcements; when you come back he
  unmutes, greets you and tells you what waited.
- Show him things: "Sebas, what's this?" with something held up to the camera.
- The sentinel: an unknown face at the laptop, or the keyboard and mouse in use while
  your face has not been seen, starts an incident. A webcam photo goes to the private
  #sentinel channel on Discord and the incident is logged; until you are back he
  posts, live, every program and window they switch to, the files opened, changed or
  deleted in your folders, a screenshot every minute and a webcam photo every few
  minutes. Pictures are sent from memory and never written to the laptop.

The camera is opened for about a second per glance (its light blinks rather than
staying on), never while another program is using it, never during a call. Frames are
read on the laptop (OpenCV's YuNet face detector and SFace recogniser, ~40 MB, fetched
on first use); only "what's this?" sends a picture to Gemini, and only the sentinel's
pictures go to Discord. Your face is kept as 128 numbers per view (no photo), in
~/.openjarvis/sebas/face.npz; "Sebas, forget my face" deletes it.
"""

from __future__ import annotations

import io
import json
import logging
import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

logger = logging.getLogger("sebas.eyes")

EYES: "Eyes | None" = None  # the running eyes, once started

_MODEL_DIR = Path(os.environ.get("SEBAS_FACE_DIR") or Path.home() / ".cache" / "sebas" / "faces")
_MODEL_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/"
_DETECTOR = ("face_detection_yunet/face_detection_yunet_2023mar.onnx", 200_000)
_RECOGNISER = ("face_recognition_sface/face_recognition_sface_2021dec.onnx", 30_000_000)

# Cosine similarity to your stored views. Measured: your clear, front-on face scores 0.68–0.81.
# A relative can score well above SFace's own 0.363, so a clear face must reach ME_CLEAR.
ME_CLEAR = 0.55  # a clear face (front-on, close, sharp): yours at or above this, someone else's below
ME = 0.45        # a poor face (small, turned, blurred): yours at or above this...
STRANGER = 0.30  # ...someone else's below this; in between he cannot tell and does nothing
_CLEAR_FACE = 100  # pixels, and a detector confidence of at least 0.9
UNKNOWN = "Unknown person"  # how people logged without a name are called

_ME_WORDS = {"me", "its me", "it is me", "thats me", "that is me", "that was me", "it was me", "myself", "mine", "i am"}
_NO_WORDS = {"no", "nope", "dont know", "do not know", "i dont know", "idk", "unknown", "no idea", "not sure",
             "stranger", "nah", "no thanks", "dont", "do not"}
_YES_WORDS = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "log", "log them", "log it", "please",
              "yes please", "do it", "save", "save them"}
_STOP_WORDS = {"stop", "end", "enough", "stop it", "end it", "stop the feed", "stop watching"}


def _plain_reply(text: str) -> str:
    import re

    return re.sub(r"[^a-z ]", "", (text or "").lower().replace("'", "")).strip()
_DARK = 28       # mean brightness under which a frame says nothing about who is (not) there
_MIN_FACE = 60   # pixels: smaller faces are too far away to judge


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").split("#")[0].strip() or default)
    except ValueError:
        return default


def _env_on(name: str, default: bool = True) -> bool:
    value = os.environ.get(name, "").split("#")[0].strip().lower()
    return default if not value else value not in ("0", "off", "false", "no")


def glance_seconds() -> float:
    return max(2.0, _env_float("SEBAS_EYES_SECONDS", 5))


def away_seconds() -> float:
    return max(15.0, _env_float("SEBAS_AWAY_SECONDS", 60))


def _template_path() -> Path:
    from openjarvis.core.paths import get_data_dir

    return get_data_dir() / "sebas" / "face.npz"


def _log_path() -> Path:
    from openjarvis.core.paths import get_data_dir

    return get_data_dir() / "sebas" / "sentinel.log"


# --------------------------------------------------------------------------- the camera

def camera_busy() -> bool:
    """True while another program has the webcam open (Windows records this per app)."""
    import winreg

    root = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
    # Sebas's own use is recorded under the real interpreter, not the venv's launcher
    ours = {os.path.normcase(os.path.abspath(p)).replace("\\", "#")
            for p in (sys.executable, getattr(sys, "_base_executable", sys.executable))}

    def busy_under(path: str) -> bool:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return False
        with key:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(key, index)
                except OSError:
                    return False
                index += 1
                if name == "NonPackaged" or os.path.normcase(name) in ours:
                    continue
                try:
                    with winreg.OpenKey(key, name) as app:
                        stop, _ = winreg.QueryValueEx(app, "LastUsedTimeStop")
                        start, _ = winreg.QueryValueEx(app, "LastUsedTimeStart")
                        if stop == 0 and start:
                            return True
                except OSError:
                    continue

    return busy_under(root) or busy_under(root + r"\NonPackaged")


_camera_lock = threading.Lock()


def glance(warmup: int = 6):
    """One frame from the webcam (BGR), or None if it cannot be had. ~1 s, light on."""
    import cv2

    with _camera_lock:
        index = int(_env_float("SEBAS_CAMERA", 0))
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            if not cap.isOpened():
                return None
            frame = None
            for _ in range(warmup):  # the first frames are dark while the sensor adjusts
                ok, f = cap.read()
                if ok:
                    frame = f
            return frame
        finally:
            cap.release()


def jpeg(frame, quality: int = 80, max_side: int = 1280) -> bytes:
    import cv2

    h, w = frame.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


def screenshot_jpeg(quality: int = 70, max_side: int = 1600) -> bytes:
    from PIL import ImageGrab

    image = ImageGrab.grab(all_screens=False).convert("RGB")
    image.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


# --------------------------------------------------------------------------- faces

def _ensure_models() -> tuple[Path, Path]:
    import httpx

    _MODEL_DIR.mkdir(parents=True, exist_ok=True)
    paths = []
    for rel, least in (_DETECTOR, _RECOGNISER):
        target = _MODEL_DIR / Path(rel).name
        if not (target.exists() and target.stat().st_size > least):
            logger.warning("Downloading the face model %s (first use only)...", target.name)
            partial = target.with_suffix(".part")
            with httpx.stream("GET", _MODEL_URL + rel, follow_redirects=True, timeout=120) as response:
                response.raise_for_status()
                with open(partial, "wb") as fh:
                    for chunk in response.iter_bytes(1 << 20):
                        fh.write(chunk)
            partial.replace(target)
        paths.append(target)
    return paths[0], paths[1]


class Faces:
    """Finds faces in a frame and turns each into 128 numbers to compare."""

    def __init__(self) -> None:
        import cv2

        detector, recogniser = _ensure_models()
        self._detector = cv2.FaceDetectorYN.create(str(detector), "", (320, 320), 0.85)
        self._recogniser = cv2.FaceRecognizerSF.create(str(recogniser), "")
        self._lock = threading.Lock()

    def find(self, frame) -> list[tuple[np.ndarray, np.ndarray]]:
        """[(box, feature)] for each face big enough to judge, largest first."""
        h, w = frame.shape[:2]
        with self._lock:
            self._detector.setInputSize((w, h))
            _, found = self._detector.detect(frame)
            if found is None:
                return []
            out = []
            for face in sorted(found, key=lambda f: -f[2] * f[3]):
                if min(face[2], face[3]) < _MIN_FACE:
                    continue
                feature = self._recogniser.feature(self._recogniser.alignCrop(frame, face))
                out.append((face, feature.reshape(-1).astype(np.float32)))
            return out


def similarity(feature: np.ndarray, template: np.ndarray) -> float:
    """Best cosine similarity between a face and the stored views of yours."""
    if template is None or not len(template):
        return 0.0
    f = feature / (np.linalg.norm(feature) + 1e-9)
    t = template / (np.linalg.norm(template, axis=1, keepdims=True) + 1e-9)
    return float(np.max(t @ f))


def load_template() -> np.ndarray | None:
    try:
        with np.load(_template_path()) as data:
            return data["views"]
    except (OSError, KeyError, ValueError):
        return None


def save_template(views: np.ndarray) -> None:
    path = _template_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, views=views.astype(np.float32))


def forget_template() -> bool:
    try:
        _template_path().unlink()
        return True
    except FileNotFoundError:
        return False


def _people_path() -> Path:
    from openjarvis.core.paths import get_data_dir

    return get_data_dir() / "sebas" / "people.npz"


def load_people() -> dict[str, np.ndarray]:
    """People the master has logged from #sentinel: name -> their face views (numbers, no photos)."""
    try:
        with np.load(_people_path()) as data:
            names = [str(n) for n in data["names"]]
            return {name: data[f"p{i}"] for i, name in enumerate(names)}
    except (OSError, KeyError, ValueError):
        return {}


def save_people(people: dict[str, np.ndarray]) -> None:
    path = _people_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    names = list(people)
    arrays = {f"p{i}": people[n].astype(np.float32) for i, n in enumerate(names)}
    np.savez(path, names=np.array(names), **arrays)


def pick_views(features: list[np.ndarray], keep: int = 12) -> np.ndarray:
    """A spread of views (head turned, nearer, further): greedily the most different ones."""
    if not features:
        return np.zeros((0, 128), np.float32)
    feats = np.stack([f / (np.linalg.norm(f) + 1e-9) for f in features])
    chosen = [0]
    while len(chosen) < min(keep, len(feats)):
        nearest = np.max(feats @ feats[chosen].T, axis=1)
        nearest[chosen] = 2.0
        chosen.append(int(np.argmin(nearest)))
    return feats[chosen]


# --------------------------------------------------------------------------- what a glance says

def _clear(box) -> bool:
    return min(float(box[2]), float(box[3])) >= _CLEAR_FACE and float(box[-1]) >= 0.9


def judge(faces: list[tuple[np.ndarray, np.ndarray]], template, brightness: float,
          people: dict[str, np.ndarray] | None = None) -> dict:
    """{"me", "stranger", "known", "seen", "score", "others"}. "seen" is False when the frame is
    too dark to say anything (then neither presence nor absence is concluded). "known" names a
    person the master logged; "others" are the clear features of faces that are neither (kept
    during an incident, to log the person if asked). "score" is the best match to you, for the log."""
    if brightness < _DARK:
        return {"me": False, "stranger": False, "known": None, "seen": False, "score": None, "others": []}
    me = stranger = False
    known = seen_before = None
    best = None
    others = []
    for box, feature in faces:
        s = similarity(feature, template)
        best = s if best is None else max(best, s)
        clear = _clear(box)
        if s >= (ME_CLEAR if clear else ME):
            me = True
            continue
        who, match = None, 0.0
        for name, views in (people or {}).items():
            m = similarity(feature, views)
            if m > match:
                who, match = name, m
        if who is not None and match >= (ME_CLEAR if clear else ME):
            if not who.startswith(UNKNOWN):
                known = known or who
                continue
            seen_before = seen_before or who  # logged, but you did not know them: still an alarm
        if clear or s < STRANGER:
            stranger = True
        if clear:
            others.append(feature)
    return {"me": me, "stranger": stranger and not me, "known": None if me else known, "seen": True,
            "score": best, "others": [] if me else others, "seen_before": None if me else seen_before}


class Presence:
    """The state machine, fed one glance at a time (kept apart from the camera so it can be tested).

    here --(no face and no keyboard/mouse for away_seconds)--> away --(seen)--> here
    The sentinel trips on two glances in a row with a stranger and not you, or on
    keyboard/mouse use while away with two glances in a row that saw a face that is
    not yours or no face at all, in good light.
    """

    def __init__(self, now: float) -> None:
        self.state = "here"
        self.last_seen = now
        self.left_at: float | None = None
        self.stranger_hits = 0
        self.input_hits = 0
        self.intrusion = False
        self.known: str | None = None  # the logged person now at the laptop, if any

    def feed(self, now: float, verdict: dict, idle: float, interval: float) -> list[str]:
        """Returns the events of this glance: "left", "back", "intrusion"."""
        events: list[str] = []
        if verdict["me"]:
            self.last_seen = now
            self.stranger_hits = self.input_hits = 0
            had_guest, self.known = self.known, None
            if self.state == "away" or self.intrusion or had_guest:  # your face ends any lockdown
                if self.state == "here":
                    self.left_at = now
                self.state = "here"
                events.append("back")
                self.intrusion = False
            return events
        # Gone means no face AND no keyboard or mouse for a minute: looking down at your
        # phone while typing is not leaving.
        last_active = max(self.last_seen, now - idle) if self.state == "here" else self.last_seen
        if self.state == "here" and verdict["seen"] and now - last_active >= away_seconds():
            self.state, self.left_at = "away", self.last_seen
            events.append("left")
        if not verdict["seen"]:
            return events  # too dark: no conclusions either way
        if verdict.get("known") and not verdict["stranger"]:
            # someone the master logged: no alarm, but he does not answer them either
            self.stranger_hits = self.input_hits = 0
            if self.known != verdict["known"]:
                self.known = verdict["known"]
                events.append("known")
            return events
        self.stranger_hits = self.stranger_hits + 1 if verdict["stranger"] else 0
        used = idle < interval + 1.5
        self.input_hits = self.input_hits + 1 if (self.state == "away" and used) else 0
        if not self.intrusion and (self.stranger_hits >= 2 or self.input_hits >= 2):
            self.intrusion = True
            events.append("intrusion")
        return events


# --------------------------------------------------------------------------- the sentinel's live feed

_SKIP_PARTS = {".git", "node_modules", "__pycache__", ".venv", "appdata", "$recycle.bin", ".cache"}
_SKIP_NAMES = ("~$", ".~", "desktop.ini", "thumbs.db")
_SKIP_ENDS = (".tmp", ".crdownload", ".partial", ".part", ".lnk~", ".swp")


def watched_folders() -> list[Path]:
    home = Path.home()
    names = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")
    found = [home / n for n in names] + [home / "OneDrive" / n for n in names]
    return [p for p in found if p.is_dir()]


def recent_folder() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"


def describe_file_event(kind: str, path: str, dest: str | None = None) -> str | None:
    """A line for the feed, or None for noise (temporary files, caches, Sebas's own)."""
    p = Path(path)
    name = p.name
    if p.parent == recent_folder():  # a shortcut Windows adds when a file is opened (it lives in AppData)
        if kind in ("created", "modified") and name.lower().endswith(".lnk"):
            return f"📂 Opened **{name[:-4]}**"
        return None
    low = [part.lower() for part in p.parts]
    if any(part in _SKIP_PARTS for part in low):
        return None
    if not name or name.lower().startswith(_SKIP_NAMES) or name.lower().endswith(_SKIP_ENDS):
        return None
    short = str(p).replace(str(Path.home()), "~")
    if kind == "deleted":
        return f"🗑️ Deleted `{short}`"
    if kind == "moved" and dest:
        return f"↪️ Moved `{short}` → `{str(dest).replace(str(Path.home()), '~')}`"
    if kind == "created":
        return f"✳️ Created `{short}`"
    if kind == "modified":
        return f"✏️ Changed `{short}`"
    return None


class Incident:
    """One stretch of someone else at the laptop: posts the start, then a live feed, then the end."""

    def __init__(self, post: Callable[..., bool], reason: str, frame) -> None:
        self._post = post  # post(text, files=[(name, bytes)]) -> bool
        self.reason = reason
        self.started = time.time()
        self.lines: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._observer = None
        self.counts = {"windows": 0, "files": 0, "screenshots": 0, "photos": 0}
        self.faces: list[np.ndarray] = []  # clear views of whoever it is, gathered while it lasts
        self.question = "who"  # then "log", then None: asked in #sentinel
        self.name: str | None = None  # what the master called them
        self.pending_log: str | None = None  # "log them" said before their face was seen clearly
        self.ended = False
        stamp = datetime.now().strftime("%I:%M %p")
        files = [("webcam.jpg", jpeg(frame))] if frame is not None else []
        self._post(f"🚨 **Someone is using your laptop** · {stamp}\n{reason}\n"
                   "I'll post what they do here until you are back.\n\n"
                   "**Do you know who this is?** Reply with their name (e.g. *Dad*), *no* if you don't, "
                   "or *me* if it is you (a mask or helmet, say). *stop* ends the live feed.", files)
        log_event("start", reason=reason)

    def add_faces(self, features: list[np.ndarray]) -> None:
        if features and len(self.faces) < 40:
            self.faces.extend(features[: 40 - len(self.faces)])

    # --- the feeds ---
    def start(self) -> None:
        for target in (self._windows, self._flush, self._screens, self._photos):
            threading.Thread(target=target, name=f"sentinel-{target.__name__.strip('_')}", daemon=True).start()
        self._watch_files()

    def _windows(self) -> None:
        from custom_tools.context import front_window

        last = None
        while not self._stop.wait(1.0):
            try:
                window = front_window()
            except Exception:
                continue
            key = (window or {}).get("hwnd"), (window or {}).get("title")
            if window and key != last:
                last = key
                self.counts["windows"] += 1
                self.lines.put(f"🪟 {window.get('app') or '?'}: {window.get('title', '')[:120]}")

    def _watch_files(self) -> None:
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            logger.warning("watchdog is not installed: files are not followed")
            return
        incident = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.is_directory and event.event_type != "deleted":
                    return
                line = describe_file_event(event.event_type, event.src_path, getattr(event, "dest_path", None))
                if line:
                    incident.counts["files"] += 1
                    incident.lines.put(line)

        observer = Observer()
        for folder in watched_folders():
            observer.schedule(Handler(), str(folder), recursive=True)
        if recent_folder().is_dir():
            observer.schedule(Handler(), str(recent_folder()), recursive=False)
        observer.daemon = True
        observer.start()
        self._observer = observer

    def _flush(self) -> None:
        """Window and file lines, gathered for 5 s and sent as one message (Discord's rate limits)."""
        seen: set[str] = set()
        while not self._stop.wait(5.0):
            self._drain(seen)
        self._drain(seen)

    def _drain(self, seen: set[str]) -> None:
        batch = []
        while True:
            try:
                line = self.lines.get_nowait()
            except queue.Empty:
                break
            if line in seen and not line.startswith("🪟"):
                continue  # the same file changed ten times in a row is one line
            seen.add(line)
            batch.append(line)
        if batch:
            stamp = datetime.now().strftime("%I:%M:%S %p")
            self._post(f"`{stamp}`\n" + "\n".join(batch[:25]) + (f"\n…and {len(batch) - 25} more" if len(batch) > 25 else ""), [])
            for line in batch:
                log_event("activity", line=line)

    def _screens(self) -> None:
        while not self._stop.wait(_env_float("SEBAS_SENTINEL_SCREEN_SECONDS", 60)):
            try:
                data = screenshot_jpeg()
            except Exception:
                continue
            self.counts["screenshots"] += 1
            self._post(f"🖥️ Screen · {datetime.now().strftime('%I:%M %p')}", [("screen.jpg", data)])

    def _photos(self) -> None:
        while not self._stop.wait(_env_float("SEBAS_SENTINEL_PHOTO_SECONDS", 210)):
            frame = glance()
            if frame is None:
                continue
            self.counts["photos"] += 1
            self._post(f"📷 Webcam · {datetime.now().strftime('%I:%M %p')}", [("webcam.jpg", jpeg(frame))])

    def finish(self, why: str) -> str:
        if self.ended:
            return ""
        self.ended = True
        self._stop.set()
        if self._observer is not None:
            try:
                self._observer.stop()
            except Exception:
                pass
        minutes = max(1, round((time.time() - self.started) / 60))
        c = self.counts
        summary = (f"{minutes} minute{'s' if minutes != 1 else ''}: {c['windows']} window switches, "
                   f"{c['files']} file events, {c['screenshots']} screenshots, {c['photos']} photos")
        self._post(f"✅ **Incident over** · {why}\n{summary}.", [])
        log_event("end", why=why, summary=summary)
        return summary


def log_event(kind: str, **data: Any) -> None:
    """The sentinel's log: text only, one JSON line per event (no pictures)."""
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "event": kind, **data}) + "\n")
    except OSError:
        logger.exception("Could not write the sentinel log")


# --------------------------------------------------------------------------- the eyes

class Eyes:
    """Glances, keeps Presence, and carries out what each event means."""

    def __init__(self, say: Callable[[str], None], set_muted: Callable[[bool], None] | None = None,
                 is_muted: Callable[[], bool] | None = None, on_lock: Callable[[bool], None] | None = None) -> None:
        self._say = say
        self._on_lock = on_lock  # True: hide the window and stop speaking; False: the master is back
        self._set_muted, self._is_muted = set_muted, is_muted
        self._faces: Faces | None = None
        self.template = load_template()
        self.people = load_people()
        self.presence = Presence(time.monotonic())
        self.incident: Incident | None = None
        self.last_incident: Incident | None = None  # its questions can still be answered after it ends
        self._guest: str | None = None  # a logged person who used the laptop while you were away
        self._seen_before: str | None = None  # an "Unknown person" you logged, recognised again
        self._held: list[str] = []
        self._held_lock = threading.Lock()
        self._we_muted = False
        self._paused_until = 0.0
        self._stop = threading.Event()
        self.camera_ok = True
        self.stranger_seen = False  # a face that is not yours, since you were last seen
        self.last_glance: tuple[float, str] | None = None  # (monotonic, what it showed), for "status"
        self._skip_reason: str | None = None

    # --- for the rest of Sebas ---
    @property
    def state(self) -> str:
        """For the interface: LEARN (no face taught), HERE, AWAY, GUARD, PAUSED."""
        if self.incident is not None:
            return "GUARD"
        if self.template is None:
            return "LEARN"
        if time.monotonic() < self._paused_until:
            return "PAUSED"
        return "AWAY" if self.presence.state == "away" else "ON"

    def away(self) -> bool:
        return self.template is not None and self.presence.state == "away"

    @property
    def locked(self) -> bool:
        """You are away, or someone else is at the laptop: no answers, no speech, mic off."""
        return self.away() or self.stranger_seen or self.incident is not None

    def hold(self, text: str) -> bool:
        """Keep an announcement for your return; False if you are here (say it now)."""
        if not self.locked:
            return False
        with self._held_lock:
            if text not in self._held:
                self._held.append(text)
        return True

    def pause(self, minutes: float) -> None:
        self._paused_until = time.monotonic() + minutes * 60

    def resume(self) -> None:
        self._paused_until = 0.0

    def faces(self) -> Faces:
        if self._faces is None:
            self._faces = Faces()
        return self._faces

    # --- the loop ---
    def start(self) -> None:
        global EYES
        EYES = self
        threading.Thread(target=self._run, name="sebas-eyes", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _skip(self) -> bool:
        reason = self._why_skip()
        if reason != self._skip_reason:  # logged when it changes, not every glance
            self._skip_reason = reason
            logger.info("Eyes: %s", f"not glancing ({reason})" if reason else f"watching, a glance every {glance_seconds():.0f} s")
        return bool(reason)

    def _why_skip(self) -> str:
        import sebas_calls

        if self.template is None:
            return "no face learnt yet"
        if time.monotonic() < self._paused_until:
            return "paused"
        try:
            if sebas_calls.DESK.active():
                return "on a call"
        except Exception:
            pass
        try:
            if camera_busy():
                return "another program is using the webcam"
        except Exception:
            pass
        return ""

    def _run(self) -> None:
        from sebas_scheduler import idle_seconds

        if self.template is None:
            logger.info("Eyes: no face taught yet (\"Sebas, learn my face\"); presence and sentinel are off")
        failures = 0
        while not self._stop.wait(glance_seconds()):
            if self._skip():
                continue
            try:
                frame = glance()
            except Exception:
                logger.exception("Glance failed")
                frame = None
            if frame is None:
                failures += 1
                if failures == 3:
                    logger.warning("The webcam gave no picture three times in a row; still trying quietly")
                self.camera_ok = failures < 3
                continue
            failures, self.camera_ok = 0, True
            try:
                verdict = judge(self.faces().find(frame), self.template, float(frame.mean()), self.people)
                if verdict.get("seen_before"):
                    self._seen_before = verdict["seen_before"]
                if self.incident is not None:
                    self.incident.add_faces(verdict["others"])
                    self._log_when_seen()
            except Exception:
                logger.exception("Reading the frame failed")
                continue
            shown = "you" if verdict["me"] else "a stranger" if verdict["stranger"] else \
                "too dark to tell" if not verdict["seen"] else "nobody I could be sure of"
            score = f" (best match {verdict['score']:.2f})" if verdict.get("score") is not None else ""
            if not self.last_glance or self.last_glance[1] != shown:
                logger.info("Eyes: now seeing %s%s", shown, score)
            else:
                logger.debug("Eyes: %s%s", shown, score)
            self.last_glance = (time.monotonic(), shown)
            for event in self.presence.feed(time.monotonic(), verdict, idle_seconds(), glance_seconds()):
                logger.info("Eyes: %s", {"left": "the master has left", "back": "the master is back",
                                         "intrusion": "intrusion"}.get(event, event))
                try:
                    self._on(event, frame)
                except Exception:
                    logger.exception("Eyes: handling %s failed", event)

    def _lock(self) -> None:
        """Mic off, window down, silence: on leaving, and when someone else appears."""
        if self._set_muted and self._is_muted and not self._is_muted():
            self._set_muted(True)
            self._we_muted = True
        if self._on_lock:
            try:
                self._on_lock(True)
            except Exception:
                logger.exception("Locking the window failed")

    def _on(self, event: str, frame) -> None:
        from sebas_events import emit

        if event == "left":
            emit("notice", text="You stepped away, sir. Microphone muted; announcements will wait for you.")
            self._lock()
        elif event == "back":
            away_for = time.monotonic() - (self.presence.left_at or time.monotonic())
            self.stranger_seen = False
            if self._we_muted and self._set_muted:
                self._set_muted(False)
            self._we_muted = False
            if self._on_lock:
                try:
                    self._on_lock(False)
                except Exception:
                    logger.exception("Unlocking failed")
            summary = self.end_incident("you are back at the laptop")
            with self._held_lock:
                held, self._held = self._held, []
            parts = ["Welcome back, sir."]
            if away_for >= 600 and not held and not summary:
                parts.append(f"You were away {round(away_for / 60)} minutes; nothing needed you.")
            if summary:
                parts.append(f"While you were away someone used the laptop ({summary}); it is all in the sentinel channel.")
            elif self._guest:
                parts.append(f"{self._guest} used the laptop while you were away.")
            self._guest = self._seen_before = None
            if held:
                parts.append("While you were away: " + " ".join(held))
            if parts:
                self._say(" ".join(parts))
        elif event == "known":
            name = self.presence.known
            self._guest = name
            self._lock()  # no alarm for someone you logged, but no answers for them either
            post_to_sentinel(f"🙂 **{name}** is at the laptop · {datetime.now().strftime('%I:%M %p')}. "
                             "I won't answer them, and I'll tell you if anyone I don't know sits down.")
            log_event("known", name=name)
        elif event == "intrusion":
            stranger = self.presence.stranger_hits >= 2
            if stranger:
                self.stranger_seen = True
            self._lock()  # he does not answer to anyone else, sentinel or not
            if _env_on("SEBAS_SENTINEL"):
                before = self._seen_before
                reason = ("A face I do not know is at the laptop." if stranger
                          else "The keyboard or mouse is in use and I cannot see you.")
                if before:
                    reason += f" I have seen this person before: **{before}**."
                self.begin_incident(reason, frame)
        emit("eyes", state=self.state)

    # --- the sentinel ---
    def begin_incident(self, reason: str, frame) -> None:
        from sebas_events import emit

        if self.incident is not None:
            return
        logger.warning("Sentinel: %s", reason)
        self.incident = Incident(post_to_sentinel, reason, frame)
        self.last_incident = self.incident
        self.incident.start()
        emit("eyes", state=self.state)

    def end_incident(self, why: str) -> str:
        from sebas_events import emit

        incident, self.incident = self.incident, None
        self.presence.intrusion = False
        if incident is None:
            return ""
        summary = incident.finish(why)
        emit("eyes", state=self.state)
        return summary

    def its_me(self) -> str:
        """The master says the incident is him: end it, and count him as here."""
        self.presence.state, self.presence.last_seen = "here", time.monotonic()
        self.presence.stranger_hits = self.presence.input_hits = 0
        self.stranger_seen = False
        summary = self.end_incident("the master says it was him")
        return summary

    # --- learning the face ---
    def learn(self, seconds: float = 15.0, on_progress: Callable[[str], None] | None = None) -> int:
        """Watch continuously for ``seconds`` and keep a spread of views of the one face in
        front of the camera. Returns how many views were kept (0: no face seen)."""
        import cv2

        features: list[np.ndarray] = []
        with _camera_lock:
            cap = cv2.VideoCapture(int(_env_float("SEBAS_CAMERA", 0)), cv2.CAP_DSHOW)
            try:
                if not cap.isOpened():
                    raise RuntimeError("The webcam could not be opened (is another program using it?).")
                end = time.monotonic() + seconds
                frames = 0
                while time.monotonic() < end:
                    ok, frame = cap.read()
                    frames += 1
                    if not ok or frames < 6 or frames % 3:
                        continue
                    found = self.faces().find(frame)
                    if len(found) == 1 and float(frame.mean()) >= _DARK:
                        features.append(found[0][1])
            finally:
                cap.release()
        if len(features) < 5:
            return 0
        # added to what he knew (another light, glasses on or off), not instead of it
        known = list(self.template) if self.template is not None else []
        views = pick_views(features + known, keep=24)
        save_template(views)
        self.template = views
        self.presence = Presence(time.monotonic())
        from sebas_events import emit

        emit("eyes", state=self.state)
        return len(views)

    # --- the master's answers in #sentinel ---
    def answer(self, text: str) -> str:
        """A reply in #sentinel: who it is, whether to log them, or stop."""
        inc = self.incident or self.last_incident
        said = _plain_reply(text)
        if inc is None:
            return "Nothing has happened at the laptop, sir."
        if said in _STOP_WORDS:
            if self.incident is not None:
                return f"Stopped, sir ({self.end_incident('stopped by the master from Discord')})."
            return "It has already ended, sir."
        if inc.question == "who":
            if said in _ME_WORDS:
                inc.question = None
                learnt = self.add_my_views(inc.faces)
                if self.incident is inc:
                    self.its_me()
                return ("Understood, sir: it was you. " + (
                    "I've added those views of your face, so I'll know you like that next time." if learnt else
                    "I did not see your face clearly, so I could not learn this look; say \"learn my face\" while wearing it."))
            inc.name = f"{UNKNOWN} ({datetime.now():%d %b %H:%M})" if said in _NO_WORDS else text.strip()[:40]
            inc.question = "log"
            who = "this person" if said in _NO_WORDS else f"**{inc.name}**"
            return f"**Shall I log {who}, so I know them next time?** (*yes* / *no*)"
        if inc.question == "log":
            if said in _YES_WORDS:
                inc.question = None
                return self._log_person(inc, inc.name or UNKNOWN)
            if said in _NO_WORDS:
                inc.question = None
                return "Very well, sir: not logged."
            return "A *yes* or a *no*, sir: shall I log them?"
        return "Noted, sir. (*stop* ends the live feed.)"

    def _log_person(self, inc: "Incident", name: str) -> str:
        if len(inc.faces) < 3:
            inc.pending_log = name
            return (f"I have not seen their face clearly yet, sir; I'll log them as **{name}** as soon as I do.")
        known = list(self.people.get(name, []))
        self.people[name] = pick_views(inc.faces + known, keep=12)
        save_people(self.people)
        log_event("logged", name=name, views=len(self.people[name]))
        if name.startswith(UNKNOWN):
            return (f"Logged as **{name}**. If they come back I'll raise the alarm and tell you I've seen them before.")
        return (f"Logged **{name}**. Next time I'll simply tell you they're at the laptop, without an alarm "
                "(I still won't answer anyone but you). *stop* ends this live feed.")

    def _log_when_seen(self) -> None:
        inc = self.incident
        if inc is not None and inc.pending_log and len(inc.faces) >= 3:
            name, inc.pending_log = inc.pending_log, None
            post_to_sentinel("✅ " + self._log_person(inc, name))

    def add_my_views(self, features: list[np.ndarray]) -> bool:
        """Views the master confirmed are him (a mask, a helmet): added to his face."""
        if not features:
            return False
        known = list(self.template) if self.template is not None else []
        self.template = pick_views(list(features) + known, keep=24)
        save_template(self.template)
        log_event("master_views_added", views=len(features))
        return True

    def forget_person(self, name: str) -> bool:
        match = next((n for n in self.people if n.lower() == name.strip().lower()), None)
        if match is None:
            return False
        del self.people[match]
        save_people(self.people)
        return True

    def forget(self) -> bool:
        self.template = None
        return forget_template()

    def look(self) -> bytes | None:
        """A photo for "what's this?" (PNG bytes), or None."""
        import cv2

        frame = glance()
        if frame is None:
            return None
        ok, buf = cv2.imencode(".png", frame)
        return buf.tobytes() if ok else None


def post_to_sentinel(text: str, files: list[tuple[str, bytes]] | None = None) -> bool:
    """To #sentinel on Discord, from memory (nothing is written to disk). False if Discord is not there."""
    import sebas_discord

    bridge = sebas_discord.ACTIVE
    if bridge is None:
        return False
    try:
        return bridge.send_files("sentinel", text, files or [])
    except Exception:
        logger.exception("Posting to #sentinel failed")
        return False


def answer_sentinel(text: str) -> str:
    """The master wrote in #sentinel (sebas_discord.py)."""
    if EYES is None:
        return "My eyes are not running, sir."
    try:
        return EYES.answer(text)
    except Exception:
        logger.exception("Answering in #sentinel failed")
        return "I could not act on that, sir; the details are in the log."


def away() -> bool:
    return EYES is not None and EYES.away()


def enabled() -> bool:
    return _env_on("SEBAS_EYES")
