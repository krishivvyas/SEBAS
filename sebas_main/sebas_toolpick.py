"""Send Gemini only the tools a request needs.

Every request used to carry all ~90 tool descriptions (~39,000 characters,
about 10,000 tokens) before the model read a word of it. Now each request gets

- a small core that is always useful (search, memory, "this", reminders, tasks,
  errands for multi-step jobs),
- the tools used in the last two requests (so "and the other one?" still works),
- the best keyword matches for the request: words from the tool's own name and
  description, plus a few synonyms below,

at most _LIMIT in all, and one more: ``more_tools``. If nothing it was given
fits, the model calls more_tools and the orchestrator sends the full list for the
rest of that request (src/openjarvis/agents/orchestrator.py). A missing tool
costs one extra round trip, never a wrong "I cannot do that".
"""

from __future__ import annotations

import collections
import re
import threading

_LIMIT = 16
CORE = ("web_search", "remember", "whats_in_front", "set_reminder", "add_task", "start_errand")
MORE_TOOLS = "more_tools"

# Words people use that the tool descriptions do not.
_SYNONYMS = {
    "media_control": "music song songs track play pause resume skip next previous playing",
    "spotify": "music song playlist artist album play",
    "set_volume": "volume louder quieter loud quiet mute unmute sound",
    "set_brightness": "brightness bright dim dimmer screen",
    "set_theme": "dark light mode theme",
    "run_shortcut": "wifi bluetooth airplane hotspot settings",
    "send_message": "email mail whatsapp message text tell telegram slack discord reply",
    "vercel_deployments": "deploy deployment deployments site website vercel live production",
    "github_activity": "github repo repos commit commits pull pr prs issue issues",
    "review_pr": "review pr pull request",
    "log_expense": "spent spend paid bought rupees cost expense",
    "expense_summary": "spent spend spending expenses money budget",
    "list_tasks": "agenda tasks todo todos deadlines plate",
    "complete_task": "done finished completed tick",
    "click_on": "click press tap button doubleclick",
    "point_at": "where show point find",
    "scroll_page": "scroll down up page",
    "press_keys": "press shortcut ctrl bold italic underline undo redo copy paste save tab",
    "type_text": "type write dictate",
    "arrange_windows": "window windows snap left right maximise maximize minimise minimize switch",
    "close_apps": "close quit exit",
    "look_at_screen": "screen see look showing",
    "whats_in_front": "this that selected selection error explain summarise summarize translate",
    "find_files": "file files find pdf document doc folder assignment",
    "open_file": "open file document pdf",
    "manage_files": "move rename zip folder copy",
    "delete_files": "delete remove bin trash",
    "get_weather": "weather rain temperature hot cold umbrella forecast",
    "open_app": "open launch start app",
    "open_website": "open website site youtube google",
    "browse": "amazon portal flipkart cheapest buy book sign signin login",
    "delegate_coding": "claude code fix refactor implement bug feature project",
    "watch_for": "tell when notify alert watch price download battery finishes",
    "add_routine": "every daily weekday routine morning evening",
    "start_pomodoro": "pomodoro focus study session",
    "quiz_me": "quiz test me questions",
    "review_flashcards": "flashcards cards revise revision",
    "add_exam": "exam exams test date",
    "log_water": "water drank glass hydrate",
    "wellbeing_settings": "break breaks stretch eyes reminders nudges",
    "anime_airing": "anime episode episodes airing",
    "screen_time": "screen time youtube limit hours spent",
    "my_day": "today did day summary",
    "morning_briefing": "briefing brief morning news",
    "system_status": "battery cpu memory ram disk status uptime",
    "lock_screen": "lock",
    "read_aloud": "read aloud",
    "start_recording": "record recording lecture",
    "search_my_stuff": "notes journal search my stuff remember did i",
    "look_through_webcam": "webcam camera holding hold showing look label plant wearing",
    "learn_my_face": "learn face recognise recognize webcam camera",
    "forget_my_face": "forget face delete webcam",
    "sentinel": "sentinel security alarm intruder me webcam camera pause guard incident",
}

_STOP = set("""a an the and or but if to of in on at for with from by about into over after before is are was
were be been being am do does did done have has had i me my mine you your yours he him his she her it its we
us our they them their this that these those what which who whom whose when where why how all any both each
few more most other some such no nor not only own same so than too very can will just should now please sebas
sir tell show give get make let want need would could may might shall must also up out off again then there here
one two three use uses using used asks ask user users program programs say says said like e g eg etc""".split())

_recent: collections.deque[set[str]] = collections.deque(maxlen=2)
_recent_lock = threading.Lock()
_turn: set[str] = set()


def _stem(word: str) -> str:
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z][a-z0-9]+", (text or "").lower()) if w not in _STOP}


_index: dict[str, tuple[set[str], set[str]]] = {}


def _ensure_index(specs: list[dict]) -> None:
    for spec in specs:
        fn = spec.get("function", spec)
        name = fn.get("name", "")
        if not name or name in _index:
            continue
        strong = _tokens(name.replace("_", " ")) | _tokens(_SYNONYMS.get(name, ""))
        _index[name] = (strong, _tokens(fn.get("description", "")) - strong)


def pick(text: str, specs: list[dict]) -> set[str]:
    """The names of the tools to send for ``text``, chosen from ``specs`` (OpenAI format)."""
    _ensure_index(specs)
    available = {s.get("function", s).get("name", "") for s in specs}
    words = _tokens(re.sub(r"\[[^\]]*\]", " ", text or ""))  # the [Now: ...] and [In front: ...] stamps are not the request
    chosen = [n for n in CORE if n in available]
    with _recent_lock:
        for names in _recent:
            chosen += [n for n in names if n in available and n not in chosen]
    scored = []
    for name in available:
        if name in chosen or name not in _index:
            continue
        strong, weak = _index[name]
        score = 3 * len(words & strong) + len(words & weak)
        if score:
            scored.append((score, name))
    for _, name in sorted(scored, key=lambda sn: (-sn[0], sn[1])):
        if len(chosen) >= _LIMIT:
            break
        chosen.append(name)
    return set(chosen)


def more_tools_spec() -> dict:
    return {"type": "function", "function": {
        "name": MORE_TOOLS,
        "description": ("You were given only the tools that looked relevant. If none of them can do what the "
                        "user asked, call this first (no arguments) to receive every tool Sebas has, then call "
                        "the right one. Never tell the user you cannot do something without calling this."),
        "parameters": {"type": "object", "properties": {}},
    }}


def note_used(name: str) -> None:
    """A tool ran in this request (from the brain's tool events)."""
    if name and name != MORE_TOOLS:
        _turn.add(name)


def end_request() -> None:
    """Remember this request's tools for the next two."""
    global _turn
    with _recent_lock:
        if _turn:
            _recent.append(set(_turn))
        _turn = set()
