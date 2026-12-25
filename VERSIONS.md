# Sebas: Versions

Every version of Sebas, newest first. **v1.N.0** adds features; **v1.N.x** is documentation, fixes and small changes. Full details are in the [README](README.md#️-version-history) and [FEATURES.md](FEATURES.md).

**Current version: v1.16.0**

---

### v1.16.0 · 2026-12-25
- **Eyes**: the webcam, glanced at every 5 s (open about a second, never while another program uses it or during a call), once your face is learnt (*"Sebas, learn my face"*; kept as numbers, no photo).
- **Presence**: away after a minute with no face and no keyboard or mouse: he locks down (microphone muted, window minimised, speech stopped, typed requests refused, announcements held, nudges skipped); a face he does not know locks him down too; on return he unmutes and says *"Welcome back, sir"* with what waited.
- **Show him things**: *"what's this?"* sends one webcam photo to Gemini (`look_through_webcam`).
- **Security sentinel**: an unknown face, or the keyboard/mouse in use while you are unseen, starts an incident in a new private `#sentinel` Discord channel: a webcam photo, then live window switches, files opened/changed/moved/deleted, a screenshot every minute and a webcam photo every 3½ minutes, all sent from memory and never kept on the laptop; a text log in `sentinel.log`. *"It's me"* ends it.
- Eyes ON / AWAY / GUARD / LEARN in the window's stage notes, in red ink while on guard.
- New packages: `opencv-python-headless`, `watchdog`.
- **Who is this? Shall I log them?** asked in `#sentinel` at every incident (face visible or not); logged people get one quiet line instead of an alarm; unknown people logged are flagged as seen before; *me* teaches your face in a mask; *stop* ends the feed.
- Fix: **the language changes only when you say so** (*"speak Hindi"*, *"switch to English"*, in any of the three); it used to be guessed per sentence and sometimes jumped to Hindi. Callers are still detected automatically.
- Fixes: a relative with a clear face now counts as a stranger (a clear face must match 0.55, not 0.40); learning the face again adds views; each glance's match score is logged.
- Fix: *"open Task Manager"* opened Calculator (Task Manager was not on the approved list, and Gemini picked the nearest name). Task Manager and Settings are now on it, and `open_app` / `open_website` refuse to open anything other than what you named.
- Fix: when a model failed after running a tool and the next model was asked, the tool ran again (Task Manager opened twice); the retry is now told what is already done.

### v1.15.0 · 2026-12-25
- **Smart thinking**: minimal thinking for everyday requests (a model that refuses minimal is retried at low and remembered), low for multi-step and reasoning ones (`SEBAS_GEMINI_THINKING` still forces one level).
- **Fewer tools per request**: a small core, the last two requests' tools and the best keyword matches (7–16 of ~90); `more_tools` brings the full list when needed.
- **Instant answers** on the laptop, no Gemini: time, date, battery, volume, mute, music, agenda, spending.
- First words after 2.2 s on average instead of 4.7 s.
- **Faster start-up**: voice and brain load side by side; the Gemini model list is kept for a day (brain ready in 0.8 s instead of 6.7 s); the first connection is warmed in the background.
- **Less RAM**: after 30 quiet minutes the request speech model and the voice rest (~570 MB) and reload as you start speaking (`SEBAS_REST_MINUTES`).
- **Lighter interface**: calm mode while the window is in the background and Sebas is idle; the activity ticker moved clear of the hint under his portrait.

### v1.14.0 · 2026-12-25
- **Interrupt him**: *"Sebas, stop"* (or *"stop"*, *"wait"*) silences him mid-sentence; *"Sebas, <new request>"* said over him is taken up at once; a click on his portrait or Esc stops him too. His own voice from the speakers is ignored.
- **Faster replies**: Gemini's reply is streamed and the first sentence is spoken while the rest is written (voice and typed requests, briefings).
- **"This" and "that"**: every request names the program in front; `whats_in_front` reads the selected text (UI Automation, nothing typed) or, with nothing selected, has Gemini read just that window.

### v1.13.4 · 2026-12-25 · `4aefae3`
- Muted is now plain to see, in ink: a red ring and slash on the 🎙 button, a small red *muted* tag above it, *"Microphone muted: type to Sebas…"* in the box, the bell greyed and the ear meter flat.

### v1.13.3 · 2026-12-25 · `25b6c6a`
- Fix: the 🎙 mute button raised an error (the window asked `SebasApp.set_muted`, which did not exist); muting and unmuting work, and the button shows the right state after a reload.
- New test: every call the window makes reaches a real method.

### v1.13.2 · 2026-12-25 · `f221ef8`
- README pictures redrawn in the Ink & Paper style: the interface, Sebas's five moods, the glove asking before a click, the Games Room, and the Discord bot picture.
- Interface section now covers the "A word, sir" cards, Pomodoro and Calls panels and the Games Room; folder layout lists `ink.css`, `butler.js`, `mouse.py`, `sebas_cursor.py`.

### v1.13.1 · 2026-12-24 · `5fba759`
- Commit hashes for v1.12.0 and v1.13.0; git tags v1.11.0 to v1.13.0 added.

### v1.13.0 · 2026-12-24 · `2d1fab9`
- **Sebas's glove**: *"click Save"* finds it on the screen with Gemini, points a pen-and-ink white glove at it, and clicks only after your yes (by voice, or the *Yes, please* / *Not now* card in his window). Double and right clicks too.
- *"Where is ...?"* points the glove without clicking; *"scroll down"* scrolls the window in use and puts the mouse back.
- Never clicks his own window, and no clicking from Discord.
- **Wider keyboard**: formatting (bold, italic, underline, link), word-by-word editing, tabs, window snapping, Win+E/V/period, media keys. Still never Alt+F4, Win+L, Win+R, Win+X, Delete, Shift+Delete, Ctrl+Shift+Esc.
- Fix: bringing a window to the front no longer taps Alt, which could open the menu of the program in front.

### v1.12.0 · 2026-12-24 · `86b61ad`
- **Ink & Paper**: the whole interface redrawn as a sketchbook (paper, ink, hatched shadows, hand lettering).
- An animated pen-and-ink portrait of Sebas, with his moustache, glasses, nods, bows and blinks.

### v1.11.2 · 2026-11-22 · `c2617a8`
- This file (VERSIONS.md): every version with what it added, linked from README and FEATURES.md.

### v1.11.1 · 2026-11-22 · `c51f820`
- Documentation brought up to date: architecture diagram, RAM figures, the 213 offline tests, folder layout, `run.bat` notes.
- Live results recorded: calls in clean mode, and the Hindi/Gujarati measurements.

### v1.11.0 · 2026-11-22 · `f3315e5`
- **English, Hindi and Gujarati**: language detected per sentence, replies in the same language, and Sebas says when he switches; Hindi/Gujarati models load only when used and unload after 10 idle minutes.
- **Hindi and Gujarati voices** (Kokoro `hm_omega`, Meta's MMS Gujarati), and yes/no in all three languages.
- **Listening fixes**: 1.2 s pauses allowed, 25 s requests, misheard "rise" understood, timing of each request in the log.

### v1.10.4 · 2026-11-22 · `72eda40`
- Calls panel keeps its text and buttons inside the frame.
- The Ear (microphone) meter moved under the gauges and glows while Sebas listens.
- README: troubleshooting for calls stuck in speaker mode (VB-Cable *CABLE In 16ch* and FxSound).

### v1.10.3 · 2026-11-19 · `a6fb0fe`
- `LICENSE` file added: MIT for Sebas.
- OpenJarvis in `sebas_main/` noted as Apache 2.0.

### v1.10.2 · 2026-11-19 · `7415971`
- README reformatted for reading: contents list, collapsible sections, tables.
- Version history added to README and FEATURES.md.

### v1.10.1 · 2026-11-17 · `ac40977`
- **FEATURES.md**: every feature on one page, what to say, and which ones use Gemini.

### v1.10.0 · 2026-11-16 · `0353d89`
- **Your day**: screen-time diary and limits, "what did I do today?", bedtime wind-down.
- **Search my stuff** across notes, Documents, journal and flashcards.
- **Claude reviews your pull requests** (read-only).

### v1.9.0 · 2026-11-16 · `6646cf8`
- **Messages**: WhatsApp, Gmail compose and your Discord server, always behind a yes.
- **Browser hands**: Sebas works in a tab of your own Edge through a small extension.

### v1.8.0 · 2026-11-15 · `93011cd`
- **Errands**: several steps from one request, run in the background as a checklist.
- Gemini or the local model chosen by the "quarter of today's budget" rule.

### v1.7.0 · 2026-11-15 · `3f7663d`
- **Standing orders and watches** ("tell me when the deploy finishes", weekday routines).
- **Coding delegate** (Claude Code on its own branch, Antigravity fallback), **file hands** and **desk hands**.
- The **yes-gate** for risky actions, with an action log.

### v1.6.1 · 2026-11-12 · `aa12c93`
- Call audio pipeline: hearing callers and speaking over calls (clean mode).

### v1.6.0 · 2026-11-12 · `1282561`
- **Sebas on your calls**: takes calls, passes on messages, captions.
- **Voice on Discord**: voice notes and the Sebas Voice channel.
- Interface improvements.

### v1.5.1 · 2026-11-08 · `ede55dc`
- Agenda: no duplicate tasks, and "mark everything as done".

### v1.5.0 · 2026-11-08 · `3ad9ac1`
- **Study mode** (Pomodoro, flashcards, quizzes, exams) and the **wellbeing butler**.
- **Games Room** and **web search**.
- First offline tests (`run.bat --selftest`).

### v1.4.0 · 2026-11-07 · `6147073`
- **Gemini** becomes the brain, with the key and model ladder; the **Discord bot**; the **proactive butler** (briefings, check-ins, alerts).
- Agenda, expenses and journal; music, system settings, screen, clipboard and Downloads tidy; reading aloud and lecture notes.
- **AniList**, **Easter eggs**, and the Sebas avatar.

### v1.3.0 · 2026-11-06 · `f506a77`
- **Desktop interface** ("Brass & Hologram").
- Conversation follow-up mode and live events to the interface.

### v1.2.0 · 2026-11-06 · `51faafb`
- **Local Ollama model** fallback and offline mode.

### v1.1.1 · 2026-11-06 · `6d9f096`
- README: conversation mode, memory tool and follow-up setting.

### v1.1.0 · 2026-11-06 · `0d7d721`
- **The complete codebase**: voice pipeline (wake on "Sebas", faster-whisper, Kokoro) on OpenJarvis.
- DevOps, GitHub, Steam, Bookswagon, morning briefing and laptop tools; `run.bat`.

### v1.0.1 · 2026-11-06 · `c1f2252`
- First full README.

### v1.0.0 · 2026-11-06 · `90d329c`
- First commit.
