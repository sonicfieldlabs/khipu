"""Pinned PCM16 renderer: measured digital changes, no perceptual quality claim."""

import io
import math
import wave

import numpy as np
from fastapi import HTTPException

REVISION = "train-pcm16-onepole-am/v1"


def probe(data):
    try:
        with wave.open(io.BytesIO(data)) as wav:
            channels, width, rate, frames = (
                wav.getnchannels(),
                wav.getsampwidth(),
                wav.getframerate(),
                wav.getnframes(),
            )
            if (
                wav.getcomptype() != "NONE"
                or width != 2
                or channels not in (1, 2)
                or not 8000 <= rate <= 96000
                or not 0 < frames <= rate * 30
            ):
                raise ValueError()
            raw = wav.readframes(frames)
            if len(raw) != frames * channels * width:
                raise ValueError()
        return dict(
            channels=channels, rate=rate, frames=frames, seconds=frames / rate
        ), np.frombuffer(raw, dtype="<i2").reshape(-1, channels).astype(np.float64) / 32768
    except (ValueError, wave.Error, EOFError):
        raise HTTPException(
            422, "Train accepts bounded 1–2 channel PCM16 WAV, 8–96 kHz, at most 30 seconds"
        ) from None


def render(data, recipe, stopped=lambda: False):
    info, signal = probe(data)
    count = int(recipe.seconds * info["rate"])
    if count > info["frames"]:
        raise HTTPException(422, "The retained input is shorter than the selected excerpt")
    signal = signal[:count]
    out = signal.copy()
    if recipe.effect == "lowpass":
        if recipe.cutoff_hz >= info["rate"] / 2:
            raise HTTPException(422, "Filter cutoff must be below Nyquist")
        alpha = 1 - math.exp(-2 * math.pi * recipe.cutoff_hz / info["rate"])
        value = np.zeros(info["channels"])
        for i, frame in enumerate(signal):
            if i % 1024 == 0 and stopped():
                raise HTTPException(409, "Cycle cancelled or time allowance exhausted")
            value += alpha * (frame - value)
            out[i] = value
    elif recipe.effect == "amplitude_modulation":
        gain = (
            1
            - recipe.depth
            + recipe.depth
            * (1 + np.sin(2 * np.pi * recipe.modulation_hz * np.arange(count) / info["rate"]))
            / 2
        )
        out *= gain[:, None]
    if stopped():
        raise HTTPException(409, "Cycle cancelled or time allowance exhausted")
    raw = np.clip(np.rint(out * 32768), -32768, 32767).astype("<i2").tobytes()
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((info["channels"], 2, info["rate"], 0, "NONE", "NONE"))
        wav.writeframes(raw)
    return stream.getvalue(), dict(
        renderer=REVISION,
        frames=count,
        rate=info["rate"],
        channels=info["channels"],
        rms_delta=float(np.sqrt(np.mean((out - signal) ** 2))),
        audio_origin="procedural",
        human_listened=False,
    )
