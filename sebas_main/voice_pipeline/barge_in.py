"""Interrupting Sebas: "Sebas, stop" (or "Sebas, <something else>") while he talks.

While he speaks, the microphone stays open. A stretch of speech louder than
usual is transcribed by the quick Whisper model and counts only if it is

- addressed to him ("Sebas, stop", "Sebas, what about tomorrow?"), or
- a bare stop word ("stop", "wait", "enough", "ruko", "bas" ...),

and is not simply his own voice coming back from the laptop's speakers: a
transcript made mostly of words he is saying himself is taken as echo. On
headphones there is no echo at all. SEBAS_BARGE_IN=0 turns it off;
SEBAS_BARGE_IN_LEVEL (default 2.5) is how much louder than the wake threshold
speech must be while he talks.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Callable

import numpy as np

logger = logging.getLogger("sebas.voice")

_RATE = 16000
_FRAME = 1280  # 80 ms
_END_QUIET = 6  # ~0.5 s of quiet ends a burst: interruptions are short
_MAX_FRAMES = 40  # 3.2 s
_MIN_LOUD = 3
STOP_WORDS = {"stop", "wait", "enough", "quiet", "silence", "shut up", "hold on", "hang on", "thats enough",
              "stop it", "stop talking", "be quiet", "never mind", "nevermind", "cancel", "okay stop", "ok stop",
              "ruko", "ruk jao", "bas", "bas karo", "chup", "chup karo", "theek hai bas",
              "रुको", "बस", "बस करो", "चुप", "रुक जाओ", "ઊભા રહો", "બસ", "ચૂપ", "રહેવા દો"}


def enabled() -> bool:
    return os.environ.get("SEBAS_BARGE_IN", "1").split("#")[0].strip().lower() not in ("0", "off", "false", "no")


def _level() -> float:
    try:
        return max(1.0, float(os.environ.get("SEBAS_BARGE_IN_LEVEL", "2.5").split("#")[0]))
    except ValueError:
        return 2.5


def _words(text: str) -> list[str]:
    return [w for w in re.sub(r"[^\w\s']", " ", text.lower()).replace("'", "").split() if w]


def is_echo(heard: str, spoken: list[str]) -> bool:
    """True when ``heard`` is mostly words from what Sebas is saying (his own voice, picked up)."""
    words = _words(heard)
    if not words:
        return True
    his = set(_words(" ".join(spoken)))
    if not his:
        return False
    return sum(w in his for w in words) / len(words) >= 0.6


def judge(heard: str, spoken: list[str]) -> str | None:
    """What an utterance during speech means: "" to stop, a request to take up, or None to ignore."""
    from voice_pipeline.name_listener import split_address

    heard = (heard or "").strip()
    if not heard:
        return None
    rest = split_address(heard)
    if rest is not None:  # "Sebas, ..." is never his own echo: he does not say his own name
        rest = rest.strip()
        return "" if not rest or " ".join(_words(rest)) in STOP_WORDS else rest
    if " ".join(_words(heard)) in STOP_WORDS and not is_echo(heard, spoken):
        return ""
    return None


class BargeIn:
    """Listens for interruptions while Sebas talks; one watch per spoken reply."""

    def __init__(self, ears, silence_threshold: int) -> None:
        self._ears = ears  # the quick model
        self._threshold = silence_threshold

    def watch(self, spoken: list[str], heard: Callable[[str], None]) -> "_Watch | None":
        """Start listening; ``spoken`` grows as he speaks. ``heard`` gets "" or a request, once."""
        from voice_pipeline.name_listener import is_muted

        if not enabled() or is_muted():
            return None
        try:
            import sebas_calls

            if sebas_calls.DESK.active():  # on a call the microphone belongs to the call
                return None
        except Exception:
            pass
        return _Watch(self, spoken, heard)


class _Watch:
    def __init__(self, owner: BargeIn, spoken: list[str], heard: Callable[[str], None]) -> None:
        self._owner, self._spoken, self._heard = owner, spoken, heard
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="barge-in", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closed.set()
        self._thread.join(timeout=1.5)

    def _run(self) -> None:
        import sounddevice as sd

        threshold = self._owner._threshold * _level()
        try:
            with sd.InputStream(samplerate=_RATE, channels=1, dtype="int16", blocksize=_FRAME) as stream:
                frames: list[np.ndarray] = []
                loud = quiet = 0
                while not self._closed.is_set():
                    frame, _ = stream.read(_FRAME)
                    frame = frame[:, 0].copy()
                    rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
                    if not frames:
                        if rms >= threshold:
                            frames, loud, quiet = [frame], 1, 0
                        continue
                    frames.append(frame)
                    loud, quiet = (loud + 1, 0) if rms >= threshold else (loud, quiet + 1)
                    if quiet < _END_QUIET and len(frames) < _MAX_FRAMES:
                        continue
                    if loud >= _MIN_LOUD and self._consider(np.concatenate(frames)):
                        return
                    frames, loud, quiet = [], 0, 0
        except Exception:
            logger.exception("Listening for interruptions failed")

    def _consider(self, pcm: np.ndarray) -> bool:
        if self._closed.is_set():
            return True
        text = self._owner._ears.transcribe(pcm)
        verdict = judge(text, list(self._spoken))
        if verdict is None:
            logger.debug("While speaking, heard %r: ignored", text)
            return False
        logger.info("Interrupted by %r", text)
        self._heard(verdict)
        return True
