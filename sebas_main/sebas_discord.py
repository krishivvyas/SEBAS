"""Sebas on Discord: a private bot in your own server.

On first connection he sets the server up himself: a "Sebas" category, visible
only to you and the bot, with five channels:

    #sebas      talk to him (only your account is answered)
    #alerts     deadlines, reminders, system warnings
    #briefings  morning briefing, evening check-in, weekly recap
    #ledger     what changed: tasks, expenses, journal, memory
    #status     one message he keeps updated: battery, mind, agenda, spending
    #sentinel   someone else at the laptop while you are away: photo, then a live feed

and a private voice channel, "Sebas Voice". Voice notes sent in #sebas are
transcribed on the laptop and answered with text and a voice note; while the
master is in "Sebas Voice" he joins and speaks replies and alerts there
(sebas_discord_voice.py).

Laptop actions asked for from Discord (opening apps, locking, music, Wi-Fi...)
never run straight away: Sebas asks, and only your "yes" carries them out.

Needs DISCORD_BOT_TOKEN in .env. The master is the server's owner unless
DISCORD_USER_ID (a numeric user ID) says otherwise; DISCORD_GUILD_ID only if the
bot is in more than one server. Runs on its own thread next to the voice
loop or the interface.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Callable

from openjarvis.core.paths import get_data_dir

import custom_tools._base as tool_base
import sebas_events
from sebas_scheduler import idle_seconds

logger = logging.getLogger("sebas.discord")

ACTIVE = None  # the running DiscordBridge, once started
CATEGORY = "Sebas"
CHANNELS = {
    "sebas": "Speak with Sebas here. Only the master's messages are answered.",
    "alerts": "Deadlines, reminders and system warnings.",
    "briefings": "Morning briefings, evening check-ins and weekly recaps.",
    "ledger": "A record of what changed: tasks, expenses, journal and memory.",
    "status": "A live summary, updated every few minutes.",
    "commands": "Everything you can ask Sebas from Discord, by category (read-only).",
    "sentinel": "Security: who used the laptop while you were away, posted live (pictures are not kept on the laptop).",
}
LEDGER_TOOLS = {
    "add_task": "Agenda", "complete_task": "Agenda", "log_expense": "Accounts", "undo_expense": "Accounts",
    "journal_add": "Journal", "remember": "Memory", "forget": "Memory", "set_reminder": "Engagement",
}
HELP = (
    "**At your service, sir.** Write to me here as you would speak to me.\n"
    "- Ask anything: *how are my deployments?*, *what's on my agenda?*, *I spent 300 on books*\n"
    "- Laptop actions (opening apps, music, locking, Wi-Fi...) wait for your **yes** before I act.\n"
    "- Send a **voice note** and I answer with one; join **Sebas Voice** and I speak my replies there.\n"
    "- `!status` for a quick summary, `!help` for this note.\n"
    "Alerts arrive in #alerts, briefings in #briefings, changes in #ledger, and #status stays current.\n"
    "If someone else uses the laptop while you are away, #sentinel shows it live."
)
SLEEP_REFUSAL = (
    "I must respectfully decline, sir: sent to sleep from here, I could not be woken again "
    "until you are back at the laptop. Say 'Sebas, sleep' there, should you wish me to retire."
)
# The #commands guide, one Discord message per section (each under 2000 chars).
COMMAND_GUIDE = [
"""# Sebas · Commands
Write to me in **#sebas** in plain words, as you would speak to me; the examples below are suggestions, not fixed phrases. I answer only you.
Anything that acts on the laptop waits for your **yes** before I do it. This channel is updated automatically whenever my abilities change.""",

"""## Quick commands
`!status` · battery, which mind I'm using, today's agenda and spending
`!help` · a short reminder of how to use me
`yes` / `no` · confirm or cancel a laptop action I've asked about (lapses after 5 minutes)
`!join` / `!leave` · I join the voice channel you're in, or leave it""",

"""## Voice
**Voice notes:** hold the mic in **#sebas** and speak as you would at the laptop. I transcribe it on the laptop (it is never saved or sent anywhere else), show what I heard, and answer in writing and with a voice note of my own. A spoken *yes* confirms a laptop action just as a typed one does. Notes up to 3 minutes.
**Sebas Voice:** join that voice channel and I join you, speaking my replies and #alerts aloud; leave and I follow. Talk to me there by text or voice note in #sebas: I cannot listen in a call, since Discord encrypts every call end to end.""",

"""## Agenda & to-dos
*Add submit the DBMS assignment by Friday at 5 pm* · adds a task with a deadline
*What's on my agenda?* · open tasks, soonest first
*Mark the assignment as done* · completes it
*Cancel the dentist task* · removes it
*Mark everything as done* / *clear my agenda* · closes or removes every open task at once (copies of one task close together)
I warn you an hour before a deadline (in #alerts), and on the morning of date-only deadlines.""",

"""## Money (₹)
*I spent 240 on lunch* · logs an expense (food, transport, shopping, bills, books, games, entertainment, health, other)
*How much did I spend this week?* · today, week, month or year, by category
*Undo that last expense* · removes the most recent entry
Every entry is also noted in #ledger.""",

"""## Journal & memory
*Write in my journal: finished the UI today, quite pleased* · saves a journal entry
*What did I write this week?* · reads recent entries
*Remember that I prefer chai over coffee* · a fact I keep for every future conversation
*Forget that I prefer chai* · removes it
Each evening at 21:30 I ask how your day went; answer here and I'll save it. On Sundays I recap your week.""",

"""## Reminders
*Remind me in 20 minutes to stretch* · I announce it at the laptop and post it in #alerts
*What reminders are pending?* · lists them
(Reminders live while I'm running; they don't survive a restart.)""",

"""## Standing orders & watches
*Tell me when the Vercel deploy finishes* · *tell me when the checks on my PR pass* · *tell me when the workflow on krishivvyas/SEBAS finishes*
*Watch Elden Ring on Steam until it drops below 1500* (or *until it goes on sale*) · *tell me when <link> changes* · *tell me when <link> says "in stock"*
*Tell me when the download finishes* · *tell me when a PDF appears in Downloads* · *tell me when the battery is full* · *tell me when Blender closes* · *tell me when the render finishes*
*Every weekday at 9, open my workspace and read me my pull requests* · a routine I carry out at that time when you're at the laptop
*What are you watching for?* · *cancel the Steam watch* · *cancel the morning routine*
I tell you once (here in #alerts too) and then stop watching. Watches survive a restart and lapse on their own if nothing happens.""",

"""## Errands (asks for your **yes**)
*Prepare me for the DBMS exam on the 20th* · *wrap up for the day: log what I did, list tomorrow's tasks and tidy Downloads*
A request that needs several steps becomes one errand: I plan it, work through it in the background (a checklist shows on the laptop), and report in #alerts when it is done. A plan that deletes or closes anything waits for a second yes.
*How is the errand going?* · *stop the errand* · *save that as my evening wrap-up* · *run my evening wrap-up* · *what errands have I saved?*
Steps that need thought go to Gemini, or to the laptop's own model when the errand would use more than a quarter of today's remaining Gemini quota (slower, but free). *Do it on the local model* / *use Gemini for this* overrides that.""",

"""## Your day & search
*What did I do today?* · screen time, focus, tasks done, spending, and what I did for you (also in the evening check-in)
*How long was I on YouTube today?* · *my screen time this week* · *limit YouTube to an hour a day* (I mention it once when passed) · *remove the YouTube limit*
*Bedtime at midnight* · *no bedtime reminder* · at bedtime, at the laptop, I pause the music and say what tomorrow holds
*What did I note about normalisation?* · searches your lecture notes, Documents, journal and flashcards on the laptop
*Have Claude review my open PR in sebas* · a read-only review; I read out the main findings and save the rest (asks for your **yes** from here)""",

"""## Messages (each asks for your **yes**)
*Tell Rahul on WhatsApp I'll be ten minutes late* · *WhatsApp +91 98765 43210: the notes are in the drive*
*Email Professor Mehta that I'll submit the report on Monday* · *post "meeting moved to 6" in #general*
I write the message, show you who it is for and the exact words, and send only on your yes. Names come from `[contacts]` in `laptop.toml`; anyone else needs a full number or address.
WhatsApp goes through WhatsApp Desktop on the laptop (it must be unlocked); email through a Gmail window in your browser (needs the Sebas extension, else I leave the draft for you); Discord posts are made as me, in your own server only.""",

"""## Browser (asks for your **yes**)
*Go to the college portal and tell me if the exam timetable is out* · *find the cheapest RTX 5070 on Amazon India* · *open my Flipkart orders and tell me when the last one arrives*
I work in your own Edge, in a new tab, with your sign-ins (it needs the Sebas extension loaded once: edge://extensions → Developer mode → Load unpacked → `sebas_main/browser_extension`). Up to 15 actions or about 3 minutes; the answer arrives in #alerts.
I never type passwords, card numbers or one-time codes: at a sign-in page I stop and leave the tab for you. Anything that sends, posts, books or buys waits for a further yes.
*How is the browsing going?* · *stop browsing*""",

"""## Coding agent (asks for your **yes**)
*Have Claude fix the failing test in the sebas project* · *have Claude add a dark mode toggle to the portfolio*
I make a branch `sebas/<task>` in that project (it must be in `laptop.toml`, with nothing uncommitted), and Claude Code works there in the background: it may edit files and run the tests, lint and build, but never commits or pushes. I tell you when it finishes, with a short summary; you review the branch.
*How is Claude getting on?* · *what did Claude change?* · *stop Claude* · *discard Claude's changes* (asks first; cannot be undone)
If Claude Code is unavailable I pass the task to Antigravity's agent in the editor instead, where it follows its own approval settings.""",

"""## Information
*What's the weather?* · Gandhinagar, or ask about any city
*Give me my morning briefing* · time, weather, agenda (calendar after December)
*Who won the last F1 race?* · *what's the price of an RTX 5070 in India?* · I search the web and read the best page
*Anything new on GitHub?* · your open PRs, review requests and notifications
*How is my laptop doing?* · battery, CPU, memory, disk, uptime
*Any sales on my Steam wishlist?* · *Any new light novels on Bookswagon?*
*How are my Vercel deployments?* · *How are my AWS servers?* (once those keys are added)""",

"""## Laptop control (each asks for your **yes**)
**Music:** *pause the music* · *next song* · *previous song* · *what's playing?* · *resume Spotify* · *search Spotify for lo-fi beats*
**Apps & sites:** *open YouTube* · *open notepad* · *open my workspace* (editor, Claude, Gemini and your music) · *run my inbox routine*
**Settings:** *set the volume to 30* · *mute* · *turn Wi-Fi off* · *turn Bluetooth on* · *brightness 60* · *switch to light mode* · *lock the screen*
Only apps, sites and folders listed in `laptop.toml` can be opened. Turning Wi-Fi off from here would cut me off from Discord.""",

"""## Screen, clipboard & files (each asks for your **yes**)
*What's this error on my screen?* · a screenshot, read by Gemini (only when you ask)
*Summarise what I copied* · *translate my clipboard into Hindi* · *explain the code I copied*
*Put that on my clipboard* · copies my answer so you can paste it
*Tidy my Downloads* · I show the plan first and move nothing until you agree · *undo the tidy*""",

"""## Files & the desk (each asks for your **yes**)
*Find my DBMS assignment* · *open it* · searches Downloads, Desktop, Documents, Pictures, Videos and Music by name
*Move the PDFs from Downloads to Documents/College* · *rename it to report* · *make a folder called Sem 5 in Documents* · *zip the College folder* · *undo that*
*Delete the installers in Downloads* · goes to the Recycle Bin
Nothing is overwritten, programs are never opened, and code projects (any git repository) are left alone.
*Type this: ...* · *put Chrome on the left and Code on the right* · *minimise everything* · *switch to Spotify* · *close Chrome* · *close everything except Spotify* · *press Ctrl+S*""",

"""## Reading & notes (at the laptop)
*Read this article aloud: <link>* · *read my clipboard aloud* · *read the PDF at C:/Users/krish/Downloads/notes.pdf* · *stop reading*
*Start recording the DBMS lecture* · *stop recording* · I transcribe it on the laptop and save a summary, key points and action items to Documents › Sebas Notes, then tell you it's ready""",

"""## Anime, manga & light novels (AniList)
*What anime airs today?* · from your watching and planning list, in Indian time · *what's popular this week?*
*What am I watching?* · *what's on my plan-to-watch?* · *which light novels am I reading?*
*I finished episode 7 of Frieren* · *rate it 9* · *mark Dandadan as completed* · updates AniList
*Anything new on my list?* · new episodes, chapters and volumes since the last check (I also check every 30 minutes and post news in #alerts)
*Suggest something short and funny for tonight* · recommendations from what you've rated highly""",

"""## Study mode
*Start a pomodoro on DBMS* · *50-minute blocks with 10-minute breaks* · *stop the pomodoro* · *how long have I studied today?*
While you focus I hold non-urgent alerts and briefings until the break (deadlines, meetings and battery warnings still come through).
*Make flashcards for DBMS* · from your notes in Documents › Sebas Notes (or *from C:/path/notes.pdf*); made once with Gemini, then reviewed offline
*Review my DBMS flashcards* · *quiz me on DBMS* · open on the laptop's interface (spaced repetition: Again / Good / Easy)
*My DBMS exam is on 20 November* · *what exams do I have?* · countdown on the interface and in the briefing, with a word a week, three days and a day before""",

"""## Wellbeing (at the laptop)
I keep an eye on you while you work: a nudge to stretch after about an hour without a break, a glass of water every 90 minutes, and a quiet on-screen 20-20-20 cue for your eyes every 20 minutes. Never while you're away, focusing, gaming or watching something full screen.
*I drank water* · *how long have I been working?* · *pause the reminders for an hour* · *stop the eye reminders* · *remind me to stretch every 45 minutes*""",

"""## Your calls (at the laptop)
Answer a WhatsApp, Instagram, Meet or phone call on the laptop, then say *Sebas, take this call* and I ask: *Krishiv or Hermit, sir?* (or say *take this call as Hermit*, press **Ctrl+Alt+C**, or use **Calls** on the interface). Then I speak to the caller as your assistant: your message, a message from them, simple questions about when you're free. *Tell them I'll call back at 6* passes one message on; *captions on* shows what they say while you talk; *step back* returns the call to you. For callers to hear me, install VB-Cable once and pick *CABLE Output* as the call's microphone; *test call audio* checks it.
I never pretend to be you, agree to nothing on your behalf, and share nothing private. Nothing is recorded; a short summary of each call I handle arrives in #alerts.""",

"""## The Games Room (at the laptop)
*Sebas, let's play tic-tac-toe* · *pong* · *rock paper scissors* · *play a memory game* · *play anime trivia* · *connect four* · *hangman* · *play snake* · *I'm bored*
Or press **Games** on the interface. The games are built in and need no AI or quota; my commentary is my own, with the odd anime reference.
Tic-tac-toe and Connect Four have two levels: *Butler* (beatable) and *Nazarick* (I have not lost a game of either in testing). Anime hangman hides titles and characters behind a dimming lantern; Snake keeps your high score.""",

"""## Hidden extras
A butler keeps a few secrets. A hint or two, sir:
*a certain Supreme One's guild name* · *the words of a mad scientist* · *ask whether I am merely a butler* · *ask after my power level* · *a certain red-eyed technique*
At the laptop the interface reacts as well; here you have my word for it. The interface also hides a classic cheat code, and the ambient effects change with the seasons.""",

"""## Channels
**#sebas** · talk to me
**#alerts** · deadlines, reminders, battery, memory and disk warnings
**#briefings** · morning briefings, evening check-ins, weekly recaps
**#ledger** · every task, expense, journal entry and memory I record
**#status** · a live summary, refreshed every 5 minutes
**#commands** · this guide
**Sebas Voice** · join and I speak my replies and alerts there

## Not from Discord
Sending me to sleep (*Sebas, sleep*), the games, the wake word and taking your calls work only at the laptop.""",
]

VOICE_CHANNEL = "Sebas Voice"
PERMISSION_NOTE = (
    "*For my voice, sir, I need three more permissions: **Attach Files** (voice notes), **Connect** and "
    "**Speak** (the voice channel). Server Settings → Roles → Sebas, switch them on, and restart me.*"
)
VC_GREETING ="At your service, sir. Speak to me in writing or by voice note in the sebas channel, and I shall answer here."

_STATUS_SECONDS = 300
_CONFIRM_SECONDS = 300
_AWAY_SECONDS = 600


def discord_configured() -> bool:
    return bool(os.environ.get("DISCORD_BOT_TOKEN", "").strip())


def _configured_owner() -> int | None:
    value = os.environ.get("DISCORD_USER_ID", "").strip()
    return int(value) if value.isdigit() else None  # a username is not an ID


def _split(text: str, limit: int = 1900) -> list[str]:
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut]); text = text[cut:].lstrip()
    return parts + ([text] if text else [])


def _voice_note(message):
    """The message's voice note (or other audio attachment), if it has one."""
    for attachment in message.attachments:
        if attachment.is_voice_message() or (attachment.content_type or "").startswith("audio/"):
            return attachment
    return None


def status_text(brain) -> str:
    import psutil

    from custom_tools.household import describe_due, expense_totals, open_tasks

    battery = psutil.sensors_battery()
    tasks = open_tasks()
    lines = [
        f"**Status** · updated {datetime.now().strftime('%I:%M %p')}",
        f"Mind: {brain.short_description if brain and brain.current else 'starting'}",
        f"Battery: {battery.percent:.0f}% ({'charging' if battery.power_plugged else 'on battery'})" if battery else "Battery: mains",
        f"CPU {psutil.cpu_percent(interval=None):.0f}% · memory {psutil.virtual_memory().percent:.0f}%",
        f"At the laptop: {'yes' if idle_seconds() < _AWAY_SECONDS else 'away'}",
        f"Spent today ₹{expense_totals('today')[0]:,.0f} · this month ₹{expense_totals('month')[0]:,.0f}",
        f"Agenda: {len(tasks)} open" + (f" · next: {tasks[0]['task']} ({describe_due(tasks[0].get('due'))})" if tasks else ""),
    ]
    return "\n".join(lines)


class DiscordBridge:
    """Connects one brain to one private Discord server."""

    def __init__(self, brain, is_sleep: Callable[[str], bool]) -> None:
        self.brain = brain
        self._is_sleep = is_sleep
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client = None
        self.channels: dict[str, Any] = {}
        self.ready = threading.Event()
        self.owner_id: int | None = _configured_owner()  # else the server owner, once connected
        self._pending: dict[str, Any] | None = None  # action awaiting the master's yes
        self._state_path = get_data_dir() / "sebas" / "discord.json"
        from sebas_discord_voice import VoiceKit

        self.voice = VoiceKit()       # Whisper and Kokoro for voice notes and the voice channel
        self.voice_channel = None     # "Sebas Voice": he joins when the master does
        self._vc = None               # the live voice connection, if any
        self._play_lock: asyncio.Lock | None = None

    def attach_voice(self, ears=None, mouth=None) -> None:
        """Share the laptop's speech models, so they are not loaded twice."""
        self.voice.attach(ears, mouth)

    # --- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        global ACTIVE
        ACTIVE = self  # so tools can post through the running bot (custom_tools/messages.py)
        threading.Thread(target=self._run, name="sebas-discord", daemon=True).start()
        tool_base.confirm_remote = self._request_confirmation
        sebas_events.add_listener(self._on_event)
        # Reminders: always post to #alerts; speak them only if someone is at the laptop.
        from custom_tools import laptop

        speak = laptop._announce

        def announce(text: str) -> None:
            if not (self.alert(text) and self.user_away()):
                speak(text)

        laptop.set_announcer(announce)

    def _run(self) -> None:
        import discord

        intents = discord.Intents.default()
        intents.message_content = True  # also switch this on in the Developer Portal
        self.client = client = discord.Client(intents=intents)
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        @client.event
        async def on_ready() -> None:
            try:
                await self._prepare_server()
                self.ready.set()
                logger.info("Discord ready in %s", self.channels["sebas"].guild.name)
                self.loop.create_task(self._status_loop())
            except Exception:
                logger.exception("Could not prepare the Discord server")

        @client.event
        async def on_message(message) -> None:
            await self._on_message(message)

        @client.event
        async def on_voice_state_update(member, before, after) -> None:
            await self._follow_master(member, before, after)

        try:
            self.loop.run_until_complete(client.start(os.environ["DISCORD_BOT_TOKEN"].strip()))
        except Exception as exc:
            logger.error("Discord stopped: %s", exc)
            sebas_events.emit("notice", text=f"Discord is unavailable: {exc}")

    # --- server setup --------------------------------------------------------
    async def _prepare_server(self) -> None:
        import discord

        client = self.client
        wanted = os.environ.get("DISCORD_GUILD_ID", "").strip()
        guilds = [g for g in client.guilds if not wanted or str(g.id) == wanted]
        if len(guilds) != 1:
            raise RuntimeError(
                f"The bot is in {len(client.guilds)} servers; invite it to exactly one, or set DISCORD_GUILD_ID."
            )
        guild = guilds[0]
        if self.owner_id is None:
            self.owner_id = guild.owner_id  # the person who created the server
        owner = await guild.fetch_member(self.owner_id)
        logger.info("Serving %s (%s) in %s", owner.name, self.owner_id, guild.name)
        state = self._load_state()
        private = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            # Only permissions the bot itself holds: Discord refuses to let it
            # grant any it lacks (403 Missing Permissions).
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                  embed_links=True, pin_messages=True),
            discord.Object(id=self.owner_id, type=discord.Member): discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True),
        }
        category = guild.get_channel(state.get("category", 0)) or discord.utils.get(guild.categories, name=CATEGORY)
        if category is None:
            category = await guild.create_category(CATEGORY, overwrites=private, reason="Sebas setting up his quarters")
        for name, topic in CHANNELS.items():
            channel = (guild.get_channel(state.get(name, 0)) or discord.utils.get(category.text_channels, name=name)
                       or discord.utils.get(guild.text_channels, name=name))
            access = private
            if name == "commands":  # read-only for the master: the guide is Sebas's to keep
                access = {**private, discord.Object(id=self.owner_id, type=discord.Member): discord.PermissionOverwrite(
                    view_channel=True, send_messages=False, read_message_history=True)}
            if channel is not None and channel.category_id != category.id:
                # a channel the user made already (e.g. #sebas): adopt it, made private
                await channel.edit(category=category, overwrites=access, topic=topic, reason="Sebas setting up his quarters")
            if channel is None:
                channel = await guild.create_text_channel(name, category=category, topic=topic, overwrites=access,
                                                          reason="Sebas setting up his quarters")
            self.channels[name] = channel
        await self._prepare_voice_channel(guild, category, state)
        if not state.get("help_pinned"):
            note = await self.channels["sebas"].send(HELP)
            try:
                await note.pin()
            except discord.HTTPException:
                logger.warning("Could not pin the help note (Pin Messages permission)")
            state["help_pinned"] = note.id
        await self._publish_guide(state)
        state.update({"guild": guild.id, "category": category.id, **{k: c.id for k, c in self.channels.items()}})
        if self.voice_channel is not None:
            state["voice"] = self.voice_channel.id
        self._save_state(state)

    async def _prepare_voice_channel(self, guild, category, state: dict) -> None:
        """A private voice channel, "Sebas Voice": only the master and the bot."""
        import discord

        channel = guild.get_channel(state.get("voice", 0)) or discord.utils.get(category.voice_channels, name=VOICE_CHANNEL)
        if channel is None:
            try:
                channel = await guild.create_voice_channel(VOICE_CHANNEL, category=category, overwrites={
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
                    discord.Object(id=self.owner_id, type=discord.Member): discord.PermissionOverwrite(
                        view_channel=True, connect=True, speak=True),
                }, reason="Sebas setting up his quarters")
            except discord.HTTPException as exc:
                # The bot was invited without Connect/Speak/Manage Channels: text still works.
                logger.warning("Could not create the voice channel (%s); voice notes still work", exc)
                await self.channels["sebas"].send(PERMISSION_NOTE)
                return
        self.voice_channel = channel

    # --- the voice channel -----------------------------------------------------
    async def _follow_master(self, member, before, after) -> None:
        """Join "Sebas Voice" when the master does; leave when the master leaves it."""
        if member.id != self.owner_id or self.voice_channel is None:
            return
        if after.channel is not None and after.channel.id == self.voice_channel.id:
            await self._join(after.channel)
        elif self._vc is not None and (after.channel is None or after.channel.id != self._vc.channel.id):
            await self._leave()

    async def _join(self, channel) -> str:
        import discord

        if self._vc is not None and self._vc.is_connected():
            if self._vc.channel.id == channel.id:
                return "I am already with you, sir."
            await self._vc.move_to(channel)
        else:
            try:
                self._vc = await channel.connect(self_deaf=True)  # he cannot listen there: say so honestly
            except (discord.ClientException, discord.HTTPException, RuntimeError, asyncio.TimeoutError) as exc:
                logger.warning("Could not join %s: %s", channel.name, exc)
                return f"I could not join {channel.name}, sir ({type(exc).__name__})."
        logger.info("Joined voice channel %s", channel.name)
        self.loop.create_task(self._speak_in_channel(VC_GREETING))
        return f"Joined {channel.name}, sir."

    async def _leave(self) -> str:
        vc, self._vc = self._vc, None
        if vc is None or not vc.is_connected():
            return "I am not in a voice channel, sir."
        await vc.disconnect()
        logger.info("Left the voice channel")
        return "I have left the voice channel, sir."

    def in_voice_channel(self) -> bool:
        return self._vc is not None and self._vc.is_connected()

    async def _speak_in_channel(self, text: str) -> None:
        """Say ``text`` in the voice channel; one utterance at a time, in order."""
        import discord

        from sebas_discord_voice import discord_pcm

        if not self.in_voice_channel():
            return
        try:
            audio, rate = await self._in_thread(self.voice.render, text)
        except Exception:
            logger.exception("Could not voice a reply for the voice channel")
            return
        if self._play_lock is None:
            self._play_lock = asyncio.Lock()
        async with self._play_lock:
            vc = self._vc
            if vc is None or not vc.is_connected() or audio.size == 0:
                return
            done = self.loop.create_future()

            def finished(error) -> None:
                self.loop.call_soon_threadsafe(lambda: done.done() or done.set_result(error))

            vc.play(discord.PCMAudio(io.BytesIO(discord_pcm(audio, rate))), after=finished)
            error = await done
            if error:
                logger.warning("Voice playback failed: %s", error)

    def say_in_voice(self, text: str) -> bool:
        """From any thread: speak in the voice channel if Sebas is in one."""
        if not self.ready.is_set() or not self.in_voice_channel():
            return False
        asyncio.run_coroutine_threadsafe(self._speak_in_channel(text), self.loop)
        return True

    async def _publish_guide(self, state: dict) -> None:
        """Post the #commands guide; replace it whenever its text changes."""
        import hashlib

        import discord

        digest = hashlib.sha256("|".join(COMMAND_GUIDE).encode()).hexdigest()[:16]
        if state.get("guide_hash") == digest:
            return
        channel = self.channels["commands"]
        for message_id in state.get("guide_messages", []):
            try:
                await (await channel.fetch_message(message_id)).delete()
            except discord.HTTPException:
                pass
        ids = [(await channel.send(section)).id for section in COMMAND_GUIDE]
        state.update(guide_hash=digest, guide_messages=ids)

    def _load_state(self) -> dict:
        try:
            return json.loads(self._state_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_state(self, state: dict) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(state, indent=1), "utf-8")

    # --- messages from the master ----------------------------------------------
    async def _on_message(self, message) -> None:
        if message.author.bot or self.owner_id is None or message.author.id != self.owner_id:
            return
        sentinel = self.channels.get("sentinel")
        if sentinel is not None and message.channel.id == sentinel.id and message.content.strip():
            import sebas_eyes  # "who is this?" / "shall I log them?" answers

            reply = await asyncio.get_running_loop().run_in_executor(None, sebas_eyes.answer_sentinel, message.content)
            await message.reply(reply, mention_author=False)
            return
        if self.channels.get("sebas") is None or message.channel.id != self.channels["sebas"].id:
            return
        text = message.content.strip()
        note = _voice_note(message)
        spoken = False
        if not text and note is not None:
            text = await self._hear(message, note)
            spoken = True
        if not text:
            return
        reply = await self._reply_to(message, text)
        if reply is None:  # already answered (a confirmation)
            return
        for i, part in enumerate(_split(reply or "…")):
            await (message.reply(part, mention_author=False) if i == 0 else message.channel.send(part))
        if self.in_voice_channel():
            await self._speak_in_channel(reply)
        elif spoken:  # a voice note is answered with one
            await self._send_voice_note(message, reply)

    async def _reply_to(self, message, text: str) -> str | None:
        low = text.lower().strip().rstrip(".!")
        if low in ("!help", "help"):
            return HELP
        if low == "!status":
            return await self._in_thread(status_text, self.brain)
        if low in ("!join", "join voice", "join me", "join the voice channel", "join the call"):
            return await self._join_master()
        if low in ("!leave", "leave voice", "leave the voice channel", "leave the call"):
            return await self._leave()
        if self._pending and low in ("yes", "y", "yes please", "confirm", "do it", "go ahead", "no", "n", "cancel", "never mind"):
            await self._answer_confirmation(message, low)
            return None
        if self._is_sleep(text):
            return SLEEP_REFUSAL
        import sebas_calls

        if sebas_calls.check(text) is not None:
            return ("*Calls are taken at the laptop, sir: answer it there, then say \"Sebas, take this call\" "
                    "or press Ctrl+Alt+C. I shall post a summary in #alerts afterwards.*")
        import sebas_eggs

        egg = sebas_eggs.check(text)
        if egg is not None:  # the line only; the visual effect shows on the laptop's interface
            sebas_eggs.trigger(egg)
            return f"*{egg.line}*"
        import sebas_games

        if sebas_games.check(text) is not None:  # no quota spent on "let's play pong"
            return ("*The Games Room is at the laptop, sir. Say \"Sebas, let's play\" "
                    "or press Games on the interface, and I shall be ready.*")
        async with message.channel.typing():
            return await self._in_thread(self._ask_remote, text)

    async def _hear(self, message, note) -> str:
        """Transcribe a voice note on the laptop; show what was heard."""
        from sebas_discord_voice import MAX_NOTE_BYTES, MAX_NOTE_SECONDS, NoteTooLong

        if note.size > MAX_NOTE_BYTES:
            await message.reply(f"That note is rather long for me, sir; under {MAX_NOTE_SECONDS // 60} minutes, if you would.",
                                mention_author=False)
            return ""
        try:
            async with message.channel.typing():
                heard = await self._in_thread(self.voice.transcribe, await note.read())
        except NoteTooLong:
            await message.reply(f"That note is rather long for me, sir; under {MAX_NOTE_SECONDS // 60} minutes, if you would.",
                                mention_author=False)
            return ""
        except Exception:
            logger.exception("Could not transcribe a voice note")
            await message.reply("I could not make out that note, sir; the details are in the laptop's log.",
                                mention_author=False)
            return ""
        if not heard:
            await message.reply("I heard no words in that note, sir.", mention_author=False)
            return ""
        logger.info("Voice note heard (%.0f s)", note.duration or 0)  # what was said is not logged
        await message.reply(f"🎙️ *{heard}*", mention_author=False)
        return heard

    async def _send_voice_note(self, message, reply: str) -> None:
        import discord

        from sebas_discord_voice import voice_note

        try:
            audio, rate = await self._in_thread(self.voice.render, reply)
            if audio.size == 0:
                return
            data = await self._in_thread(voice_note, audio, rate)
            await message.channel.send(file=discord.File(io.BytesIO(data), filename="sebas.ogg"))
        except discord.Forbidden:
            await message.channel.send(PERMISSION_NOTE)
        except Exception:
            logger.exception("Could not send a voice note")

    async def _join_master(self) -> str:
        """!join: the voice channel the master is in, else "Sebas Voice" to wait there."""
        guild = self.channels["sebas"].guild
        member = guild.get_member(self.owner_id)
        where = member.voice.channel if member is not None and member.voice and member.voice.channel else self.voice_channel
        if where is None:
            return "There is no voice channel I may join, sir. Join one first, and ask me again."
        return await self._join(where)

    def _ask_remote(self, text: str) -> str:
        """Ask the brain with the laptop-action gate closed."""
        with self.brain._lock:
            tool_base.REMOTE_REQUEST = True
            try:
                return self.brain.ask(f"(Written to you on Discord, away from the laptop.) {text}")
            except Exception:
                logger.exception("Discord request failed")
                return "I regret that the request could not be completed, sir. The details are in the laptop's console."
            finally:
                tool_base.REMOTE_REQUEST = False

    async def _in_thread(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(None, fn, *args)

    # --- confirmations -------------------------------------------------------
    def _request_confirmation(self, tool: str, params: dict[str, Any], description: str) -> str:
        """Called by a laptop-acting tool during a Discord request (tool thread)."""
        action = tool.replace("_", " ")
        detail = ", ".join(f"{k} {v}" for k, v in params.items()) or "no details"
        self._pending = {"tool": tool, "params": params, "asked": time.monotonic()}
        self.send("sebas", f"Shall I **{action}** ({detail}) on the laptop, sir? Reply **yes** to proceed or **no** to cancel.")
        return (
            "This action needs the master's confirmation because it was requested remotely. "
            "A confirmation question has been posted; tell him briefly that you await his yes. Do not claim it is done."
        )

    async def _answer_confirmation(self, message, answer: str) -> None:
        pending, self._pending = self._pending, None
        if time.monotonic() - pending["asked"] > _CONFIRM_SECONDS:
            await message.reply("That request has lapsed, sir; please ask again.", mention_author=False)
            return
        if answer.startswith("n") or answer in ("cancel", "never mind"):
            await message.reply("Very good, sir. I have left it be.", mention_author=False)
            return
        from openjarvis.core.registry import ToolRegistry

        result = await self._in_thread(lambda: ToolRegistry.create(pending["tool"]).run_now(**pending["params"]))
        prefix = "Done, sir." if result.success else "I regret that it could not be done, sir:"
        await message.reply(f"{prefix} {result.content}", mention_author=False)

    # --- sending from other threads ------------------------------------------
    def send(self, channel: str, text: str) -> bool:
        if not self.ready.is_set() or channel not in self.channels:
            return False

        async def post() -> None:
            for part in _split(text):
                await self.channels[channel].send(part)

        asyncio.run_coroutine_threadsafe(post(), self.loop)
        return True

    def send_files(self, channel: str, text: str, files: list[tuple[str, bytes]]) -> bool:
        """Text with pictures, straight from memory: nothing is written to disk."""
        import discord

        if not self.ready.is_set() or channel not in self.channels:
            return False

        async def post() -> None:
            attached = [discord.File(io.BytesIO(data), filename=name) for name, data in files if data]
            await self.channels[channel].send(text[:1900], files=attached or None)

        asyncio.run_coroutine_threadsafe(post(), self.loop)
        return True

    def post_to(self, channel_name: str, text: str) -> str:
        """Post, as the bot, to any text channel of the master's own server, by name
        (custom_tools/messages.py). Returns the channel's name; raises ValueError
        with a plain reason if it cannot."""
        import discord

        if not self.ready.is_set():
            raise ValueError("Discord is not connected.")
        guild = self.channels["sebas"].guild
        wanted = channel_name.strip().lstrip("#").lower().replace(" ", "-")
        channel = discord.utils.get(guild.text_channels, name=wanted)
        if channel is None:
            names = ", ".join(c.name for c in guild.text_channels[:25])
            raise ValueError(f"There is no channel #{wanted} in {guild.name}. Channels: {names}.")

        async def post() -> None:
            for part in _split(text):
                await channel.send(part)

        try:
            asyncio.run_coroutine_threadsafe(post(), self.loop).result(timeout=20)
        except Exception as exc:  # usually: the bot may not write in that channel
            raise ValueError(f"Discord would not post in #{channel.name} ({type(exc).__name__}); "
                             "the Sebas bot may lack permission to write there.") from exc
        return channel.name

    def converse_remote(self, prompt: str, title: str) -> None:
        """A scheduled prompt held on Discord while the user is away."""
        reply = self.brain.ask(prompt)
        self.briefing(title, reply)
        self.send("sebas", reply)  # so the answer can be given right here

    def alert(self, text: str) -> bool:
        self.say_in_voice(text)
        return self.send("alerts", text)

    def briefing(self, title: str, text: str) -> bool:
        return self.send("briefings", f"**{title}** · {datetime.now().strftime('%a %d %b, %I:%M %p')}\n{text}")

    @staticmethod
    def user_away() -> bool:
        import sebas_eyes

        return sebas_eyes.away() or idle_seconds() >= _AWAY_SECONDS

    # --- the ledger and the live status --------------------------------------
    def _on_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "call_summary" and data.get("text"):
            self.send("alerts", f"**Call** · {datetime.now().strftime('%I:%M %p')}\n{data['text']}")
            return
        if kind == "tool" and data.get("phase") == "end" and data.get("success") and data.get("tool") in LEDGER_TOOLS:
            result = (data.get("result") or "").strip()
            if result and "confirmation" not in result:
                self.send("ledger", f"**{LEDGER_TOOLS[data['tool']]}** · {result}")

    async def _status_loop(self) -> None:
        import discord

        state = self._load_state()
        message = None
        if state.get("status_message"):
            try:
                message = await self.channels["status"].fetch_message(state["status_message"])
            except discord.HTTPException:
                message = None
        while not self.client.is_closed():
            try:
                text = await self._in_thread(status_text, self.brain)
                if message is None:
                    message = await self.channels["status"].send(text)
                    state = self._load_state(); state["status_message"] = message.id; self._save_state(state)
                else:
                    await message.edit(content=text)
            except Exception:
                logger.exception("Status update failed")
            await asyncio.sleep(_STATUS_SECONDS)
