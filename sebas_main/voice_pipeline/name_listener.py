"""Wake on the name: react only to sentences that begin with "Sebas".

Every stretch of speech is transcribed locally by a small, fast Whisper model;
anything not addressed to Sebas is discarded. This makes both forms work:

    "Sebas, rise."              -> Sebas answers and waits for a request
    "Sebas, open YouTube."      -> the request is handled straight away
"""

from __future__ import annotations

import collections
import logging
import re
import threading
from difflib import SequenceMatcher

import numpy as np
import sounddevice as sd

from sebas_events import emit
from voice_pipeline.ears import Ears

logger = logging.getLogger("sebas.voice")

NAME = "sebas"
# Spellings Whisper produces for "Sebas" that plain similarity would miss.
_ALIASES = {"sebas", "sebass", "sebaz", "seebas", "sebbas", "sabas", "sebus", "cebas", "sevas",
            "sebers", "sebbers", "sebas's",
            # how the multilingual model writes it in Hindi and Gujarati
            "सेबास", "सेबस", "सेबाज़", "सेबाज", "सीबास", "सिबास", "सबास", "सेवास",
            "સેબાસ", "સેબસ", "સીબાસ", "સિબાસ", "સબાસ", "સેવાસ"}
_SCRIPT_NAMES = ("सेबास", "સેબાસ")
_FILLERS = {"hey", "hi", "hello", "ok", "okay", "oh", "so", "um", "uh", "yo", "now"}
SUMMON_WORDS = {"", "rise", "arise", "wake up", "awaken", "are you there",
                "utho", "uthiye", "उठो", "उठिए", "उठिये", "ઊઠો", "ઉઠો", "ઊઠો હવે"}
# What Whisper has made of "rise" in this house ("Sebas, Horizon." in the log).
_RISE_MISHEARD = {"horizon", "horizons", "raise", "rice", "rise up", "rides", "price", "wise", "rights",
                  "riza", "nice", "ice", "rays", "arrives", "arise up"}

_RATE = 16000
_FRAME = 1280  # 80 ms
_PRE_ROLL_FRAMES = 4  # keep 320 ms before speech starts, so the "S" is not clipped
_MIN_SPEECH_FRAMES = 4


def _end_silence_frames() -> int:
    """Quiet frames that end an utterance (SEBAS_PAUSE_SECONDS, default 1.2 s;
    it was 0.72 s, which cut people off when they paused to think)."""
    from voice_pipeline.ears import pause_seconds

    return max(5, round(pause_seconds() * _RATE / _FRAME))


def _max_frames() -> int:
    from voice_pipeline.ears import max_speech_seconds

    return int(max_speech_seconds() * _RATE / _FRAME)
_NAME_CHECK_SECONDS = 3


def _norm(word: str) -> str:
    """Letters only, lower case: Latin, Devanagari (Hindi) and Gujarati, with their vowel signs."""
    return re.sub(r"[^a-zऀ-ॣ०-ॿ઀-ૣ૦-૿]", "", word.lower())


def _is_name(candidate: str) -> bool:
    if candidate in _ALIASES or SequenceMatcher(None, candidate, NAME).ratio() >= 0.8:
        return True
    return any(SequenceMatcher(None, candidate, name).ratio() >= 0.75 for name in _SCRIPT_NAMES)


# What the quick model makes of "Sebas" when it gets it wrong (heard in testing:
# "Service, watch the writer today."). Such a first word is not taken as the name
# by itself; it earns a second listen by the accurate model.
_NEAR_MISSES = {"service", "servis", "savas", "sabbath", "seabass", "seabus", "subas", "zebras",
                "zebra", "sebastian", "seb", "sabis", "cebus", "sevis", "serbus", "sebis", "thebes"}


def sounds_like_name(text: str) -> bool:
    """True when ``text`` opens with something close to "Sebas" without being it."""
    words = [_norm(w) for w in text.split()]
    words = [w for w in words if w]
    while words and words[0] in _FILLERS:
        words = words[1:]
    if not words:
        return False
    one, two = words[0], words[0] + (words[1] if len(words) > 1 else "")
    return one in _NEAR_MISSES or two in _NEAR_MISSES or SequenceMatcher(None, one, NAME).ratio() >= 0.6


def split_address(text: str) -> str | None:
    """If ``text`` is addressed to Sebas, return what follows the name, else None."""
    words = text.split()
    i = 0
    while i < len(words) and i < 2 and _norm(words[i]) in _FILLERS:
        i += 1
    if i >= len(words):
        return None
    one = _norm(words[i])
    two = one + _norm(words[i + 1]) if i + 1 < len(words) else ""
    if one and _is_name(one):
        rest = words[i + 1 :]
    elif two and _is_name(two):  # "Seb us, ..."
        rest = words[i + 2 :]
    else:
        return None
    return " ".join(rest).lstrip(",.;:!?- ").strip()


def is_summon(remainder: str) -> bool:
    """True when the user only called Sebas ("Sebas", "Sebas, rise")."""
    words = [w for w in (_norm(w) for w in remainder.split()) if w]
    if " ".join(words) in SUMMON_WORDS or " ".join(words) in _RISE_MISHEARD:
        return True
    # A single word that sounds like "rise" ("Riza", "rights") is a summon too.
    # Misreading a one-word request this way costs only a "What do you need?".
    return len(words) == 1 and any(
        SequenceMatcher(None, words[0], w).ratio() >= 0.5 for w in ("rise", "arise")
    )


SLEEP_PHRASES = {
    "sleep", "go to sleep", "goodnight", "good night", "rest", "go rest", "retire",
    "shut down", "shutdown", "turn off", "power down", "that will be all", "thats all",
    "dismissed", "you may go", "you may retire", "sleep now", "go to bed",
}


def is_sleep_request(text: str) -> bool:
    """True for "sleep" / "good night" / "that will be all" said on its own.

    Only the whole request counts, so "turn off the wifi" is not mistaken for
    sending Sebas to sleep. A leading "Sebas," and politeness are ignored.
    """
    words = re.sub(r"[^a-z ]", "", text.lower()).split()
    if words and _is_name(words[0]):
        words = words[1:]
    words = [w for w in words if w not in {"please", "now", "sebas", "ok", "okay", "you", "can"}] or words
    return " ".join(words) in SLEEP_PHRASES


def request_text(remainder: str) -> str:
    """Drop a leading "rise" from a request: "rise and check GitHub" -> "check GitHub"."""
    return re.sub(r"^a?rise\b[,.!]?\s*(and\s+)?", "", remainder, flags=re.IGNORECASE).strip()


_MUTED = threading.Event()


def set_muted(on: bool) -> None:
    """Mute or unmute the microphone: while muted, Sebas hears nothing, not even his name."""
    if on == _MUTED.is_set():
        return
    _MUTED.set() if on else _MUTED.clear()
    logger.info("Microphone %s", "muted" if on else "unmuted")
    emit("muted", on=on)
    emit("mic", level=0.0)


def is_muted() -> bool:
    return _MUTED.is_set()


class PushToTalk(Exception):
    """Raised inside the listener when the UI's bell button is pressed."""


class NameListener:
    """Waits until someone says a sentence starting with "Sebas"."""

    def __init__(self, ears: Ears, silence_threshold: int, confirm: Ears | None = None) -> None:
        self._ears = ears
        self.on_speech = None  # called when speech begins: reloads what was let go while idle
        self._confirm = confirm  # the accurate model: a second opinion on near-misses
        self._threshold = silence_threshold
        self._push_to_talk = threading.Event()

    def push_to_talk(self) -> None:
        """Stop waiting for the name; the next utterance is a request."""
        self._push_to_talk.set()

    def next_utterance(self, stream) -> np.ndarray:
        """Read frames until one stretch of speech has been captured."""
        pre_roll: collections.deque = collections.deque(maxlen=_PRE_ROLL_FRAMES)
        frames: list[np.ndarray] = []
        loud = quiet = 0
        end_quiet, longest = _end_silence_frames(), _max_frames()
        shown = -1.0  # the mic level the interface last received
        while True:
            if self._push_to_talk.is_set():
                self._push_to_talk.clear()
                raise PushToTalk
            frame, _ = stream.read(_FRAME)  # read even when muted, so the stream never backs up
            if _MUTED.is_set():
                pre_roll.clear()
                frames, loud, quiet, shown = [], 0, 0, 0.0
                continue
            frame = frame[:, 0].copy()
            rms = float(np.sqrt(np.mean(frame.astype(np.float64) ** 2)))
            # In tenths, and only when it changes: silence costs the interface nothing
            # (this once sent 12 updates a second, all day long).
            level = round(min(1.0, rms / (self._threshold * 8)), 1)
            if level != shown:
                shown = level
                emit("mic", level=level)
            is_loud = rms >= self._threshold
            if not frames:
                pre_roll.append(frame)
                if is_loud:
                    frames, loud, quiet = list(pre_roll), 1, 0
                    if self.on_speech is not None:
                        try:
                            self.on_speech()
                        except Exception:
                            logger.debug("on_speech failed", exc_info=True)
                continue
            frames.append(frame)
            if is_loud:
                loud, quiet = loud + 1, 0
            else:
                quiet += 1
            if quiet >= end_quiet or len(frames) >= longest:
                if loud >= _MIN_SPEECH_FRAMES:
                    return np.concatenate(frames)
                pre_roll.clear()
                frames, loud, quiet = [], 0, 0  # a click or cough; keep waiting

    def wait(self) -> tuple[np.ndarray | None, str]:
        """Return the audio and the words after "Sebas" for the next address.

        Returns ``(None, "")`` when push-to-talk interrupts the wait.
        """
        with sd.InputStream(samplerate=_RATE, channels=1, dtype="int16", blocksize=_FRAME) as stream:
            while True:
                try:
                    pcm = self.next_utterance(stream)
                except PushToTalk:
                    return None, ""
                # "Sebas" always comes first, so only the opening seconds need
                # checking: long background speech (TV, a call) costs far less.
                opening = pcm[: _RATE * _NAME_CHECK_SECONDS]
                text = self._ears.transcribe(opening)
                remainder = split_address(text)
                if remainder is None and self._confirm is not None and sounds_like_name(text):
                    # "Service, ..." may well be "Sebas, ...": let the accurate model decide
                    second = self._confirm.transcribe(opening)
                    remainder = split_address(second)
                    logger.info("Near-miss %r re-checked as %r: %s", text, second,
                                "addressed" if remainder is not None else "not addressed")
                if remainder is not None:
                    logger.info("Woke on %r (%.1f s of speech)", text, pcm.size / _RATE)
                    return pcm, remainder
                logger.debug("Not addressed to Sebas: %r", text)  # other speech is not kept in the log
