"""Speed: quick answers on the laptop, only the tools a request needs, and how hard Gemini thinks.

Offline: the laptop's volume, music keys and the model are stand-ins.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sebas_bootstrap import load_env  # noqa: E402

load_env()

import sebas_quick  # noqa: E402
import sebas_toolpick  # noqa: E402


class QuickAnswers(unittest.TestCase):
    def test_plain_questions_are_answered_without_gemini(self):
        self.assertRegex(sebas_quick.answer("What time is it?"), r"^It is \d{1,2}:\d\d [AP]M, sir\.$")
        self.assertRegex(sebas_quick.answer("Sebas, what's the date today"), r"^It is \w+day, the \d+(st|nd|rd|th) of ")
        battery = types.SimpleNamespace(percent=41.0, power_plugged=False, secsleft=5400)
        with mock.patch("psutil.sensors_battery", return_value=battery):
            self.assertEqual(sebas_quick.answer("battery please"),
                             "The battery is at 41 percent, on battery, about 1 hour 30 minutes left, sir.")

    def test_anything_more_goes_to_gemini(self):
        for text in ("what time is it in Tokyo", "open youtube", "play despacito", "set a reminder for 5",
                     "what's the time difference between India and London", ""):
            self.assertIsNone(sebas_quick.answer(text), text)

    def test_actions(self):
        from custom_tools import laptop, media_system

        calls = []
        with mock.patch.object(laptop, "_endpoint_volume") as endpoint, \
                mock.patch.object(laptop, "get_volume", return_value=(30, False)):
            endpoint.return_value.SetMasterVolumeLevelScalar = lambda v, _: calls.append(("level", round(v * 100)))
            endpoint.return_value.SetMute = lambda m, _: calls.append(("mute", m))
            self.assertEqual(sebas_quick.answer("volume to 45"), "Volume set to 45 percent, sir.")
            self.assertEqual(sebas_quick.answer("turn the volume up"), "Volume up to 40 percent, sir.")
            self.assertEqual(sebas_quick.answer("mute"), "The sound is muted, sir.")
        self.assertIn(("level", 45), calls)
        self.assertIn(("mute", 1), calls)
        with mock.patch.object(media_system, "press_media_key") as key, \
                mock.patch.object(media_system, "spotify_now_playing", return_value="Clair de Lune by Debussy"), \
                mock.patch.object(media_system.time, "sleep", lambda s: None):
            self.assertEqual(sebas_quick.answer("next song"), "The next track, sir. Now playing Clair de Lune by Debussy.")
        key.assert_called_once_with("next")

    def test_from_discord_only_what_changes_nothing(self):
        prefix = "(Written to you on Discord by the master) "
        self.assertIsNone(sebas_quick.answer(prefix + "next song"))  # actions from afar keep the remote check
        self.assertIsNone(sebas_quick.answer(prefix + "volume to 10"))
        self.assertIsNotNone(sebas_quick.answer(prefix + "what time is it"))

    def test_the_brain_uses_them_and_remembers_them(self):
        import sebas_brain

        brain = sebas_brain.Brain.__new__(sebas_brain.Brain)
        brain._history, brain._on_text = [], None
        with mock.patch.object(sebas_brain.Brain, "_ask", side_effect=AssertionError("Gemini was asked")):
            reply = brain._ask_locked("what time is it")
        self.assertTrue(reply.startswith("It is "))
        self.assertEqual([m.content for m in brain._history], ["what time is it", reply])


def _specs(*names_and_descriptions):
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {}}}
            for n, d in names_and_descriptions]


SPECS = _specs(
    ("web_search", "Search the web."), ("remember", "Remember a fact."), ("whats_in_front", "What this is."),
    ("set_reminder", "Set a reminder."), ("add_task", "Add a to-do."), ("start_errand", "Several steps in order."),
    ("media_control", "Control whatever is playing: play or pause, next track."),
    ("send_message", "Send a WhatsApp message or an email."),
    ("vercel_deployments", "Check the Vercel deployments."), ("get_weather", "Current weather for a place."),
    ("manage_files", "Move, rename or zip files and folders."), ("anime_airing", "Anime airing this week."),
)


class PickingTools(unittest.TestCase):
    def setUp(self):
        sebas_toolpick._recent.clear()
        sebas_toolpick._turn.clear()

    def test_the_core_and_the_match(self):
        chosen = sebas_toolpick.pick("[Now: Friday] [In front: code - app.js] pause the music", SPECS)
        self.assertIn("media_control", chosen)
        self.assertTrue(set(sebas_toolpick.CORE) <= chosen)
        self.assertNotIn("anime_airing", chosen)
        self.assertNotIn("send_message", chosen)
        self.assertIn("send_message", sebas_toolpick.pick("email Professor Mehta that I am late", SPECS))
        self.assertIn("get_weather", sebas_toolpick.pick("is it going to rain tomorrow", SPECS))

    def test_last_requests_tools_carry_over(self):
        sebas_toolpick.note_used("vercel_deployments")
        sebas_toolpick.end_request()
        self.assertIn("vercel_deployments", sebas_toolpick.pick("and the other one?", SPECS))
        for _ in range(2):
            sebas_toolpick.end_request()
            sebas_toolpick.note_used("remember")
        sebas_toolpick.end_request()
        self.assertNotIn("vercel_deployments", sebas_toolpick.pick("and the other one?", SPECS))  # only the last two

    def test_more_tools_brings_the_full_list(self):
        from openjarvis.agents import orchestrator

        sent: list[list[str]] = []
        replies = iter([
            {"content": "", "tool_calls": [{"id": "c1", "name": "more_tools", "arguments": "{}"}]},
            {"content": "", "tool_calls": [{"id": "c2", "name": "anime_airing", "arguments": "{}"}]},
            {"content": "Three shows tonight, sir."},
        ])

        agent = orchestrator.OrchestratorAgent.__new__(orchestrator.OrchestratorAgent)
        agent._system_prompt, agent._max_turns, agent._loop_guard, agent._parallel_tools = "", 5, None, False
        agent._tools = SPECS
        agent._executor = types.SimpleNamespace(
            get_openai_tools=lambda: SPECS,
            execute=lambda tc: types.SimpleNamespace(tool_name=tc.name, content="3 shows", success=True))
        agent._emit_turn_start = agent._emit_turn_end = lambda *a, **k: None
        agent._build_messages = lambda *a, **k: []
        agent._check_tool_allowed = lambda tc: None
        agent._check_continuation = lambda result, messages: result.get("content", "")
        agent._strip_think_tags = lambda c: c

        def generate(messages, **kw):
            sent.append([t["function"]["name"] for t in kw.get("tools", [])])
            return next(replies)

        agent._generate = generate
        orchestrator.TOOL_PICK.fn = lambda specs: {"web_search", "remember"}
        orchestrator.TOOL_PICK.more = sebas_toolpick.more_tools_spec()
        try:
            result = agent._run_function_calling("anime tonight?")
        finally:
            orchestrator.TOOL_PICK.fn = None
        self.assertEqual(result.content, "Three shows tonight, sir.")
        self.assertEqual(sorted(sent[0]), ["more_tools", "remember", "web_search"])
        self.assertIn("anime_airing", sent[1])  # the full list after more_tools
        self.assertNotIn("more_tools", sent[1])


class Thinking(unittest.TestCase):
    def test_everyday_requests_think_least(self):
        import sebas_brain

        for text in ("what is on tv", "open youtube", "(Written to you on Discord) pause the music", "good morning"):
            self.assertEqual(sebas_brain.thinking_for(text), "minimal", text)
        for text in ("prepare me for the DBMS exam", "add three tasks and then read my agenda",
                     "why is my build failing", "[Standing order 2] check the deploy", "word " * 30):
            self.assertEqual(sebas_brain.thinking_for(text), "low", text)

    def test_the_setting_still_wins(self):
        from openjarvis.engine import cloud

        genai_types = types.SimpleNamespace(ThinkingConfig=lambda **kw: kw)
        cloud.THINKING.level = "minimal"
        try:
            with mock.patch.dict("os.environ", {"SEBAS_GEMINI_THINKING": ""}):
                self.assertEqual(cloud._google_thinking_config("gemini-2.5-flash", genai_types), {"thinking_budget": 0})
            with mock.patch.dict("os.environ", {"SEBAS_GEMINI_THINKING": "medium"}):
                self.assertEqual(cloud._google_thinking_config("gemini-2.5-flash", genai_types), {"thinking_budget": 2048})
        finally:
            cloud.THINKING.level = None


class Resting(unittest.TestCase):
    """The request model and the voice let go after a quiet spell, and come back on speech."""

    def test_request_model_rests_and_comes_back(self):
        from voice_pipeline import ears as ears_module

        opened = []
        with mock.patch.object(ears_module.Ears, "_open", staticmethod(lambda name: opened.append(name) or object())), \
                mock.patch.dict("os.environ", {"SEBAS_REST_MINUTES": "0"}):
            ears = ears_module.Ears("small.en", 500, rests=True)
            ears.load()
            self.assertTrue(ears.loaded())
            ears._release_main()
            self.assertFalse(ears.loaded())
            ears.prefetch()
            for _ in range(100):
                if ears.loaded():
                    break
                import time
                time.sleep(0.01)
            self.assertTrue(ears.loaded())
        self.assertEqual(opened, ["small.en", "small.en"])

    def test_quick_ears_never_rest(self):
        from voice_pipeline import ears as ears_module

        quick = ears_module.Ears("tiny.en", 500)
        self.assertIsNone(quick._rest)
        quick.prefetch()  # nothing to do, nothing raised

    def test_zero_means_never(self):
        from voice_pipeline.ears import IdleRelease

        fired = []
        rest = IdleRelease(lambda: fired.append(1), "x", minutes=lambda: 0)
        rest.touch()
        self.assertIsNone(rest._timer)
        rest = IdleRelease(lambda: fired.append(1), "x", minutes=lambda: 0.0005)  # 30 ms
        rest.touch()
        import time
        time.sleep(0.2)
        self.assertEqual(fired, [1])

    def test_the_voice_rests_but_not_mid_sentence(self):
        from voice_pipeline import mouth as mouth_module

        loads = []
        with mock.patch.object(mouth_module, "_load_kokoro", lambda: loads.append(1) or object()):
            mouth = mouth_module.Mouth(voice="bm_george")
            mouth._kokoro = object()
            with mouth._speaking:
                mouth._release()
            self.assertIsNotNone(mouth._kokoro)  # speaking: kept
            mouth._release()
            self.assertIsNone(mouth._kokoro)
            mouth._reload()
            self.assertIsNotNone(mouth._kokoro)
        self.assertEqual(loads, [1])


if __name__ == "__main__":
    unittest.main()
