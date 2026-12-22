"""Codex packet encoding for the App Server native audio input."""

import base64

from .harness_listening import Audition, Window
from .harness_listening import prepare as prepare_window


def prepare(body: Audition, tokens: int):
    return prepare_window(body, tokens, harness_id="codex")


def inputs(window: Window):
    task = "Listen to this audio. Describe audible events and their sequence, with uncertainty."
    if window.focus:
        task += "\nListening question: " + window.focus
    return [
        dict(type="text", text=task),
        dict(
            type="audio",
            url="data:audio/wav;base64," + base64.b64encode(window.wav).decode("ascii"),
        ),
    ]
