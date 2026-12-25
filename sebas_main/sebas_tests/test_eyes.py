"""Eyes: presence, the sentinel and its live feed. Offline: no webcam, no Discord."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sebas_bootstrap import load_env  # noqa: E402

load_env()

import sebas_eyes  # noqa: E402
from sebas_eyes import Presence  # noqa: E402

ME = {"me": True, "stranger": False, "seen": True}
NOBODY = {"me": False, "stranger": False, "seen": True}
STRANGER = {"me": False, "stranger": True, "seen": True}
DARK = {"me": False, "stranger": False, "seen": False}


class Seeing(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.mine = rng.normal(size=(4, 128)).astype(np.float32)
        self.other = rng.normal(size=128).astype(np.float32)

    def test_my_face_and_a_strangers(self):
        near_me = self.mine[1] + 0.2 * np.random.default_rng(1).normal(size=128)
        self.assertGreater(sebas_eyes.similarity(near_me, self.mine), sebas_eyes.ME)
        self.assertLess(sebas_eyes.similarity(self.other, self.mine), sebas_eyes.STRANGER)
        box = np.zeros(15)
        verdict = lambda *a: {k: v for k, v in sebas_eyes.judge(*a).items() if k in ("me", "stranger", "seen")}
        self.assertEqual(verdict([(box, near_me)], self.mine, 120), ME)
        self.assertEqual(verdict([(box, self.other)], self.mine, 120), STRANGER)
        self.assertEqual(verdict([], self.mine, 120), NOBODY)
        self.assertEqual(verdict([(box, self.other)], self.mine, 10), DARK)  # too dark to say

    def test_a_relative_with_a_clear_face_is_a_stranger(self):
        """His father scored in the old 'cannot tell' band: a clear face must now match well."""
        clear, poor = np.zeros(15), np.zeros(15)
        clear[2] = clear[3] = 180
        clear[-1] = 0.92
        poor[2] = poor[3] = 70
        poor[-1] = 0.86
        template = np.eye(128, dtype=np.float32)[:1]

        def face_at(sim):  # a feature with exactly this similarity to the template
            f = np.zeros(128, np.float32)
            f[0], f[1] = sim, np.sqrt(1 - sim * sim)
            return f

        judge = sebas_eyes.judge
        self.assertTrue(judge([(clear, face_at(0.48))], template, 120)["stranger"])   # the father
        self.assertTrue(judge([(clear, face_at(0.70))], template, 120)["me"])        # the master
        self.assertFalse(judge([(poor, face_at(0.40))], template, 120)["stranger"])  # turned away: unsure
        self.assertTrue(judge([(poor, face_at(0.50))], template, 120)["me"])
        both = judge([(clear, face_at(0.75)), (clear, face_at(0.2))], template, 120)
        self.assertTrue(both["me"])
        self.assertFalse(both["stranger"])  # you with a friend behind you: no alarm
        self.assertAlmostEqual(judge([(clear, face_at(0.48))], template, 120)["score"], 0.48, places=3)

    def test_a_spread_of_views_is_kept(self):
        same = [self.mine[0] + 0.01 * i for i in range(20)]
        views = sebas_eyes.pick_views(same + [self.mine[2]], keep=3)
        self.assertEqual(len(views), 3)
        self.assertGreater(sebas_eyes.similarity(self.mine[2], views), 0.99)  # the odd one out is kept


class Presence_(unittest.TestCase):
    def test_leaving_and_coming_back(self):
        p = Presence(0)
        self.assertEqual(p.feed(30, NOBODY, idle=100, interval=5), [])
        self.assertEqual(p.feed(61, NOBODY, idle=100, interval=5), ["left"])
        self.assertEqual(p.state, "away")
        self.assertEqual(p.feed(66, NOBODY, idle=100, interval=5), [])
        self.assertEqual(p.feed(300, ME, idle=0, interval=5), ["back"])
        self.assertEqual(p.left_at, 0)

    def test_looking_down_while_typing_is_not_leaving(self):
        p = Presence(0)
        for t in range(5, 300, 5):
            self.assertEqual(p.feed(t, NOBODY, idle=3, interval=5), [])
        self.assertEqual(p.state, "here")
        self.assertEqual(p.feed(380, NOBODY, idle=75, interval=5), ["left"])  # then a minute of nothing

    def test_darkness_concludes_nothing(self):
        p = Presence(0)
        for t in range(5, 300, 5):
            self.assertEqual(p.feed(t, DARK, idle=0, interval=5), [])
        self.assertEqual(p.state, "here")

    def test_a_stranger_twice_trips_the_sentinel_once(self):
        p = Presence(0)
        self.assertEqual(p.feed(5, STRANGER, idle=0, interval=5), [])
        self.assertEqual(p.feed(10, STRANGER, idle=0, interval=5), ["intrusion"])
        self.assertEqual(p.feed(15, STRANGER, idle=0, interval=5), [])  # one incident, not one per glance

    def test_one_odd_glance_does_not(self):
        p = Presence(0)
        p.feed(5, STRANGER, idle=0, interval=5)
        p.feed(10, ME, idle=0, interval=5)
        self.assertEqual(p.feed(15, STRANGER, idle=0, interval=5), [])

    def test_typing_while_away(self):
        p = Presence(0)
        p.feed(61, NOBODY, idle=100, interval=5)  # away
        self.assertEqual(p.feed(66, NOBODY, idle=2, interval=5), [])
        self.assertEqual(p.feed(71, NOBODY, idle=1, interval=5), ["intrusion"])

    def test_typing_while_here_is_just_you(self):
        p = Presence(0)
        for t in range(5, 200, 5):
            self.assertEqual(p.feed(t, NOBODY, idle=0, interval=5), [])  # typing: still here

    def test_typing_in_the_dark_is_not_an_alarm(self):
        p = Presence(0)
        p.feed(61, NOBODY, idle=100, interval=5)
        for t in (66, 71, 76):
            self.assertEqual(p.feed(t, DARK, idle=0, interval=5), [])


class FileFeed(unittest.TestCase):
    def test_lines_and_noise(self):
        home = Path.home()
        doc = str(home / "Documents" / "marks.xlsx")
        self.assertEqual(sebas_eyes.describe_file_event("deleted", doc), "🗑️ Deleted `~\\Documents\\marks.xlsx`"
                         if "\\" in doc else "🗑️ Deleted `~/Documents/marks.xlsx`")
        self.assertIn("Changed", sebas_eyes.describe_file_event("modified", doc))
        self.assertIn("Moved", sebas_eyes.describe_file_event("moved", doc, str(home / "Desktop" / "m.xlsx")))
        for noise in ("~$marks.xlsx", "x.tmp", "desktop.ini", "a.crdownload"):
            self.assertIsNone(sebas_eyes.describe_file_event("created", str(home / "Documents" / noise)), noise)
        self.assertIsNone(sebas_eyes.describe_file_event("modified", str(home / "Documents" / "repo" / ".git" / "index")))
        opened = str(sebas_eyes.recent_folder() / "Salary slip.pdf.lnk")
        self.assertEqual(sebas_eyes.describe_file_event("created", opened), "📂 Opened **Salary slip.pdf**")
        self.assertIsNone(sebas_eyes.describe_file_event("deleted", opened))


class Incidents(unittest.TestCase):
    def setUp(self):
        self.posts: list[tuple[str, list]] = []
        self.log = mock.patch.object(sebas_eyes, "log_event").start()
        self.addCleanup(mock.patch.stopall)

    def post(self, text, files):
        self.posts.append((text, files))
        return True

    def test_start_feed_and_end(self):
        frame = np.full((48, 64, 3), 120, np.uint8)
        incident = sebas_eyes.Incident(self.post, "A face I do not know is at the laptop.", frame)
        text, files = self.posts[0]
        self.assertIn("Someone is using your laptop", text)
        self.assertEqual(files[0][0], "webcam.jpg")
        self.assertTrue(files[0][1].startswith(b"\xff\xd8"))  # a JPEG, in memory
        incident.lines.put("🪟 chrome: Gmail - Inbox")
        incident.lines.put("✏️ Changed `~/Documents/a.txt`")
        incident.lines.put("✏️ Changed `~/Documents/a.txt`")
        incident._drain(set())
        self.assertEqual(self.posts[1][0].count("Changed"), 1)  # repeated file lines collapse
        self.assertIn("Gmail - Inbox", self.posts[1][0])
        incident.counts["windows"] = 1
        summary = incident.finish("you are back at the laptop")
        self.assertIn("1 window switches", summary)
        self.assertIn("Incident over", self.posts[-1][0])
        self.assertEqual([c.args[0] for c in self.log.call_args_list], ["start", "activity", "activity", "end"])

    def test_nothing_is_saved_to_disk(self):
        writes = []
        real_open = open

        def spy(path, mode="r", *a, **k):
            if any(m in mode for m in "wa"):
                writes.append(str(path))
            return real_open(path, mode, *a, **k)

        with mock.patch("builtins.open", spy):
            incident = sebas_eyes.Incident(self.post, "test", np.zeros((48, 64, 3), np.uint8))
            incident.finish("done")
        self.assertEqual([w for w in writes if w.lower().endswith((".jpg", ".png", ".jpeg"))], [])


class EyesAtWork(unittest.TestCase):
    def make(self, muted=False):
        self.said, self.mic, self.locks = [], {"muted": muted}, []
        with mock.patch.object(sebas_eyes, "load_template", return_value=np.ones((1, 128), np.float32)):
            eyes = sebas_eyes.Eyes(self.said.append, lambda on: self.mic.__setitem__("muted", on),
                                   lambda: self.mic["muted"], self.locks.append)
        eyes.presence = Presence(0)
        return eyes

    def test_away_mutes_holds_and_welcomes_back(self):
        eyes = self.make()
        self.assertFalse(eyes.hold("Your reminder: stretch."))  # here: said now
        eyes.presence.feed(61, NOBODY, idle=100, interval=5)
        eyes._on("left", None)
        self.assertTrue(self.mic["muted"])
        self.assertEqual(eyes.state, "AWAY")
        self.assertTrue(eyes.hold("Your reminder: stretch."))
        eyes.presence.left_at = 0
        with mock.patch.object(sebas_eyes.time, "monotonic", return_value=400):
            eyes.presence.feed(400, ME, idle=0, interval=5)
            eyes._on("back", None)
        self.assertFalse(self.mic["muted"])
        self.assertEqual(self.said, ["Welcome back, sir. While you were away: Your reminder: stretch."])

    def test_leaving_locks_and_coming_back_unlocks(self):
        eyes = self.make()
        eyes.presence.feed(61, NOBODY, idle=100, interval=5)
        eyes._on("left", None)
        self.assertTrue(eyes.locked)
        self.assertEqual(self.locks, [True])
        eyes.presence.feed(70, ME, idle=0, interval=5)
        eyes._on("back", None)
        self.assertFalse(eyes.locked)
        self.assertEqual(self.locks, [True, False])

    def test_a_stranger_locks_even_with_the_sentinel_off(self):
        eyes = self.make()
        eyes.presence.stranger_hits = 2
        with mock.patch.dict("os.environ", {"SEBAS_SENTINEL": "0"}):
            eyes._on("intrusion", None)
        self.assertTrue(eyes.locked)
        self.assertTrue(self.mic["muted"])
        self.assertEqual(self.locks, [True])
        self.assertTrue(eyes.hold("Your reminder: stretch."))  # not said to the stranger
        eyes.presence.intrusion = True
        self.assertEqual(eyes.presence.feed(20, ME, idle=0, interval=5), ["back"])
        eyes._on("back", None)
        self.assertFalse(eyes.locked)
        self.assertIn("Your reminder: stretch.", self.said[-1])

    def test_the_window_refuses_while_locked(self):
        import ui_app

        app = ui_app.SebasApp.__new__(ui_app.SebasApp)
        import queue
        app._requests, app.listener, app.voice = queue.Queue(), object(), True
        locked = mock.Mock(locked=True)
        with mock.patch.object(sebas_eyes, "EYES", locked), mock.patch.object(ui_app, "emit") as emit, \
                mock.patch("voice_pipeline.name_listener.set_muted") as set_muted, \
                mock.patch("voice_pipeline.name_listener.is_muted", return_value=True):
            app.submit("open my bank account")
            self.assertTrue(app._requests.empty())
            self.assertTrue(app.set_muted(False))  # stays muted
            set_muted.assert_not_called()
            self.assertFalse(app.push_to_talk())
        self.assertIn("only his master", emit.call_args_list[0].kwargs["text"])
        with mock.patch.object(sebas_eyes, "EYES", mock.Mock(locked=False)):
            app.submit("what time is it")
        self.assertEqual(app._requests.get_nowait(), "what time is it")

    def test_even_a_short_absence_is_greeted(self):
        eyes = self.make()
        eyes.presence.feed(61, NOBODY, idle=100, interval=5)
        eyes._on("left", None)
        eyes.presence.left_at = 0
        with mock.patch.object(sebas_eyes.time, "monotonic", return_value=70):
            eyes._on("back", None)
        self.assertEqual(self.said, ["Welcome back, sir."])

    def test_its_own_camera_use_is_not_another_program(self):
        import winreg

        entries = {r"\NonPackaged": ["C:#Users#me#anaconda3#python.exe"]}

        def enum(key, i):
            names = entries.get(key, [])
            if i < len(names):
                return names[i]
            raise OSError

        class Key:
            def __init__(self, path): self.path = path
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def open_key(parent, path):
            if isinstance(parent, Key):
                return Key(parent.path + "|" + path)
            if path.endswith("NonPackaged"):
                return Key(r"\NonPackaged")
            return Key("root")

        with mock.patch.object(winreg, "OpenKey", open_key), \
                mock.patch.object(winreg, "EnumKey", lambda k, i: enum(k.path, i)), \
                mock.patch.object(winreg, "QueryValueEx", lambda k, n: (0 if n == "LastUsedTimeStop" else 5, 4)), \
                mock.patch.object(sebas_eyes.sys, "_base_executable", r"C:\Users\me\anaconda3\python.exe", create=True):
            self.assertFalse(sebas_eyes.camera_busy())
            entries[r"\NonPackaged"].append("C:#Program Files#Zoom#zoom.exe")
            self.assertTrue(sebas_eyes.camera_busy())

    def test_a_mic_you_muted_stays_muted(self):
        eyes = self.make(muted=True)
        eyes._on("left", None)
        eyes._on("back", None)
        self.assertTrue(self.mic["muted"])

    def test_intrusion_then_its_me(self):
        eyes = self.make()
        posts = []
        with mock.patch.object(sebas_eyes, "post_to_sentinel", lambda t, f=None: posts.append(t) or True), \
                mock.patch.object(sebas_eyes.Incident, "start"), mock.patch.object(sebas_eyes, "log_event"):
            eyes.presence.stranger_hits = 2
            eyes._on("intrusion", np.zeros((48, 64, 3), np.uint8))
            self.assertEqual(eyes.state, "GUARD")
            self.assertIn("A face I do not know", posts[0])
            summary = eyes.its_me()
        self.assertIn("minute", summary)
        self.assertEqual(eyes.state, "ON")
        self.assertIn("the master says it was him", posts[-1])

    def test_without_a_face_nothing_is_watched(self):
        with mock.patch.object(sebas_eyes, "load_template", return_value=None):
            eyes = sebas_eyes.Eyes(lambda t: None)
        self.assertEqual(eyes.state, "LEARN")
        self.assertTrue(eyes._skip())
        self.assertFalse(eyes.away())

    def test_the_sentinel_can_be_switched_off(self):
        eyes = self.make()
        with mock.patch.dict("os.environ", {"SEBAS_SENTINEL": "0"}), \
                mock.patch.object(eyes, "begin_incident") as begin:
            eyes._on("intrusion", None)
        begin.assert_not_called()


def _clear_face(sim, axis=1):
    """A clear face whose feature has similarity ``sim`` to np.eye(128)[0] (and is near ``axis``)."""
    box = np.zeros(15)
    box[2] = box[3] = 180
    box[-1] = 0.93
    f = np.zeros(128, np.float32)
    f[0], f[axis] = sim, np.sqrt(1 - sim * sim)
    return box, f


class Questions(unittest.TestCase):
    """In #sentinel: who is this? shall I log them? And logged people seen again."""

    def setUp(self):
        self.posts = []
        self.saved_people, self.saved_me = {}, []
        patches = [
            mock.patch.object(sebas_eyes, "load_template", return_value=np.eye(128, dtype=np.float32)[:1]),
            mock.patch.object(sebas_eyes, "load_people", return_value={}),
            mock.patch.object(sebas_eyes, "save_people", lambda p: self.saved_people.update(p)),
            mock.patch.object(sebas_eyes, "save_template", lambda v: self.saved_me.append(v)),
            mock.patch.object(sebas_eyes, "post_to_sentinel", lambda t, f=None: self.posts.append(t) or True),
            mock.patch.object(sebas_eyes, "log_event"),
            mock.patch.object(sebas_eyes.Incident, "start"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        self.eyes = sebas_eyes.Eyes(lambda t: None)
        self.eyes.presence = Presence(0)

    def intrude(self, faces=()):
        self.eyes.presence.stranger_hits = 2
        self.eyes._on("intrusion", np.zeros((48, 64, 3), np.uint8))
        self.eyes.incident.add_faces(list(faces))
        return self.eyes.incident

    def test_both_questions_are_asked_and_dad_is_logged(self):
        dad = [_clear_face(0.3, axis=2)[1] + 0.01 * i for i in range(5)]
        self.intrude(dad)
        self.assertIn("Do you know who this is?", self.posts[0])
        self.assertIn("Shall I log **Dad**", self.eyes.answer("Dad"))
        self.assertIn("Logged **Dad**", self.eyes.answer("yes"))
        self.assertIn("Dad", self.saved_people)
        # next time Dad sits down: no alarm, one quiet line, still locked
        self.eyes.end_incident("test")
        verdict = sebas_eyes.judge([_clear_face(0.3, axis=2)], self.eyes.template, 120, self.eyes.people)
        self.assertEqual(verdict["known"], "Dad")
        self.assertFalse(verdict["stranger"])
        p = Presence(0)
        self.assertEqual(p.feed(5, verdict, idle=0, interval=5), ["known"])
        self.assertEqual(p.feed(10, verdict, idle=0, interval=5), [])  # no intrusion, no repeat

    def test_unknown_face_not_visible_logged_later(self):
        inc = self.intrude()  # keyboard in use, no face seen yet
        self.assertIn("this person", self.eyes.answer("no idea"))
        self.assertIn("as soon as I do", self.eyes.answer("yes"))
        self.assertEqual(self.saved_people, {})
        inc.add_faces([_clear_face(0.2, axis=3)[1] + 0.01 * i for i in range(4)])
        self.eyes._log_when_seen()
        self.assertTrue(any(n.startswith(sebas_eyes.UNKNOWN) for n in self.saved_people))
        self.assertIn("✅", self.posts[-1])

    def test_an_unknown_person_logged_still_raises_the_alarm(self):
        self.eyes.people = {f"{sebas_eyes.UNKNOWN} (25 Dec 14:10)": np.stack([_clear_face(0.2, axis=3)[1]])}
        verdict = sebas_eyes.judge([_clear_face(0.2, axis=3)], self.eyes.template, 120, self.eyes.people)
        self.assertTrue(verdict["stranger"])
        self.assertIsNone(verdict["known"])
        self.assertTrue(verdict["seen_before"].startswith(sebas_eyes.UNKNOWN))

    def test_me_in_a_mask_teaches_my_face(self):
        masked = [_clear_face(0.4, axis=4)[1] for _ in range(3)]
        self.intrude(masked)
        reply = self.eyes.answer("it's me")
        self.assertIn("added those views", reply)
        self.assertEqual(len(self.saved_me), 1)
        self.assertIsNone(self.eyes.incident)
        self.assertTrue(sebas_eyes.judge([_clear_face(0.4, axis=4)], self.eyes.template, 120)["me"])

    def test_not_logged_and_stop(self):
        self.intrude()
        self.eyes.answer("Rahul")
        self.assertIn("not logged", self.eyes.answer("no"))
        self.assertIn("Stopped", self.eyes.answer("stop"))
        self.assertIsNone(self.eyes.incident)
        self.assertIn("already ended", self.eyes.answer("stop"))


class Wiring(unittest.TestCase):
    def test_tools_and_discord(self):
        import custom_tools  # noqa: F401
        import sebas_discord
        from openjarvis.core.registry import ToolRegistry

        for name in ("look_through_webcam", "learn_my_face", "forget_my_face", "sentinel"):
            self.assertTrue(ToolRegistry.contains(name) if hasattr(ToolRegistry, "contains") else ToolRegistry.get(name), name)
        self.assertIn("sentinel", sebas_discord.CHANNELS)
        bridge = sebas_discord.DiscordBridge.__new__(sebas_discord.DiscordBridge)
        bridge.ready, bridge.channels = mock.Mock(is_set=lambda: False), {}
        self.assertFalse(bridge.send_files("sentinel", "x", [("a.jpg", b"1")]))
        self.assertFalse(sebas_eyes.post_to_sentinel("x"))  # no bot running: False, no error

    def test_away_counts_for_discord_and_nudges(self):
        import sebas_discord

        eyes = mock.Mock(away=lambda: True)
        with mock.patch.object(sebas_eyes, "EYES", eyes), mock.patch.object(sebas_discord, "idle_seconds", return_value=0):
            self.assertTrue(sebas_discord.DiscordBridge.user_away())
            self.assertTrue(sebas_eyes.away())

    def test_in_the_config_and_picker(self):
        import tomllib

        with open(ROOT / "configs" / "sebas" / "config.toml", "rb") as fh:
            cfg = tomllib.load(fh)
        for name in ("look_through_webcam", "learn_my_face", "sentinel"):
            self.assertIn(name, cfg["agent"]["tools"])
        import sebas_toolpick

        specs = [{"type": "function", "function": {"name": n, "description": "", "parameters": {}}}
                 for n in ("look_through_webcam", "sentinel", "media_control", "anime_airing")]
        self.assertIn("look_through_webcam", sebas_toolpick.pick("what's this I'm holding up to the camera", specs))
        self.assertIn("sentinel", sebas_toolpick.pick("it's me, stop the alarm", specs))


if __name__ == "__main__":
    unittest.main()
