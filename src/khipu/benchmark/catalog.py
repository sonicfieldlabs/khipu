"""Packaged, versioned exercise resources; no owner execution or sibling imports."""

import io
import json
import wave
from functools import lru_cache
from importlib.resources import files

import numpy as np
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from .sources import digest

ROOT = files("khipu.benchmark").joinpath("resources")


def resource(name):
    content = ROOT.joinpath(name).read_bytes()
    manifest = json.loads(ROOT.joinpath("manifest.json").read_bytes())
    if manifest["sha256"].get(name) != digest(content):
        raise ValueError("Packaged Eval resource checksum mismatch")
    return content


def document(name):
    return json.loads(resource(name))


@lru_cache
def validator(name, historical=False):
    folder = ROOT.joinpath("historical/schemas" if historical else "schemas")
    prefix = "historical/schemas/" if historical else "schemas/"
    schemas = {
        p.name: json.loads(resource(prefix + p.name))
        for p in folder.iterdir()
        if p.name.endswith(".json")
    }
    registry = Registry().with_resources(
        (s["$id"], Resource.from_contents(s)) for s in schemas.values()
    )
    return Draft202012Validator(schemas[name], registry=registry, format_checker=FormatChecker())


def validate(value, name, historical=False):
    # Never echo offending values: schema errors may contain private response/gold text.
    if next(validator(name, historical).iter_errors(value), None) is not None:
        raise ValueError(f"Artifact does not conform to {name}")


def exercises():
    value = document("recipes.json")
    return dict(value, sha256=digest(resource("recipes.json")))


def corpus():
    value = document("corpus.json")
    # File paths and reference identifiers belong to the private binding, not a subject view.
    return {
        "key": "builtin",
        "suite_id": value["id"],
        "suite_version": value["version"],
        "recipe_version": value["recipe_version"],
        "evidence_class": "fixture",
        "sha256": digest(resource("corpus.json")),
        "item_count": len(value["items"]),
        "asset_count": len(value["assets"]),
        "runnable": False,
        "items": [
            {k: item[k] for k in ("id", "exercise", "split", "asset_ids", "evidence_class")}
            for item in value["items"]
        ],
    }


def subject_input(item_id, asset_id):
    """Strict blind projection for a future qualified runner; references never enter it."""
    value = document("corpus.json")
    item = next(i for i in value["items"] if i["id"] == item_id)
    if asset_id not in item["asset_ids"]:
        raise ValueError("Asset does not belong to item")
    asset = next(a for a in value["assets"] if a["id"] == asset_id)
    audio = resource(asset["path"])
    if digest(audio) != asset["sha256"]:
        raise ValueError("Packaged audio checksum mismatch")
    return {"audio": audio, "sha256": asset["sha256"], "media_type": "audio/wav"}


def reference(item_id):
    value = document("references.json")
    return next(r for r in value["references"] if r["item_id"] == item_id)


def measurements(audio):
    """Frozen PCM16 summary v1: duration, channel RMS/peak and zero-crossing rate.

    No resampling, mixing, normalization, absolute SPL or semantic labels. RMS
    uses signed samples / 32768, peak is max(abs(x)), ZCR counts sign-bit changes
    divided by max(1, frames - 1). All values include silent samples.
    """
    with wave.open(io.BytesIO(audio)) as wav:
        if (
            wav.getsampwidth() != 2
            or wav.getnchannels() not in (1, 2)
            or wav.getcomptype() != "NONE"
        ):
            raise ValueError("PCM16 mono/stereo WAV required")
        channels, frames, rate = wav.getnchannels(), wav.getnframes(), wav.getframerate()
        if not frames or frames > rate * 60 or rate > 192000:
            raise ValueError("Audio exceeds the 60-second measurement boundary")
        raw = wav.readframes(frames)
        if len(raw) != frames * channels * 2:
            raise ValueError("Truncated PCM data")
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, channels).astype(np.float64) / 32768
    return {
        "contract": "khipu/pcm16-summary/v1",
        "input_sha256": digest(audio),
        "duration_seconds": frames / rate,
        "sample_rate": rate,
        "channels": channels,
        "rms": np.sqrt(np.mean(samples**2, axis=0)).tolist(),
        "peak": np.max(np.abs(samples), axis=0).tolist(),
        "zero_crossing_rate": (
            np.sum(np.diff(np.signbit(samples), axis=0), axis=0) / max(1, frames - 1)
        ).tolist(),
    }


def request_envelope(exercise_id, variant_id, condition, *, measured=None, observation=None):
    """Resolve exact request text without making a model call. Never infer a condition."""
    data = exercises()
    exercise = next(e for e in data["exercises"] if e["id"] == exercise_id)
    variant = next(v for v in exercise["variants"] if v["id"] == variant_id)
    if condition not in variant["conditions"]:
        raise ValueError("Condition is not eligible for this variant")
    prompts = data["prompts"]
    values = {"exercise_prompt": prompts[variant["prompt_ref"]]["text"]}
    if exercise["guidance_ref"]:
        values["guidance"] = prompts[exercise["guidance_ref"]]["text"]
    spec = data["conditions"][condition]
    if condition == "instrumented":
        if measured is None or measured.get("contract") != "khipu/pcm16-summary/v1":
            raise ValueError("Frozen measurements required")
        values["measurements_json"] = json.dumps(
            measured, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        values["observation_json"] = json.dumps(observation, ensure_ascii=False)
        stage = "instrumented_observation" if observation is None else "instrumented_synthesis"
        user = prompts[stage]["text"].format_map(values)
    else:
        if measured is not None or observation is not None:
            raise ValueError("This condition forbids measurement and prior-response context")
        stage = "answer"
        user = (
            spec["template"].format_map(values) if spec["template"] else values["exercise_prompt"]
        )
    system = prompts[spec["system_prompt_ref"]]["text"] if spec["system_prompt_ref"] else None
    result = {"system": system, "user": user, "stage": stage, "tools": [], "fresh_context": True}
    return dict(
        result, sha256=digest(json.dumps(result, sort_keys=True, separators=(",", ":")).encode())
    )
