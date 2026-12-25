"""Speech output with Kokoro, run through ONNX Runtime (no PyTorch).

The same Kokoro voices (bm_george and friends) as the PyTorch build, at about a
fifth of the memory: measured on this laptop, ~205 MB instead of ~1,140 MB,
loading in 2 s instead of 10 s. The fp16 model and voices (~200 MB) are
downloaded to ~/.cache/sebas/kokoro on first use.
"""

from __future__ import annotations

import io
import logging
import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from openjarvis.speech.voice_io import play_wav

from sebas_events import emit

logger = logging.getLogger("sebas.voice")

_CHIME_RATE = 24000
_MODEL_DIR = Path(os.environ.get("SEBAS_TTS_DIR") or Path.home() / ".cache" / "sebas" / "kokoro")
_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_MODEL_FILE, _VOICES_FILE = "kokoro-v1.0.fp16.onnx", "voices-v1.0.bin"
_TTS_THREADS = 4  # faster than real time on this CPU without hogging every core


def _ensure_model_files() -> tuple[Path, Path]:
    import httpx

    _MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name in (_MODEL_FILE, _VOICES_FILE):
        target = _MODEL_DIR / name
        if target.exists() and target.stat().st_size > 1_000_000:
            continue
        logger.warning("Downloading the voice model %s (first run only)...", name)
        partial = target.with_suffix(".part")
        with httpx.stream("GET", _MODEL_URL + name, follow_redirects=True, timeout=120) as response:
            response.raise_for_status()
            with open(partial, "wb") as fh:
                for chunk in response.iter_bytes(1 << 20):
                    fh.write(chunk)
        partial.replace(target)
    return _MODEL_DIR / _MODEL_FILE, _MODEL_DIR / _VOICES_FILE


def _load_kokoro():
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    model, voices = _ensure_model_files()
    options = ort.SessionOptions()
    options.enable_cpu_mem_arena = False  # the arena alone held ~400 MB that speech never needed
    options.intra_op_num_threads = _TTS_THREADS
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, str(voices))
_ENVELOPE_STEP = 0.04  # seconds per loudness value sent to the UI


def loudness_envelope(wav_bytes: bytes) -> list[float]:
    """Loudness of a WAV clip in 40 ms steps, scaled to 0..1, for lip-sync."""
    data, rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    step = max(1, int(rate * _ENVELOPE_STEP))
    usable = data[: data.size - data.size % step]
    if usable.size == 0:
        return []
    rms = np.sqrt(np.mean(usable.reshape(-1, step) ** 2, axis=1))
    peak = float(rms.max()) or 1.0
    return [round(float(v) / peak, 3) for v in rms]


def clean_for_speech(text: str) -> str:
    """Remove formatting that would otherwise be read aloud."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links keep their label
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^\s*(#+|[-*+]|\d+\.|>)\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`~|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    # "।" and "॥" end sentences in Hindi (Gujarati uses the full stop)
    parts = re.split(r"(?<=[.!?;:।॥])\s+|(?<=[।॥])(?=\S)", text)
    return [part.strip() for part in parts if part and part.strip()]


_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_GUJARATI = re.compile(r"[઀-૿]")


def script_language(sentence: str) -> str:
    """"hi" or "gu" for a sentence written mostly in that script, else "en"."""
    hindi, gujarati = len(_DEVANAGARI.findall(sentence)), len(_GUJARATI.findall(sentence))
    latin = len(re.findall(r"[A-Za-z]", sentence))
    if max(hindi, gujarati) == 0 or latin > 2 * max(hindi, gujarati):
        return "en"
    return "gu" if gujarati > hindi else "hi"


def _gujarati(sentence: str) -> tuple[np.ndarray, int] | None:
    """The native Gujarati voice (MMS), levelled to Kokoro's loudness and rate;
    None when it is turned off or unavailable, so Kokoro's Hindi voice reads it."""
    from voice_pipeline import gujarati_voice

    if not gujarati_voice.wanted():
        return None
    try:
        from scipy.signal import resample_poly

        audio, _ = gujarati_voice.synthesize(sentence)
        if audio.size == 0:
            return None
        audio = resample_poly(audio, 3, 2).astype(np.float32)  # 16 kHz -> Kokoro's 24 kHz
        peak = float(np.abs(audio).max()) or 1.0
        return np.clip(audio * min(3.0, 0.7 / peak), -1, 1).astype(np.float32), 24000
    except Exception:
        logger.exception("The Gujarati voice failed; using the Hindi voice for this sentence")
        return None


_PLAY_BLOCK = 0.05  # seconds of audio written at a time, so a stop takes effect within ~50 ms


def _decode(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    data, rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), rate


def play_interruptible(wav_bytes: bytes, stop: threading.Event) -> bool:
    """Play a WAV clip; returns False if ``stop`` was set before it finished."""
    import sounddevice as sd

    data, rate = _decode(wav_bytes)
    step = max(1, int(rate * _PLAY_BLOCK))
    with sd.OutputStream(samplerate=rate, channels=1, dtype="float32") as out:
        for start in range(0, data.size, step):
            if stop.is_set():
                out.abort()
                return False
            out.write(data[start:start + step])
    return not stop.is_set()


def indic_voice() -> str:
    """Kokoro's Hindi voice, used for Hindi and (with Gujarati pronunciation) Gujarati."""
    return os.environ.get("SEBAS_HINDI_VOICE", "").split("#")[0].strip() or "hm_omega"


class Mouth:
    """Speaks text through the default output device."""

    def __init__(self, voice: str) -> None:
        self._kokoro = None
        from voice_pipeline.ears import IdleRelease, rest_minutes

        self._rest = IdleRelease(self._release, "the voice", rest_minutes)
        self._voice = voice
        self._lang = "en-gb" if voice.startswith("b") else "en-us"
        # Reminders speak from a timer thread; one voice at a time.
        self._speaking = threading.Lock()
        # The laptop and Discord share one Kokoro: one synthesis at a time.
        self._synth_lock = threading.Lock()
        self._stop = threading.Event()  # set by stop(): the current speech ends at once
        self.barge_in = None  # voice_pipeline.barge_in.BargeIn, listening while he talks (attached by run_sebas)
        self._listen_for_interruptions = False
        self.interruption: str | None = None  # what the user said over him: "" for "stop", else a request

    # ------------------------------------------------------------------ interrupting

    def stop(self) -> bool:
        """Stop speaking now (the portrait clicked, Esc, or "Sebas, stop"). True if he was speaking."""
        speaking = self._speaking.locked()
        if speaking:
            self._stop.set()
            logger.info("Speech interrupted")
        return speaking

    @property
    def was_stopped(self) -> bool:
        return self._stop.is_set()

    def interruptible(self):
        """Within this block, speech listens for "Sebas, stop" / "Sebas, <new request>"."""
        mouth = self

        class _Scope:
            def __enter__(self):
                mouth._listen_for_interruptions = True
                mouth.interruption = None
                return mouth

            def __exit__(self, *exc):
                mouth._listen_for_interruptions = False
                return False

        return _Scope()

    def take_interruption(self) -> str | None:
        heard, self.interruption = self.interruption, None
        return heard

    def _start_barge_in(self, spoken: list[str]):
        if self.barge_in is None or not self._listen_for_interruptions:
            return None

        def heard(what: str) -> None:
            self.interruption = what
            self._stop.set()

        try:
            return self.barge_in.watch(spoken, heard)
        except Exception:
            logger.exception("Could not listen for interruptions")
            return None

    def _play(self, audio: bytes) -> bool:
        emit("speech", envelope=loudness_envelope(audio), step=_ENVELOPE_STEP)
        return play_interruptible(audio, self._stop)

    def load(self) -> None:
        """Load the model now, so the first reply is not delayed by it."""
        self._synthesize("Ready.")

    def prefetch(self) -> None:
        """Speech has begun: if the voice was let go, load it again in the background."""
        if self._kokoro is None:
            threading.Thread(target=self._reload, name="voice-prefetch", daemon=True).start()

    def _reload(self) -> None:
        with self._synth_lock:
            if self._kokoro is None:
                self._kokoro = _load_kokoro()
        self._rest.touch()

    def _release(self) -> None:
        """Let the voice go after rest_minutes() silent (~250 MB); reloaded on demand."""
        if self._speaking.locked():
            self._rest.touch()
            return
        with self._synth_lock:
            dropped, self._kokoro = self._kokoro, None
        if dropped is not None:
            del dropped
            import gc

            gc.collect()

    def _create(self, sentence: str) -> tuple[np.ndarray, int]:
        with self._synth_lock:
            if self._kokoro is None:
                self._kokoro = _load_kokoro()
            self._rest.touch()
            language = script_language(sentence)
            if language == "en":
                return self._kokoro.create(sentence, voice=self._voice, speed=1.0, lang=self._lang)
            if language == "gu":
                native = _gujarati(sentence)
                if native is not None:
                    return native
            # Kokoro's Hindi voice; espeak-ng supplies the Hindi ("hi") or Gujarati ("gu") pronunciation
            return self._kokoro.create(sentence, voice=indic_voice(), speed=1.0, lang=language)

    def _synthesize(self, sentence: str) -> bytes:
        audio, rate = self._create(sentence)
        buffer = io.BytesIO()
        sf.write(buffer, audio, rate, format="WAV")
        return buffer.getvalue()

    def render(self, text: str) -> tuple[np.ndarray, int]:
        """The whole of ``text`` as audio, without playing it (for Discord)."""
        clips, rate = [], 24000
        for sentence in split_sentences(clean_for_speech(text)):
            audio, rate = self._create(sentence)
            clips += [np.asarray(audio, dtype=np.float32), np.zeros(int(rate * 0.12), dtype=np.float32)]
        return (np.concatenate(clips) if clips else np.zeros(0, dtype=np.float32)), rate

    def speak(self, text: str) -> None:
        """Speak ``text``, starting as soon as its first sentence is ready."""
        with self._speaking:
            self._speak(text)

    def speak_if_free(self, text: str) -> bool:
        """Speak unless Sebas is already talking (game banter must never queue up)."""
        if not self._speaking.acquire(blocking=False):
            return False
        try:
            self._speak(text)
        finally:
            self._speaking.release()
        return True

    def _speak(self, text: str) -> None:
        sentences = split_sentences(clean_for_speech(text))
        # Synthesis runs ahead of playback, so there are no gaps between sentences.
        ready: queue.Queue[bytes | None] = queue.Queue(maxsize=2)
        failures: list[Exception] = []

        def produce() -> None:
            try:
                for sentence in sentences:
                    ready.put(self._synthesize(sentence))
            except Exception as exc:
                failures.append(exc)
            finally:
                ready.put(None)

        self._stop.clear()
        started = time.monotonic()
        threading.Thread(target=produce, daemon=True).start()
        emit("state", state="speaking")
        watch = self._start_barge_in(sentences)
        first = True
        try:
            while (audio := ready.get()) is not None:
                if first:
                    first = False
                    logger.info("Turn: first words ready to speak after %d ms", (time.monotonic() - started) * 1000)
                if audio and not self._stop.is_set() and not self._play(audio):
                    break
        finally:
            if watch is not None:
                watch.close()
            emit("speech", envelope=[], step=_ENVELOPE_STEP)
            emit("state", state="idle")
        if failures and not self._stop.is_set():
            raise failures[0]

    def stream(self) -> "SpeechStream":
        """Speak a reply while it is still being written: feed() text as it arrives, then finish()."""
        return SpeechStream(self)

    def chime(self) -> None:
        """Play a short tone to show that Sebas is listening."""
        times = np.arange(int(_CHIME_RATE * 0.12)) / _CHIME_RATE
        tone = 0.2 * np.sin(2 * np.pi * 880 * times) * np.hanning(times.size)
        buffer = io.BytesIO()
        sf.write(buffer, tone, _CHIME_RATE, format="WAV")
        with self._speaking:
            play_wav(buffer.getvalue())


_SENTENCE_END = re.compile(r"[.!?;:।॥](?=[\s\"')\]]|$)")


class SpeechStream:
    """A reply spoken sentence by sentence as its text streams in from the model.

    feed() may be called from the model's thread with any fragment of text; each
    complete sentence is synthesised and played in order on a worker thread. The
    first sentence starts playing while the model is still writing the rest.
    """

    def __init__(self, mouth: Mouth) -> None:
        self._mouth = mouth
        self._buffer = ""
        self._sentences: queue.Queue[str | None] = queue.Queue()
        self._spoken: list[str] = []  # every sentence queued, for the echo check while he talks
        self._thread: threading.Thread | None = None
        self._closed = False
        self.fed = False  # any text at all arrived
        self.error: Exception | None = None

    def feed(self, fragment: str) -> None:
        if self._closed or not fragment:
            return
        self.fed = True
        self._buffer += fragment
        # every complete sentence goes now; the unfinished tail waits for more text
        last = None
        for last in _SENTENCE_END.finditer(self._buffer):
            pass
        if last is not None:
            head, self._buffer = self._buffer[: last.end()], self._buffer[last.end():]
            self._queue(head)

    def _queue(self, text: str) -> None:
        for sentence in split_sentences(clean_for_speech(text)):
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            self._spoken.append(sentence)
            self._sentences.put(sentence)

    def finish(self, fallback: str = "", whole: bool = False) -> None:
        """Speak what is left and wait until he has finished (or was stopped). ``fallback``
        is spoken whole when nothing was streamed (the local model, a canned answer), or
        when ``whole`` says the stream broke part-way and the reply came again in full."""
        if self._closed:
            return
        if whole:
            self._buffer = ""
            if fallback and not self._mouth._stop.is_set():
                self._queue(fallback)
        else:
            if self._buffer.strip():
                self._queue(self._buffer)
            self._buffer = ""
            if not self.fed and fallback:
                self._queue(fallback)
        self._closed = True
        if self._thread is not None:
            self._sentences.put(None)
            self._thread.join()
        if self.error is not None:
            raise self.error

    def _run(self) -> None:
        mouth = self._mouth
        with mouth._speaking:
            mouth._stop.clear()
            ready: queue.Queue[bytes | None] = queue.Queue(maxsize=2)

            def produce() -> None:
                try:
                    while (sentence := self._sentences.get()) is not None:
                        if mouth._stop.is_set():
                            continue  # drain: the rest of the reply goes unsaid
                        ready.put(mouth._synthesize(sentence))
                except Exception as exc:
                    self.error = exc
                finally:
                    ready.put(None)

            threading.Thread(target=produce, daemon=True).start()
            emit("state", state="speaking")
            watch = mouth._start_barge_in(self._spoken)
            try:
                while (audio := ready.get()) is not None:
                    if audio and not mouth._stop.is_set():
                        mouth._play(audio)
            finally:
                if watch is not None:
                    watch.close()
                emit("speech", envelope=[], step=_ENVELOPE_STEP)
                emit("state", state="idle")
        if mouth._stop.is_set():
            self.error = None  # stopping on purpose is not a failure
