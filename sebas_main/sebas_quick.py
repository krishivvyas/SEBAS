"""Quick answers: everyday questions answered on the laptop, with no Gemini call.

"What time is it?", "battery?", "volume to 40", "pause the music", "next song",
"what's on my agenda?", "how much did I spend today?" are answered in
milliseconds instead of seconds, and cost no quota. Only short, plain phrasings
match (see the patterns below); anything else, or anything with more to it
("what time is it in Tokyo?"), goes to Gemini as before.

Requests from Discord get only the answers that change nothing on the laptop:
actions from afar keep going through the brain and its remote-action check.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Callable

logger = logging.getLogger("sebas.quick")

_LEAD = re.compile(r"^(?:(?:hey|ok|okay|so)\s+)?(?:sebas[,\s]+)?(?:(?:please|kindly|can you|could you|would you|will you|tell me|show me)\s+)*")
_TAIL = re.compile(r"(?:\s+(?:please|sebas|now|for me|right now))+$")


def _plain(text: str) -> str:
    text = re.sub(r"^\(Written to you on Discord[^)]*\)\s*", "", text or "").lower().strip()
    text = re.sub(r"[?!.,]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = _LEAD.sub("", text)
    return _TAIL.sub("", text).strip()


# --------------------------------------------------------------------------- answers

def _time(_m) -> str:
    return datetime.now().strftime("It is %I:%M %p, sir.").replace(" 0", " ", 1)


def _date(_m) -> str:
    now = datetime.now()
    return f"It is {now.strftime('%A')}, the {now.day}{_suffix(now.day)} of {now.strftime('%B %Y')}, sir."


def _suffix(day: int) -> str:
    return "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _battery(_m) -> str:
    import psutil

    battery = psutil.sensors_battery()
    if battery is None:
        return "This machine reports no battery, sir; it must be on mains power."
    state = "and charging" if battery.power_plugged else "on battery"
    left = ""
    if not battery.power_plugged and battery.secsleft and battery.secsleft > 0:
        hours, minutes = divmod(int(battery.secsleft) // 60, 60)
        left = f", about {hours} hour{'s' if hours != 1 else ''} {minutes} minutes left" if hours else f", about {minutes} minutes left"
    return f"The battery is at {battery.percent:.0f} percent, {state}{left}, sir."


def _volume_report(_m) -> str:
    from custom_tools.laptop import get_volume

    level, muted = get_volume()
    return f"The volume is at {level} percent{', muted' if muted else ''}, sir."


def _volume_set(m) -> str:
    from custom_tools.laptop import SetVolumeTool

    level = max(0, min(int(m.group("n")), 100))
    SetVolumeTool().run(level=level)
    return f"Volume set to {level} percent, sir."


def _volume_step(m) -> str:
    from custom_tools.laptop import SetVolumeTool, get_volume

    level, _ = get_volume()
    level = max(0, min(level + (10 if m.group("way") == "up" else -10), 100))
    SetVolumeTool().run(level=level, mute=False)
    return f"Volume {m.group('way')} to {level} percent, sir."


def _mute(m) -> str:
    from custom_tools.laptop import SetVolumeTool

    SetVolumeTool().run(mute=m.group("how") == "mute")
    return "The sound is muted, sir." if m.group("how") == "mute" else "Sound restored, sir."


def _media(action: str) -> Callable:
    def run(_m) -> str:
        from custom_tools.media_system import MediaControlTool

        result = MediaControlTool().run(action=action)
        if action == "now_playing":
            return result.replace("Spotify is playing", "Spotify is playing").rstrip(".") + ", sir."
        said = {"play_pause": "Very good, sir.", "next": "The next track, sir.", "previous": "The previous track, sir."}[action]
        playing = result.split("Now playing", 1)
        return said + (f" Now playing{playing[1]}" if len(playing) == 2 else "")
    return run


def _agenda(_m) -> str:
    from custom_tools.household import describe_due, open_tasks

    tasks = open_tasks()
    if not tasks:
        return "Your agenda is clear, sir."
    shown = tasks[:5]
    items = "; ".join(f"{t['task']}, {describe_due(t.get('due'))}" for t in shown)
    more = f" And {len(tasks) - 5} more." if len(tasks) > 5 else ""
    return f"You have {len(tasks)} open task{'s' if len(tasks) != 1 else ''}, sir: {items}.{more}"


def _spent(m) -> str:
    from custom_tools.household import expense_totals

    period = {"today": "today", "this week": "week", "this month": "month", "this year": "year"}[m.group("when")]
    total, by_cat, count = expense_totals(period)
    when = m.group("when")
    if not count:
        return f"Nothing spent {when}, sir."
    top = max(by_cat.items(), key=lambda kv: kv[1]) if by_cat else None
    most = f", most of it on {top[0]}" if top and len(by_cat) > 1 else ""
    return f"₹{total:,.0f} {when} across {count} expense{'s' if count != 1 else ''}{most}, sir."


# (pattern, answer, changes something on the laptop)
_RULES: list[tuple[re.Pattern, Callable, bool]] = [(re.compile(p), f, acts) for p, f, acts in [
    (r"^(?:what(?:'s| is) the time|what time is it|the time|time|current time)$", _time, False),
    (r"^(?:what(?:'s| is) (?:the date|today(?:'s)? date|the date today)|what day is (?:it|today)|today's date|date)$", _date, False),
    (r"^(?:(?:what(?:'s| is) )?(?:my |the )?battery(?: level| status| percentage)?|how much battery(?: is left| do i have| left)?)$", _battery, False),
    (r"^(?:what(?:'s| is) the volume|(?:current )?volume level|volume)$", _volume_report, False),
    (r"^(?:set )?(?:the )?volume (?:to |at )?(?P<n>\d{1,3})(?: percent|%)?$", _volume_set, True),
    (r"^(?:turn (?:the )?volume|volume) (?P<way>up|down)$", _volume_step, True),
    (r"^(?P<how>mute|unmute)(?: the)?(?: volume| sound| speakers| audio)?$", _mute, True),
    (r"^(?:pause|play|resume|unpause)(?: the)?(?: music| song| spotify| track)?$", _media("play_pause"), True),
    (r"^(?:next|skip)(?: the)?(?: song| track)?$", _media("next"), True),
    (r"^(?:previous|go back a|last)(?: song| track)$|^previous$", _media("previous"), True),
    (r"^what(?:'s| is)(?: this)? (?:playing|song)(?: now)?$|^what song is this$", _media("now_playing"), False),
    (r"^(?:what(?:'s| is) on my (?:agenda|list|plate|to ?do list)(?: today)?|(?:read|show)(?: me)? my (?:agenda|tasks|to ?dos?)|what are my tasks|my agenda)$", _agenda, False),
    (r"^how much (?:have i|did i) spen[dt] (?P<when>today|this week|this month|this year)$", _spent, False),
]]


_LANGUAGE_WORDS = {
    "en": ("english", "angrezi", "angreji", "अंग्रेज़ी", "अंग्रेजी", "इंग्लिश", "ઇંગ્લિશ", "અંગ્રેજી"),
    "hi": ("hindi", "हिंदी", "हिन्दी", "હિન્દી", "હિંદી"),
    "gu": ("gujarati", "gujrati", "गुजराती", "ગુજરાતી"),
}
_SWITCH_WORDS = ("speak", "talk", "switch", "change", "reply", "answer", "respond", "language", "bolo", "baat",
                 "बोलो", "बोल", "बात", "भाषा", "बदलो", "स्पीक", "स्विच", "चेंज", "टॉक", "બોલો", "બોલ", "વાત", "ભાષા", "બદલો")
_NOT_A_SWITCH = ("translate", "meaning", "what is", "what's", "how do you say", "how to say", "अनुवाद", "અનુવાદ")


def language_switch(text: str) -> str | None:
    """"Speak Hindi", "switch to English", "हिंदी में बोलो", "ગુજરાતીમાં વાત કરો": the language
    he should listen and answer in from now on, or None. Only when asked: he never switches by himself."""
    plain = _plain(text)
    if not plain or len(plain.split()) > 9 or any(w in plain for w in _NOT_A_SWITCH):
        return None
    found = [lang for lang, words in _LANGUAGE_WORDS.items() if any(w in plain for w in words)]
    if len(found) != 1 or not any(w in plain for w in _SWITCH_WORDS):
        return None
    return found[0]


def _switch_language(lang: str) -> str:
    from voice_pipeline.ears import LANGUAGE_NAMES, LANGUAGE_NOTICES, chosen_language, set_language

    if chosen_language() == lang:
        return f"I am already speaking {LANGUAGE_NAMES[lang]}, sir."
    set_language(lang)
    logger.info("Language set to %s by the master", LANGUAGE_NAMES[lang])
    return LANGUAGE_NOTICES[lang]


def answer(text: str) -> str | None:
    """The quick answer to ``text``, or None when it is a job for Gemini."""
    remote = bool(re.match(r"^\(Written to you on Discord", text or ""))
    lang = language_switch(text)
    if lang is not None:
        return _switch_language(lang)
    plain = _plain(text)
    if not plain or len(plain) > 60:
        return None
    for pattern, reply, acts in _RULES:
        match = pattern.match(plain)
        if match is None:
            continue
        if acts and remote:
            return None
        try:
            result = reply(match)
        except Exception:
            logger.exception("Quick answer failed for %r; asking Gemini instead", plain)
            return None
        logger.info("Quick answer for %r (no Gemini)", plain)
        return result
    return None
