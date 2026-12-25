"""Conversation: streamed replies, interrupting Sebas, and what "this" means.

Offline: no microphone, no speakers, no Gemini. Speech synthesis and playback
are stand-ins that record what would have been said.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sebas_bootstrap import load_env  # noqa: E402

load_env()

from voice_pipeline import barge_in, mouth as mouth_mod  # noqa: E402


class _QuietMouth(mouth_mod.Mouth):
    """A Mouth whose synthesis returns the sentence itself and whose playback records it."""

    def __init__(self, play_seconds: float = 0.0):
        super().__init__(voice="bm_george")
        self.said: list[str] = []
        self.play_seconds = play_seconds

    def _synthesize(self, sentence: str) -> bytes:
        return sentence.encode()

    def _play(self, audio: bytes) -> bool:
        deadline = time.monotonic() + self.play_seconds
        while time.monotonic() < deadline:
            if self._stop.is_set():
                return False
            time.sleep(0.005)
        if self._stop.is_set():
            return False
        self.said.append(audio.decode())
        return True


def _no_events(test):
    p = mock.patch.object(mouth_mod, "emit", lambda *a, **k: None)
    p.start()
    test.addCleanup(p.stop)


class StreamedSpeech(unittest.TestCase):
    def setUp(self):
        _no_events(self)

    def test_sentences_are_spoken_as_they_arrive(self):
        m = _QuietMouth()
        speech = m.stream()
        for fragment in ("Good morning", ", sir. All three dep", "loyments are healthy", ". The last one"):
            speech.feed(fragment)
        time.sleep(0.2)
        self.assertEqual(m.said, ["Good morning, sir.", "All three deployments are healthy."])  # before the end
        speech.feed(" went out at noon")
        speech.finish("the whole reply, ignored because it was streamed")
        self.assertEqual(m.said[-1], "The last one went out at noon")

    def test_nothing_streamed_speaks_the_reply_whole(self):
        m = _QuietMouth()
        speech = m.stream()
        speech.finish("Very good, sir. It is done.")  # the local model, or a canned answer
        self.assertEqual(m.said, ["Very good, sir.", "It is done."])

    def test_a_broken_stream_is_said_again_whole(self):
        m = _QuietMouth()
        speech = m.stream()
        speech.feed("Half a sente")
        speech.finish("The full answer, sir.", whole=True)
        self.assertEqual(m.said, ["The full answer, sir."])

    def test_stopping_drops_the_rest(self):
        m = _QuietMouth(play_seconds=0.15)
        speech = m.stream()
        speech.feed("One. Two. Three. Four.")
        time.sleep(0.05)
        self.assertTrue(m.stop())
        speech.finish()
        self.assertEqual(m.said, [])
        self.assertTrue(m.was_stopped)
        self.assertFalse(m.stop())  # nothing left to stop


class Interrupting(unittest.TestCase):
    def setUp(self):
        _no_events(self)

    def test_what_counts_as_an_interruption(self):
        spoken = ["The build is green, sir.", "Shall I stop the old server?"]
        self.assertEqual(barge_in.judge("Sebas, stop.", spoken), "")
        self.assertEqual(barge_in.judge("Sebas", spoken), "")
        self.assertEqual(barge_in.judge("Sebas, what about tomorrow?", spoken), "what about tomorrow?")
        self.assertEqual(barge_in.judge("Wait.", spoken), "")
        self.assertEqual(barge_in.judge("Enough!", spoken), "")
        self.assertIsNone(barge_in.judge("Shall I stop the old server", spoken))  # his own voice, echoed
        self.assertIsNone(barge_in.judge("the build is green", spoken))
        self.assertIsNone(barge_in.judge("pass me the remote", spoken))  # someone else in the room
        self.assertIsNone(barge_in.judge("stop", ["Stop the old server?"]))  # he said "stop" himself

    def test_a_new_request_said_over_him_is_kept(self):
        m = _QuietMouth(play_seconds=0.2)

        class FakeBarge:
            def watch(self, spoken, heard):
                threading.Timer(0.05, heard, args=("what about tomorrow?",)).start()
                return types.SimpleNamespace(close=lambda: None)

        m.barge_in = FakeBarge()
        with m.interruptible():
            m.speak("A long answer. With many sentences. That nobody wants.")
        self.assertEqual(m.said, [])
        self.assertEqual(m.take_interruption(), "what about tomorrow?")
        self.assertIsNone(m.take_interruption())

    def test_outside_a_conversation_he_does_not_listen(self):
        m = _QuietMouth()
        m.barge_in = mock.Mock()
        m.speak("A reminder, sir.")  # a scheduled reminder: not interruptible by voice
        m.barge_in.watch.assert_not_called()
        self.assertEqual(m.said, ["A reminder, sir."])

    def test_can_be_turned_off(self):
        with mock.patch.dict(os.environ, {"SEBAS_BARGE_IN": "0"}):
            self.assertIsNone(barge_in.BargeIn(None, 500).watch([], lambda w: None))

    def test_playback_stops_within_a_block(self):
        written = []

        class FakeStream:
            def __init__(self, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, block):
                written.append(len(block))
                if len(written) == 3:
                    stop.set()

            def abort(self):
                written.append("aborted")

        import io

        import numpy as np
        import soundfile as sf

        buffer = io.BytesIO()
        sf.write(buffer, np.zeros(24000, dtype=np.float32), 24000, format="WAV")  # one second
        stop = threading.Event()
        with mock.patch.dict(sys.modules, {"sounddevice": types.SimpleNamespace(OutputStream=FakeStream)}):
            finished = mouth_mod.play_interruptible(buffer.getvalue(), stop)
        self.assertFalse(finished)
        self.assertEqual(written[-1], "aborted")
        self.assertLess(len(written), 6)  # stopped after ~3 of 20 blocks


class GeminiStreaming(unittest.TestCase):
    def _part(self, text=None, call=None):
        return types.SimpleNamespace(text=text, thought=False, thought_signature=None,
                                     function_call=types.SimpleNamespace(name=call, args={"q": 1}) if call else None)

    def _engine(self, chunks):
        from openjarvis.engine.cloud import CloudEngine

        engine = CloudEngine.__new__(CloudEngine)
        engine._thought_sigs = {}
        engine._google_client = types.SimpleNamespace(models=types.SimpleNamespace(
            generate_content_stream=lambda **kw: iter(chunks)))
        return engine

    def _chunk(self, *parts):
        return types.SimpleNamespace(usage_metadata=None,
                                     candidates=[types.SimpleNamespace(content=types.SimpleNamespace(parts=list(parts)))])

    def test_text_reaches_the_sink_as_it_streams(self):
        heard = []
        engine = self._engine([self._chunk(self._part("Good ")), self._chunk(self._part("evening, sir."))])
        result = engine._generate_google_streamed("gemini-x", [], None, heard.append, time.monotonic())
        self.assertEqual(heard, ["Good ", "evening, sir."])
        self.assertEqual(result["content"], "Good evening, sir.")
        self.assertNotIn("tool_calls", result)

    def test_tool_calls_come_through(self):
        engine = self._engine([self._chunk(self._part(call="github_activity"))])
        result = engine._generate_google_streamed("gemini-x", [], None, lambda t: None, time.monotonic())
        self.assertEqual(result["tool_calls"][0]["name"], "github_activity")

    def test_the_brain_passes_text_on_and_retries_whole_if_it_breaks(self):
        import sebas_brain

        sent: list[str] = []
        attempts = []

        def fake_ask(brain, provider, text):
            attempts.append(provider.model)
            if brain._on_text:
                brain._on_text("Half an ans")
            if len(attempts) == 1:
                from sebas_tests.test_sebas import _quota

                raise _quota(30000)
            return "The whole answer."

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": ""}), \
                mock.patch.object(sebas_brain, "gemini_reachable", return_value=True), \
                mock.patch.object(sebas_brain, "choose_gemini_models", side_effect=lambda k: ["flash-a", "flash-b"]), \
                mock.patch.object(sebas_brain, "choose_lite_models", side_effect=lambda k: ["lite"]), \
                mock.patch.object(sebas_brain, "choose_local_models", return_value=["qwen"]), \
                mock.patch.object(sebas_brain.Brain, "_restore_spent_models", lambda self: None), \
                mock.patch.object(sebas_brain.Brain, "_remember_spent_model", lambda *a: None), \
                mock.patch.object(sebas_brain.Brain, "_start_local_keepalive", lambda *a, **k: None), \
                mock.patch.object(sebas_brain.Brain, "_ask_once", fake_ask), \
                mock.patch.object(sebas_brain, "note_gemini_use", lambda units=1: None):
            brain = sebas_brain.Brain()
            reply = brain.ask("status?", on_text=sent.append)
        self.assertEqual(reply, "The whole answer.")
        self.assertEqual(sent, ["Half an ans"])  # the retry was not streamed again
        self.assertTrue(brain.stream_broken)
        self.assertEqual(len(attempts), 2)


class NothingTwice(unittest.TestCase):
    def test_a_retry_is_told_what_already_ran(self):
        """Task Manager opened twice: the first model ran the tool, then failed; the next one ran it again."""
        import sebas_brain

        prompts = []

        def fake_ask(self, provider, text):
            prompts.append(text)
            if len(prompts) == 1:
                sebas_brain._DONE.append(("open_app", "Opened task manager."))
                from sebas_tests.test_sebas import _quota

                raise _quota(30000)
            return "Task Manager is open, sir."

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k1", "GEMINI_API_KEY_2": ""}), \
                mock.patch.object(sebas_brain, "gemini_reachable", return_value=True), \
                mock.patch.object(sebas_brain, "choose_gemini_models", side_effect=lambda k: ["flash-a", "flash-b"]), \
                mock.patch.object(sebas_brain, "choose_lite_models", side_effect=lambda k: ["lite"]), \
                mock.patch.object(sebas_brain, "choose_local_models", return_value=["qwen"]), \
                mock.patch.object(sebas_brain.Brain, "_restore_spent_models", lambda self: None), \
                mock.patch.object(sebas_brain.Brain, "_remember_spent_model", lambda *a: None), \
                mock.patch.object(sebas_brain.Brain, "_start_local_keepalive", lambda *a, **k: None), \
                mock.patch.object(sebas_brain.Brain, "_ask_once", fake_ask), \
                mock.patch.object(sebas_brain, "note_gemini_use", lambda units=1: None):
            brain = sebas_brain.Brain()
            reply = brain.ask("open task manager")
        self.assertEqual(reply, "Task Manager is open, sir.")
        self.assertEqual(prompts[0], "open task manager")
        self.assertIn("Do NOT call these tools again", prompts[1])
        self.assertIn("open_app -> Opened task manager.", prompts[1])
        self.assertEqual(brain._history[-2].content, "open task manager")  # history keeps his words


class ThisAndThat(unittest.TestCase):
    def test_selection_is_returned_with_the_program(self):
        from custom_tools import context

        window = {"hwnd": 7, "title": "handler.py - Visual Studio Code", "app": "code", "pid": 1}
        with mock.patch.object(context, "front_window", return_value=window), \
                mock.patch.object(context, "selected_text", return_value="KeyError: 'user_id'"), \
                mock.patch.object(context, "read_window") as reading:
            result = context.WhatsInFrontTool().run_now(question="fix this error")
        self.assertIn("In front: code, window 'handler.py - Visual Studio Code'", result.content)
        self.assertIn("KeyError: 'user_id'", result.content)
        reading.assert_not_called()  # nothing sent to Gemini when text is selected

    def test_no_selection_reads_just_that_window(self):
        from custom_tools import context

        window = {"hwnd": 7, "title": "Error", "app": "chrome", "pid": 1}
        with mock.patch.object(context, "front_window", return_value=window), \
                mock.patch.object(context, "selected_text", return_value=""), \
                mock.patch.object(context, "window_png", return_value=b"png") as shot, \
                mock.patch.object(context, "read_window", return_value="A 404: the page is gone.") as reading:
            result = context.WhatsInFrontTool().run_now(question="what does this mean")
        shot.assert_called_once_with(7)
        self.assertEqual(reading.call_args.args[1], "what does this mean")
        self.assertIn("A 404", result.content)

    def test_every_request_says_what_is_in_front(self):
        import sebas_brain
        from custom_tools import desk

        windows = [{"hwnd": 4, "title": "Sebas", "app": "python"}, {"hwnd": 9, "title": "report.docx - Word", "app": "winword"}]
        with mock.patch.object(desk, "list_windows", return_value=windows), \
                mock.patch.object(desk, "_own", side_effect=lambda h: h == 4):
            self.assertEqual(sebas_brain._in_front(), " [In front: winword - report.docx - Word]")


if __name__ == "__main__":
    unittest.main()
