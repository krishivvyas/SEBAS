"""Sebas's eyes, as tools: "what's this?" through the webcam, learning and forgetting
the master's face, and standing the sentinel down. The watching itself is sebas_eyes.py."""

from __future__ import annotations

import logging

from openjarvis.core.registry import ToolRegistry

from custom_tools._base import SebasTool, ToolError

logger = logging.getLogger("sebas.eyes")


def _eyes():
    import sebas_eyes

    if sebas_eyes.EYES is None:
        if not sebas_eyes.enabled():
            raise ToolError("My eyes are switched off (SEBAS_EYES=0 in .env).")
        sebas_eyes.EYES = sebas_eyes.Eyes(say=lambda text: None)  # tools still work before the watching starts
    return sebas_eyes.EYES


@ToolRegistry.register("look_through_webcam")
class LookThroughWebcamTool(SebasTool):
    name = "look_through_webcam"
    acts_on_laptop = True  # the camera is private: from Discord it needs a yes
    timeout_seconds = 90.0
    description = (
        "Take one photo with the laptop's webcam and answer the user's question about it. Use it when the "
        "user shows you something or asks about what is in front of the camera: 'what's this?', 'read this "
        "label', 'what plant is this', 'how do I look', 'is this the right charger'. Not for the screen "
        "(use whats_in_front or look_at_screen for that)."
    )
    parameters = {
        "type": "object",
        "properties": {"question": {"type": "string", "description": "What the user asked, in their words."}},
        "required": ["question"],
    }

    def run(self, question: str) -> str:
        from custom_tools.assist import gemini_once

        png = _eyes().look()
        if png is None:
            raise ToolError("The webcam gave no picture (it may be in use by another program, or covered).")
        from google.genai import types

        prompt = (f"This is a photo from the user's webcam; they are showing it to their butler and ask: "
                  f"\"{question}\". Answer that briefly and concretely, as you would to them. If the thing is "
                  "blurred, too dark or not in view, say so and suggest holding it closer to the camera.")
        image = types.Part.from_bytes(data=png, mime_type="image/png")
        return gemini_once([image, prompt], need="Looking through the webcam") or "I could not make out the picture."


@ToolRegistry.register("learn_my_face")
class LearnMyFaceTool(SebasTool):
    name = "learn_my_face"
    acts_on_laptop = True
    timeout_seconds = 60.0
    description = (
        "Learn the master's face from the webcam (about 15 seconds), so Sebas knows when he is at the laptop "
        "and the security sentinel can tell him from anyone else. Use when he asks you to learn, remember or "
        "re-learn his face. Tell him first to look at the camera and slowly turn his head a little."
    )
    parameters = {"type": "object", "properties": {}}

    def run(self) -> str:
        from custom_tools import laptop

        try:
            laptop._announce("Look at the camera, sir, and turn your head slowly, a little to each side.")
        except Exception:
            pass
        try:
            views = _eyes().learn(15.0)
        except RuntimeError as exc:
            raise ToolError(str(exc)) from exc
        if not views:
            raise ToolError("I could not see one face clearly enough. Sit facing the camera in good light, "
                            "alone in the picture, and ask again.")
        return (f"Learnt the master's face ({views} views; kept as numbers, no photo). From now on I know when "
                "he is here: away, I mute the microphone and hold announcements; anyone else at the laptop "
                "starts the sentinel.")


@ToolRegistry.register("forget_my_face")
class ForgetMyFaceTool(SebasTool):
    name = "forget_my_face"
    description = ("Delete the stored face of the master. Presence and the security sentinel stop until "
                   "he asks Sebas to learn his face again.")
    parameters = {"type": "object", "properties": {}}

    def run(self) -> str:
        removed = _eyes().forget()
        return "Your face is forgotten, sir; presence and the sentinel are off." if removed else \
            "I had no face stored, sir."


@ToolRegistry.register("sentinel")
class SentinelTool(SebasTool):
    name = "sentinel"
    description = (
        "The webcam presence and security sentinel. action: 'its_me' when the master says the alarm was him "
        "('Sebas, it's me', 'that was me'); 'status' for whether he is seen and whether an incident is on; "
        "'pause' to stop the webcam for some minutes (e.g. for a video call he is about to take); 'resume'; "
        "'people' lists the people he has logged from #sentinel (so they cause no alarm); 'forget_person' "
        "with name removes one."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["its_me", "status", "pause", "resume", "people", "forget_person"]},
            "minutes": {"type": "number", "description": "For pause: how long (default 60)."},
            "name": {"type": "string", "description": "For forget_person: who."},
        },
        "required": ["action"],
    }

    def run(self, action: str, minutes: float | None = None, name: str = "") -> str:
        import sebas_eyes

        eyes = _eyes()
        if action == "people":
            names = sorted(eyes.people)
            return ("Logged people: " + ", ".join(names) + ".") if names else \
                "Nobody is logged yet; when someone sets off the sentinel I ask in #sentinel whether to log them."
        if action == "forget_person":
            if not name:
                raise ToolError("Whom shall I forget?")
            return f"Forgotten {name}." if eyes.forget_person(name) else f"I had nobody logged as {name}."
        if action == "its_me":
            summary = eyes.its_me()
            return (f"Incident closed as the master ({summary})." if summary
                    else "No incident was on; noted that you are here, sir.")
        if action == "pause":
            eyes.pause(minutes or 60)
            return f"The webcam is paused for {round(minutes or 60)} minutes."
        if action == "resume":
            eyes.resume()
            return "The webcam is watching again."
        if action == "status":
            state = eyes.state
            words = {"LEARN": "I have not learnt your face yet; say 'Sebas, learn my face'.",
                     "ON": "You are at the laptop.", "AWAY": "You are away.",
                     "GUARD": f"An incident is on: {eyes.incident.reason if eyes.incident else ''}",
                     "PAUSED": "The webcam is paused."}[state]
            camera = "" if eyes.camera_ok else " The webcam has given no picture lately."
            if eyes.last_glance and state in ("ON", "AWAY", "GUARD"):
                import time

                ago = round(time.monotonic() - eyes.last_glance[0])
                camera += f" Last glance {ago} s ago: {eyes.last_glance[1]}."
            glance = f" I glance every {sebas_eyes.glance_seconds():.0f} s."
            return words + camera + (glance if state in ("ON", "AWAY") else "")
        raise ToolError(f"Unknown action '{action}'.")
