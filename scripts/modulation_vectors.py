"""Generate the shared modulation fixture vectors.

Browser preview and server evaluation must agree to 1e-9, so the shared cases are
generated once from the Python evaluators and committed:
`uv run --no-sync python scripts/modulation_vectors.py`.
The file is a fixture: regenerate it after changing a model, never hand-edit it.
Random-based sources (sample_hold, random, walk) are deliberately absent — their
trajectories rely on Python's generator and are not mirrored in the browser.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from khipu import modulation as mod


def lfo_vectors():
    specs = [
        {"id": "lfo-sine", "waveform": "sine", "period_seconds": 60.0},
        {"id": "lfo-triangle", "waveform": "triangle", "period_seconds": 60.0, "phase": 0.25},
        {"id": "lfo-saw", "waveform": "saw", "period_seconds": 30.0},
        {"id": "lfo-ramp-down", "waveform": "ramp_down", "period_seconds": 30.0},
        {"id": "lfo-square", "waveform": "square", "period_seconds": 60.0, "pulse_width": 0.3},
        {"id": "lfo-steps", "waveform": "sine", "period_seconds": None, "period_steps": 4.0},
    ]
    made = []
    for spec in specs:
        model = mod.LFOSource(**spec)
        in_steps = model.period_steps is not None
        clock = list(range(0, 9)) if in_steps else [0.0, 7.5, 15.0, 22.5, 30.0, 45.0, 60.0, 90.0]
        cases = []
        for moment in clock:
            seconds = 0.0 if in_steps else moment
            steps = float(moment) if in_steps else 0.0
            value, basis = mod.lfo_value(model, seconds, steps)
            cases.append({"seconds": seconds, "steps": steps, "value": value, "basis": basis})
        made.append({"spec": model.model_dump(), "cases": cases})
    return made


def sequencer_vectors():
    made = []
    forward = mod.SequencerSource(
        id="seq-forward", values=[0.0, 0.25, 0.75, 1.0], step_length_steps=1.0
    )
    cases = []
    for steps in (0.0, 0.5, 1.0, 2.5, 4.0, 5.0):
        value, basis = mod.sequencer_value(forward, 0.0, steps)
        cases.append({"seconds": 0.0, "steps": steps, "value": value, "basis": basis})
    made.append({"spec": forward.model_dump(), "cases": cases})

    pingpong = mod.SequencerSource(
        id="seq-pingpong", values=[0.0, 0.25, 0.75, 1.0], step_length_steps=1.0, loop="pingpong"
    )
    cases = []
    for steps in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0):
        value, basis = mod.sequencer_value(pingpong, 0.0, steps)
        cases.append({"seconds": 0.0, "steps": steps, "value": value, "basis": basis})
    made.append({"spec": pingpong.model_dump(), "cases": cases})

    envelope = mod.SequencerSource(
        id="seq-envelope",
        values=[0.0, 0.33, 0.66, 1.0],
        step_length_steps=None,
        step_length_seconds=5.0,
        loop="once_hold",
        interpolate="linear",
    )
    cases = []
    for seconds in (0.0, 2.5, 5.0, 7.5, 12.5, 30.0):
        value, basis = mod.sequencer_value(envelope, seconds, 0.0)
        cases.append({"seconds": seconds, "steps": 0.0, "value": value, "basis": basis})
    made.append({"spec": envelope.model_dump(), "cases": cases})

    smooth = mod.SequencerSource(
        id="seq-smooth", values=[0.0, 1.0], step_length_steps=1.0, interpolate="smooth"
    )
    cases = []
    for steps in (0.25, 0.5, 0.75):
        value, basis = mod.sequencer_value(smooth, 0.0, steps)
        cases.append({"seconds": 0.0, "steps": steps, "value": value, "basis": basis})
    made.append({"spec": smooth.model_dump(), "cases": cases})

    swing = mod.SequencerSource(
        id="seq-swing", values=[0.0, 0.5, 1.0], step_length_steps=1.0, swing=0.25
    )
    cases = []
    for steps in (0.0, 0.9, 1.0, 1.9, 2.0, 3.0):
        value, basis = mod.sequencer_value(swing, 0.0, steps)
        cases.append({"seconds": 0.0, "steps": steps, "value": value, "basis": basis})
    made.append({"spec": swing.model_dump(), "cases": cases})
    return made


def curve_vectors():
    cases = []
    for curve in ("lin", "exp", "log", "steps:4", "steps:16"):
        for value in (0.0, 0.25, 0.5, 0.75, 1.0):
            cases.append({"curve": curve, "value": value, "result": mod.curve_value(curve, value)})
    return cases


def slew_vectors():
    cases = []
    for previous, target, dt, seconds in (
        (None, 0.8, 1.0, 2.0),
        (0.2, 0.8, 1.0, 2.0),
        (0.2, 0.8, 0.0, 2.0),
        (0.2, 0.8, 1.0, 0.0),
        (0.9, 0.1, 0.5, 0.25),
    ):
        cases.append(
            {
                "previous": previous,
                "target": target,
                "dt": dt,
                "seconds": seconds,
                "result": mod.slew_value(previous, target, dt, seconds),
            }
        )
    return cases


def mapping_vectors():
    seconds = mod.DESTINATIONS["listening.seconds"]
    route = mod.Route(id="r-seconds", source_id="lfo-1", destination="listening.seconds")
    made = []
    for value in (0.0, 0.25, 0.5, 0.75, 1.0):
        for base in (10.0, 30.0):
            made.append(
                {
                    "destination": seconds.as_dict(),
                    "route": route.model_dump(),
                    "value": value,
                    "base": base,
                    "result": mod.map_value(route, value, seconds, base=base),
                }
            )

    inverted = mod.Route(
        id="r-seconds-inverted",
        source_id="lfo-1",
        destination="listening.seconds",
        amount=-1.0,
        offset=1.0,
    )
    made.append(
        {
            "destination": seconds.as_dict(),
            "route": inverted.model_dump(),
            "value": 0.75,
            "base": 10.0,
            "result": mod.map_value(inverted, 0.75, seconds, base=10.0),
        }
    )

    exp_curve = mod.Route(
        id="r-seconds-exp",
        source_id="lfo-1",
        destination="listening.seconds",
        curve="exp",
    )
    made.append(
        {
            "destination": seconds.as_dict(),
            "route": exp_curve.model_dump(),
            "value": 0.5,
            "base": 10.0,
            "result": mod.map_value(exp_curve, 0.5, seconds, base=10.0),
        }
    )

    stepped = mod.Route(
        id="r-seconds-steps",
        source_id="lfo-1",
        destination="listening.seconds",
        curve="steps:5",
    )
    made.append(
        {
            "destination": seconds.as_dict(),
            "route": stepped.model_dump(),
            "value": 0.72,
            "base": 10.0,
            "result": mod.map_value(stepped, 0.72, seconds, base=10.0),
        }
    )

    added = mod.Route(
        id="r-seconds-add",
        source_id="lfo-1",
        destination="listening.seconds",
        mode="add",
        amount=0.5,
    )
    made.append(
        {
            "destination": seconds.as_dict(),
            "route": added.model_dump(),
            "value": 0.6,
            "base": 10.0,
            "result": mod.map_value(added, 0.6, seconds, base=10.0),
        }
    )

    multiplied = mod.Route(
        id="r-seconds-multiply",
        source_id="lfo-1",
        destination="listening.seconds",
        mode="multiply",
        amount=1.5,
    )
    made.append(
        {
            "destination": seconds.as_dict(),
            "route": multiplied.model_dump(),
            "value": 0.6,
            "base": 10.0,
            "result": mod.map_value(multiplied, 0.6, seconds, base=10.0),
        }
    )

    preset = mod.DESTINATIONS["listening.route_preset"]
    routes = [
        mod.Route(
            id="r-preset",
            source_id="lfo-1",
            destination="listening.route_preset",
            options=["basic", "deep", "granular"],
        )
    ]
    for value in (0.0, 0.26, 0.5, 0.75, 0.999):
        made.append(
            {
                "destination": preset.as_dict(),
                "route": routes[0].model_dump(),
                "value": value,
                "base": None,
                "result": mod.map_value(routes[0], value, preset),
            }
        )

    direction = mod.DESTINATIONS["generation.direction"]
    text = mod.Route(
        id="r-direction",
        source_id="lfo-1",
        destination="generation.direction",
        options=["drift", "pulse"],
    )
    made.append(
        {
            "destination": direction.as_dict(),
            "route": text.model_dump(),
            "value": 0.9,
            "base": None,
            "result": mod.map_value(text, 0.9, direction),
        }
    )

    attention = mod.DESTINATIONS["attention.seek_contrast"]
    switch = mod.Route(
        id="r-attention",
        source_id="lfo-1",
        destination="attention.seek_contrast",
        gate=0.4,
    )
    for value in (0.39, 0.4, 0.41):
        made.append(
            {
                "destination": attention.as_dict(),
                "route": switch.model_dump(),
                "value": value,
                "base": None,
                "result": mod.map_value(switch, value, attention),
            }
        )
    return made


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parents[1] / "tests/fixtures"
    )
    args = parser.parse_args()
    vectors = {
        "contract": "listeningstackweb/modulation-vectors/v1",
        "note": "Generated by scripts/modulation_vectors.py; regenerate, never hand-edit.",
        "lfo": lfo_vectors(),
        "sequencer": sequencer_vectors(),
        "curve": curve_vectors(),
        "slew": slew_vectors(),
        "mapping": mapping_vectors(),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / "modulation-vectors.json"
    target.write_text(json.dumps(vectors, indent=2) + "\n")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
