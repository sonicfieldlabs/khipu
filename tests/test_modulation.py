import json
import math
from pathlib import Path

import pytest

from khipu import modulation as mod
from khipu.control import RunOptions

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "modulation-vectors.json").read_text())


def options(**changes):
    source = dict(
        kind="library",
        ref="a" * 64,
        label="Rain",
        model_id="instruct",
        route_preset="basic",
        seconds=10.0,
    )
    return RunOptions(source=source, **changes)


# ---------------------------------------------------------------------------
# Models and validation


def test_modulation_defaults_to_off_and_empty():
    plan = mod.Modulation()
    assert plan.enabled is False
    assert plan.sources == []
    assert plan.routes == []
    assert plan.clock.heartbeat_seconds == 1.0


def test_route_refuses_unknown_destination():
    with pytest.raises(ValueError, match="Unknown modulation destination"):
        mod.Route(id="r1", source_id="s", destination="not.a.destination")


def test_route_choice_requires_options_and_number_forbids_them():
    with pytest.raises(ValueError, match="ordered list of options"):
        mod.Route(id="r1", source_id="s", destination="listening.route_preset")
    with pytest.raises(ValueError, match="takes no option list"):
        mod.Route(id="r2", source_id="s", destination="listening.seconds", options=["basic"])


def test_route_options_must_be_distinct():
    with pytest.raises(ValueError, match="distinct"):
        mod.Route(
            id="r1",
            source_id="s",
            destination="listening.route_preset",
            options=["basic", "basic"],
        )


def test_route_add_and_multiply_are_numeric_only():
    with pytest.raises(ValueError, match="numeric destinations only"):
        mod.Route(id="r1", source_id="s", destination="attention.seek_contrast", mode="add")


def test_route_curve_validation():
    with pytest.raises(ValueError, match="Curve is lin, exp, log or steps:N"):
        mod.Route(id="r1", source_id="s", destination="listening.seconds", curve="sine")
    with pytest.raises(ValueError, match="2 to 16 levels"):
        mod.Route(id="r1", source_id="s", destination="listening.seconds", curve="steps:1")
    with pytest.raises(ValueError, match="written steps:N"):
        mod.Route(id="r1", source_id="s", destination="listening.seconds", curve="steps:x")
    assert mod.Route(id="r1", source_id="s", destination="listening.seconds", curve="steps:16")


def test_modulation_source_ids_must_be_distinct():
    with pytest.raises(ValueError, match="Source ids must be distinct"):
        mod.Modulation(
            sources=[mod.LFOSource(id="l"), mod.LFOSource(id="l")],
            routes=[mod.Route(id="r1", source_id="l", destination="listening.seconds")],
        )


def test_modulation_route_ids_must_be_distinct_and_sources_known():
    with pytest.raises(ValueError, match="Route ids must be distinct"):
        mod.Modulation(
            sources=[mod.LFOSource(id="l")],
            routes=[
                mod.Route(id="r1", source_id="l", destination="listening.seconds"),
                mod.Route(id="r1", source_id="l", destination="listening.seconds"),
            ],
        )
    with pytest.raises(ValueError, match="has no source"):
        mod.Modulation(
            routes=[mod.Route(id="r1", source_id="ghost", destination="listening.seconds")]
        )


def test_lfo_needs_exactly_one_clock():
    with pytest.raises(ValueError, match="period in seconds or in steps"):
        mod.LFOSource(id="l", period_seconds=60.0, period_steps=4.0)
    with pytest.raises(ValueError, match="period in seconds or in steps"):
        mod.LFOSource(id="l", period_seconds=None, period_steps=None)


def test_random_needs_exactly_one_rate():
    with pytest.raises(ValueError, match="rate in steps or in seconds"):
        mod.RandomSource(id="r", rate_every_steps=None, rate_every_seconds=None)


def test_sequencer_levels_and_clock():
    with pytest.raises(ValueError, match="between 0 and 1"):
        mod.SequencerSource(id="s", values=[0.0, 1.5])
    with pytest.raises(ValueError, match="step length in steps or in seconds"):
        mod.SequencerSource(id="s", values=[0.0], step_length_steps=None, step_length_seconds=None)


def test_agent_function_expression_is_parsed_at_validation():
    with pytest.raises(ValueError, match="Write an expression"):
        mod.AgentSource(id="a", kind="function")
    with pytest.raises(ValueError, match="Unknown name"):
        mod.AgentSource(id="a", kind="function", expression="mystery + 1")


def test_agent_may_only_read_earlier_sources():
    with pytest.raises(ValueError, match="not declared before it"):
        mod.Modulation(
            sources=[
                mod.AgentSource(id="a", kind="function", expression='src("lfo-1")'),
                mod.LFOSource(id="lfo-1"),
            ]
        )
    assert mod.Modulation(
        sources=[
            mod.LFOSource(id="lfo-1"),
            mod.AgentSource(id="a", kind="function", expression='src("lfo-1") * 2'),
        ]
    )


# ---------------------------------------------------------------------------
# LFO


def test_lfo_sine_known_values():
    spec = mod.LFOSource(id="lfo-1", waveform="sine", period_seconds=60.0)
    assert mod.lfo_value(spec, 0.0, 0.0)[0] == pytest.approx(0.5)
    assert mod.lfo_value(spec, 15.0, 0.0)[0] == pytest.approx(1.0)
    assert mod.lfo_value(spec, 45.0, 0.0)[0] == pytest.approx(0.0)
    assert mod.lfo_value(spec, 60.0, 0.0)[0] == pytest.approx(0.5, abs=1e-9)


def test_lfo_phase_offset():
    spec = mod.LFOSource(id="lfo-1", waveform="sine", period_seconds=60.0, phase=0.25)
    assert mod.lfo_value(spec, 0.0, 0.0)[0] == pytest.approx(1.0)


def test_lfo_triangular_saw_and_ramp():
    triangle = mod.LFOSource(id="t", waveform="triangle", period_seconds=60.0, phase=0.25)
    assert mod.lfo_value(triangle, 0.0, 0.0)[0] == pytest.approx(0.5)
    assert mod.lfo_value(triangle, 15.0, 0.0)[0] == pytest.approx(1.0)
    assert mod.lfo_value(triangle, 45.0, 0.0)[0] == pytest.approx(0.0)
    saw = mod.LFOSource(id="s", waveform="saw", period_seconds=30.0)
    assert mod.lfo_value(saw, 15.0, 0.0)[0] == pytest.approx(0.5)
    ramp = mod.LFOSource(id="r", waveform="ramp_down", period_seconds=30.0)
    assert mod.lfo_value(ramp, 0.0, 0.0)[0] == pytest.approx(1.0)
    assert mod.lfo_value(ramp, 15.0, 0.0)[0] == pytest.approx(0.5)


def test_lfo_square_pulse_width():
    spec = mod.LFOSource(id="q", waveform="square", period_seconds=60.0, pulse_width=0.3)
    assert mod.lfo_value(spec, 0.0, 0.0)[0] == 1.0
    assert mod.lfo_value(spec, 15.0, 0.0)[0] == 1.0
    assert mod.lfo_value(spec, 20.0, 0.0)[0] == 0.0


def test_lfo_steps_clock():
    spec = mod.LFOSource(id="l", waveform="sine", period_seconds=None, period_steps=4.0)
    assert mod.lfo_value(spec, 0.0, 1.0)[0] == pytest.approx(1.0)
    assert mod.lfo_value(spec, 0.0, 2.0)[0] == pytest.approx(0.5)
    assert mod.lfo_value(spec, 0.0, 8.0)[0] == pytest.approx(0.5, abs=1e-9)


def test_lfo_sample_hold_is_seeded_and_stable_within_a_period():
    spec = mod.LFOSource(id="h", waveform="sample_hold", period_seconds=60.0, seed=7)
    first = mod.lfo_value(spec, 10.0, 0.0)[0]
    assert mod.lfo_value(spec, 30.0, 0.0)[0] == first
    assert mod.lfo_value(spec, 70.0, 0.0)[0] != first
    twin = mod.LFOSource(id="h", waveform="sample_hold", period_seconds=60.0, seed=7)
    assert mod.lfo_value(twin, 10.0, 0.0)[0] == first
    other_seed = mod.LFOSource(id="h", waveform="sample_hold", period_seconds=60.0, seed=8)
    assert mod.lfo_value(other_seed, 10.0, 0.0)[0] != first


# ---------------------------------------------------------------------------
# Sequencer


def test_sequencer_forward_wraps():
    spec = mod.SequencerSource(id="seq", values=[0.0, 0.25, 0.75, 1.0])
    assert mod.sequencer_value(spec, 0.0, 0.0)[0] == pytest.approx(0.0)
    assert mod.sequencer_value(spec, 0.0, 1.0)[0] == pytest.approx(0.25)
    assert mod.sequencer_value(spec, 0.0, 2.5)[0] == pytest.approx(0.75)
    assert mod.sequencer_value(spec, 0.0, 4.0)[0] == pytest.approx(0.0)


def test_sequencer_pingpong():
    spec = mod.SequencerSource(id="seq", values=[0.0, 0.25, 0.75, 1.0], loop="pingpong")
    values = [mod.sequencer_value(spec, 0.0, steps)[0] for steps in range(6)]
    assert values == pytest.approx([0.0, 0.25, 0.75, 1.0, 0.75, 0.25])


def test_sequencer_once_hold_is_the_envelope():
    spec = mod.SequencerSource(
        id="env",
        values=[0.0, 1.0],
        step_length_seconds=None,
        step_length_steps=1.0,
        loop="once_hold",
        interpolate="linear",
    )
    assert mod.sequencer_value(spec, 0.0, 0.0)[0] == pytest.approx(0.0)
    assert mod.sequencer_value(spec, 0.0, 0.5)[0] == pytest.approx(0.5)
    assert mod.sequencer_value(spec, 0.0, 1.5)[0] == pytest.approx(1.0)
    assert mod.sequencer_value(spec, 0.0, 9.0)[0] == pytest.approx(1.0)


def test_sequencer_interpolation_shapes():
    spec = mod.SequencerSource(id="seq", values=[0.0, 1.0], interpolate="linear")
    assert mod.sequencer_value(spec, 0.0, 0.25)[0] == pytest.approx(0.25)
    smooth = spec.model_copy(update={"interpolate": "smooth"})
    assert mod.sequencer_value(smooth, 0.0, 0.25)[0] == pytest.approx(0.15625)
    hard = spec.model_copy(update={"interpolate": "none"})
    assert mod.sequencer_value(hard, 0.0, 0.25)[0] == pytest.approx(0.0)


def test_sequencer_swing_shifts_odd_pairs():
    spec = mod.SequencerSource(id="seq", values=[0.0, 0.5, 1.0], swing=0.25)
    assert mod.sequencer_value(spec, 0.0, 0.9)[0] == pytest.approx(0.0)
    assert mod.sequencer_value(spec, 0.0, 1.9)[0] == pytest.approx(0.5)
    assert mod.sequencer_value(spec, 0.0, 2.0)[0] == pytest.approx(1.0)


def test_sequencer_seconds_clock():
    spec = mod.SequencerSource(
        id="seq", values=[0.0, 0.5, 1.0], step_length_steps=None, step_length_seconds=5.0
    )
    assert mod.sequencer_value(spec, 12.5, 0.0)[0] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Random


def test_random_same_seed_same_sequence():
    def sequence(source_id, seed):
        spec = mod.RandomSource(id=source_id, seed=seed, rate_every_steps=1)
        return [mod.random_value(spec.model_copy(), 0.0, float(step))[0] for step in range(5)]

    assert sequence("rand", 11) == sequence("rand", 11)


def test_random_uniform_stays_bounded_and_changes_by_epoch():
    spec = mod.RandomSource(id="u", seed=3, rate_every_steps=2)
    first = mod.random_value(spec, 0.0, 0.0)[0]
    assert 0.0 <= first <= 1.0
    assert mod.random_value(spec, 0.0, 1.0)[0] == first
    assert mod.random_value(spec, 0.0, 2.0)[0] != first


def test_random_gaussian_centres_near_one_half():
    spec = mod.RandomSource(id="g", distribution="gaussian")
    draws = [
        mod.random_value(spec.model_copy(update={"id": f"g{i}"}), 0.0, 0.0)[0] for i in range(60)
    ]
    assert all(0.0 <= value <= 1.0 for value in draws)
    assert 0.35 <= sum(draws) / len(draws) <= 0.65


def test_random_walk_stays_within_step_bounds():
    spec = mod.RandomSource(id="w", distribution="walk", walk_step=0.2)
    values = [mod.random_value(spec, 0.0, float(step))[0] for step in range(20)]
    assert all(0.0 <= value <= 1.0 for value in values)
    assert all(
        abs(later - earlier) <= 0.2 + 1e-9
        for earlier, later in zip(values[:-1], values[1:], strict=True)
    )
    twin = mod.RandomSource(id="w", distribution="walk", walk_step=0.2)
    assert mod.random_value(twin, 0.0, 13.0)[0] == values[13]


def test_random_smoothing_pulls_toward_the_previous_draw():
    spec = mod.RandomSource(id="sm", distribution="walk", smoothing=0.9, walk_step=0.4)
    values = [mod.random_value(spec, 0.0, float(step))[0] for step in range(8)]
    assert max(values) < 0.5 + 0.4 * (1.0 - 0.9) * 8


def test_random_seconds_rate():
    spec = mod.RandomSource(id="u", seed=5, rate_every_steps=None, rate_every_seconds=10.0)
    first = mod.random_value(spec, 5.0, 0.0)[0]
    assert mod.random_value(spec, 9.9, 0.0)[0] == first
    assert mod.random_value(spec, 10.0, 0.0)[0] != first


# ---------------------------------------------------------------------------
# Mapping


def test_mapping_set_mode_spans_the_destination_range():
    destination = mod.DESTINATIONS["listening.seconds"]
    route = mod.Route(id="r", source_id="s", destination="listening.seconds")
    assert mod.map_value(route, 0.0, destination, base=10.0) == pytest.approx(-9.0)
    assert mod.map_value(route, 0.5, destination, base=10.0) == pytest.approx(20.5)
    assert mod.map_value(route, 1.0, destination, base=10.0) == pytest.approx(50.0)


def test_mapping_amount_and_offset_invert_and_lift():
    destination = mod.DESTINATIONS["listening.seconds"]
    route = mod.Route(
        id="r", source_id="s", destination="listening.seconds", amount=-1.0, offset=1.0
    )
    assert mod.map_value(route, 0.75, destination, base=10.0) == pytest.approx(5.75)
    assert mod.map_value(route, 0.25, destination, base=10.0) == pytest.approx(35.25)


def test_mapping_curves():
    destination = mod.DESTINATIONS["listening.seconds"]
    exp = mod.Route(id="r", source_id="s", destination="listening.seconds", curve="exp")
    assert mod.map_value(exp, 0.5, destination, base=0.0) == pytest.approx(1.0 + 0.25 * 59.0)
    log = exp.model_copy(update={"curve": "log"})
    assert mod.map_value(log, 0.25, destination, base=0.0) == pytest.approx(1.0 + 0.5 * 59.0)
    stepped = exp.model_copy(update={"curve": "steps:5"})
    assert mod.map_value(stepped, 0.72, destination, base=0.0) == pytest.approx(1.0 + 0.75 * 59.0)


def test_mapping_add_and_multiply():
    destination = mod.DESTINATIONS["listening.seconds"]
    added = mod.Route(
        id="r", source_id="s", destination="listening.seconds", mode="add", amount=0.5
    )
    assert mod.map_value(added, 0.6, destination, base=10.0) == pytest.approx(0.6 * 0.5 * 59.0)
    multiplied = added.model_copy(update={"mode": "multiply", "amount": 1.5})
    assert mod.map_value(multiplied, 0.6, destination, base=10.0) == pytest.approx(
        10.0 * 0.9 - 10.0
    )


def test_mapping_choice_index_bounds():
    destination = mod.DESTINATIONS["listening.route_preset"]
    route = mod.Route(
        id="r",
        source_id="s",
        destination="listening.route_preset",
        options=["basic", "deep", "granular"],
    )
    assert mod.map_value(route, 0.0, destination) == "basic"
    assert mod.map_value(route, 0.26, destination) == "basic"
    assert mod.map_value(route, 0.5, destination) == "deep"
    assert mod.map_value(route, 1.0, destination) == "granular"


def test_mapping_switch_threshold():
    destination = mod.DESTINATIONS["attention.seek_contrast"]
    route = mod.Route(id="r", source_id="s", destination="attention.seek_contrast", gate=0.4)
    assert mod.map_value(route, 0.39, destination) is False
    assert mod.map_value(route, 0.4, destination) is True


def test_quantize_clamps_and_steps():
    destination = mod.DESTINATIONS["listening.seconds"]
    assert mod.quantize(destination, 10.24) == pytest.approx(10.0)
    assert mod.quantize(destination, 10.26) == pytest.approx(10.5)
    assert mod.quantize(destination, -5.0) == pytest.approx(1.0)
    assert mod.quantize(destination, 100.0) == pytest.approx(60.0)
    steps = mod.DESTINATIONS["generation.steps"]
    assert mod.quantize(steps, 7.4) == 7
    assert mod.quantize(steps, 999.0) == 250


def test_slew_matches_a_one_pole_filter():
    assert mod.slew_value(None, 0.8, 1.0, 2.0) == pytest.approx(0.8)
    assert mod.slew_value(0.2, 0.8, 0.0, 2.0) == pytest.approx(0.8)
    assert mod.slew_value(0.2, 0.8, 1.0, 0.0) == pytest.approx(0.8)
    closed = mod.slew_value(0.2, 0.8, 2.0, 2.0)
    assert closed == pytest.approx(0.2 + 0.6 * (1.0 - math.exp(-1.0)), abs=1e-9)


# ---------------------------------------------------------------------------
# The expression language


def test_expression_evaluate_fixture_examples():
    assert mod.expressions.evaluate("1 + 2 * 3", {}) == pytest.approx(1.0)
    assert mod.expressions.evaluate("0.25 + 0.5", {}) == pytest.approx(0.75)
    assert mod.expressions.evaluate(
        "budget.used / budget.max", {"budget.used": 5.0, "budget.max": 10.0}
    ) == pytest.approx(0.5)
    assert mod.expressions.evaluate(
        "clamp(1 - relations.new_last_step / 3, 0, 1)",
        {"relations.new_last_step": 2.0},
    ) == pytest.approx(1.0 - 2.0 / 3.0)


def test_expression_names_and_sources():
    expression = 't > 0.5 and src("lfo-1") or budget.used'
    assert mod.expressions.names(expression) == {"t", "budget.used", "src:lfo-1"}


def test_expression_refuses_names_outside_the_table():
    with pytest.raises(mod.expressions.ExpressionError, match="Unknown name"):
        mod.expressions.evaluate("mystery + 1", {})
    with pytest.raises(mod.expressions.ExpressionError, match="single-dot"):
        mod.expressions.evaluate("budget.used.total", {})
    with pytest.raises(mod.expressions.ExpressionError, match="Unknown name"):
        mod.expressions.evaluate("budget + budget.used", {})


def test_expression_refuses_unknown_calls_and_kwargs():
    with pytest.raises(mod.expressions.ExpressionError, match="listed functions"):
        mod.expressions.parse("open('x')")
    with pytest.raises(mod.expressions.ExpressionError, match="positional arguments only"):
        mod.expressions.parse("clamp(0.5, low=0.0)")
    with pytest.raises(mod.expressions.ExpressionError, match="2–8 arguments"):
        mod.expressions.parse("min(1)")
    with pytest.raises(mod.expressions.ExpressionError, match="listed functions"):
        mod.expressions.parse("__import__('os').system('true')")


def test_expression_refuses_oversized_input():
    with pytest.raises(mod.expressions.ExpressionError, match="at most 400"):
        mod.expressions.parse("1 + " * 120 + "1")
    with pytest.raises(mod.expressions.ExpressionError, match="at most 200"):
        mod.expressions.parse("+".join(["1"] * 150))
    with pytest.raises(mod.expressions.ExpressionError, match="Write an expression"):
        mod.expressions.parse("   ")


def test_expression_runtime_domain_errors_are_refusals():
    with pytest.raises(mod.expressions.ExpressionError, match="undefined"):
        mod.expressions.evaluate("1 / 0", {})
    with pytest.raises(mod.expressions.ExpressionError, match="undefined"):
        mod.expressions.evaluate("log(0)", {})
    with pytest.raises(mod.expressions.ExpressionError, match="undefined"):
        mod.expressions.evaluate("exp(1000)", {})


def test_expression_missing_context_input_refuses_at_runtime():
    with pytest.raises(mod.expressions.ExpressionError, match="not available"):
        mod.expressions.evaluate("budget.used + 1", {})


def test_expression_src_requires_a_declared_source():
    with pytest.raises(mod.expressions.ExpressionError, match="No source"):
        mod.expressions.evaluate('src("ghost")', {}, {"lfo-1": 0.5})
    with pytest.raises(mod.expressions.ExpressionError, match="source id in quotes"):
        mod.expressions.parse("src(1)")


# ---------------------------------------------------------------------------
# Function feedback dictionary


def test_feedback_builds_the_documented_inputs():
    inputs = mod.feedback(
        program={
            "cycle": 2,
            "step": 1,
            "relation_count": 7,
            "plan": {"cycles": 3, "steps": [1, 2, 3]},
        },
        budget={
            "elapsed_seconds": 12.0,
            "operations_used": 4,
            "limits": {"max_operations": 20, "time_seconds": 600.0},
        },
        last_run={"options": {"duration": 380.0}, "status": "complete"},
        extra={
            "stagnant_cycles": 1,
            "relations_new_last_step": 2,
            "last_duration_seconds": 12.0,
            "last_listening_count": 3,
            "last_absences": 1,
            "last_record_age_seconds": 40.0,
        },
    )
    assert inputs["t"] == 12.0
    assert inputs["cycle"] == 2.0
    assert inputs["step"] == 1.0
    assert inputs["cycles"] == 3.0
    assert inputs["steps"] == 3.0
    assert inputs["stagnant_cycles"] == 1.0
    assert inputs["budget.used"] == 4.0
    assert inputs["budget.max"] == 20.0
    assert inputs["budget.elapsed"] == 12.0
    assert inputs["budget.window"] == 600.0
    assert inputs["relations.total"] == 7.0
    assert inputs["relations.new_last_step"] == 2.0
    # The run's own length, never the generation duration carried in its options.
    assert inputs["last.duration_seconds"] == 12.0
    assert inputs["last.listening_count"] == 3.0
    assert inputs["last.absences"] == 1.0
    assert inputs["last.record_age_seconds"] == 40.0
    assert inputs["last.status_ok"] == 1.0


def test_feedback_missing_evidence_reads_zero():
    assert mod.feedback() == {
        "t": 0.0,
        "cycle": 0.0,
        "step": 0.0,
        "cycles": 1.0,
        "steps": 1.0,
        "stagnant_cycles": 0.0,
        "budget.used": 0.0,
        "budget.max": 1.0,
        "budget.elapsed": 0.0,
        "budget.window": 1.0,
        "relations.total": 0.0,
        "relations.new_last_step": 0.0,
        "last.duration_seconds": 0.0,
        "last.listening_count": 0.0,
        "last.absences": 0.0,
        "last.record_age_seconds": 0.0,
        "last.status_ok": 0.0,
    }


def test_feedback_stagnation_ramp_expression():
    inputs = mod.feedback(extra={"stagnant_cycles": 2})
    value = mod.expressions.evaluate("clamp(stagnant_cycles / 3, 0, 1)", inputs)
    assert value == pytest.approx(2.0 / 3.0)


# ---------------------------------------------------------------------------
# Cosmic observations


def test_cosmic_normalized_and_value_fields():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    value, stale, basis = mod.cosmic_value(spec, {"normalized": 0.31}, now=None)
    assert value == pytest.approx(0.31)
    assert stale is False
    assert "solar_wind" in basis and "0.310" in basis

    ranged = mod.CosmicSource(
        id="c", signal_id="solar_wind", field="value", range_min=300.0, range_max=400.0
    )
    value, stale, basis = mod.cosmic_value(ranged, {"value": 350.0, "unit": "km/s"}, now=None)
    assert value == pytest.approx(0.5)
    assert stale is False
    assert "350 km/s" in basis


def test_cosmic_stale_by_confidence_holds_last_value():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    res = mod.cosmic_value(spec, {"normalized": 0.9, "confidence": "stale"}, now=None, previous=0.2)
    assert res.value == pytest.approx(0.2)
    assert res.stale is True
    assert res.status == "held"
    assert res.raw_input == pytest.approx(0.9)

    # Without previous value, stale input cannot be held or fabricated as fresh: it is skipped
    res_none = mod.cosmic_value(spec, {"normalized": 0.9, "confidence": "stale"}, now=None)
    assert res_none.value is None
    assert res_none.stale is True
    assert res_none.status == "skipped"
    assert "skipped" in res_none.basis


def test_cosmic_stale_by_age():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind", max_age_seconds=300.0)
    res = mod.cosmic_value(spec, {"normalized": 0.4, "timestamp": 1000.0}, now=1400.0, previous=0.2)
    assert res.stale is True
    assert res.value == pytest.approx(0.2)
    assert res.status == "held"
    assert "400s old" in res.basis


def test_cosmic_missing_reading_holds_and_says_so():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    res = mod.cosmic_value(spec, None, now=None, previous=0.7)
    assert res.value == pytest.approx(0.7)
    assert res.stale is True
    assert res.status == "held"
    assert "no reading retained" in res.basis

    # Without a previous valid output, missing observation produces null output with skipped status
    res_none = mod.cosmic_value(spec, None, now=None)
    assert res_none.value is None
    assert res_none.stale is True
    assert res_none.status == "skipped"
    assert "skipped" in res_none.basis


def test_cosmic_snapshot_without_measurement():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    res = mod.cosmic_value(spec, {"unit": "km/s"}, now=None)
    assert res.value is None
    assert res.stale is True
    assert res.status == "skipped"
    assert "no measurement" in res.basis


def test_cosmic_stale_refused_under_fresh_policy():
    # When hold_stale is False, stale input is NEVER treated as fresh: status is refused
    spec = mod.CosmicSource(id="c", signal_id="solar_wind", hold_stale=False)
    res = mod.cosmic_value(spec, {"normalized": 0.8, "confidence": "stale"}, now=None, previous=0.5)
    assert res.value is None
    assert res.stale is True
    assert res.status == "refused"
    assert res.reason == "stale-input"
    assert "refused" in res.basis


def test_cosmic_uncertainty_output_when_configured():
    # Uncertainty output is emitted only when explicitly configured, never labeled as measurement
    spec = mod.CosmicSource(
        id="c", signal_id="solar_wind", uncertainty_output=0.45, hold_stale=False
    )
    # Missing observation
    res = mod.cosmic_value(spec, None, now=None)
    assert res.value == pytest.approx(0.45)
    assert res.status == "uncertainty"
    assert "uncertainty output 0.450" in res.basis
    assert "observation" not in res.basis

    # Stale observation under fresh policy
    res_stale = mod.cosmic_value(spec, {"normalized": 0.8, "confidence": "stale"}, now=None)
    assert res_stale.value == pytest.approx(0.45)
    assert res_stale.status == "uncertainty"
    assert "uncertainty output" in res_stale.basis


def test_cosmic_future_timestamp_marked_invalid():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    # Observation with timestamp 1000s into the future
    res = mod.cosmic_value(spec, {"normalized": 0.5, "timestamp": 2000.0}, now=1000.0, previous=0.2)
    assert res.stale is True
    assert res.value == pytest.approx(0.2)
    assert res.status == "held"
    assert "future timestamp" in res.basis


def test_cosmic_nonfinite_values_skipped():
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    for nonfinite in (float("nan"), float("inf"), -float("inf"), True, False, "text"):
        res = mod.cosmic_value(spec, {"normalized": nonfinite}, now=None)
        assert res.value is None
        assert res.stale is True
        assert res.status == "skipped"


def test_cosmic_no_dispatch_across_engine_routing():
    # Verify no-dispatch behavior across direct run options, discovery options, gates, and parameter routes
    mod_plan = mod.Modulation(
        enabled=True,
        sources=[
            mod.CosmicSource(id="cosmo", signal_id="solar_wind"),
            mod.LFOSource(id="lfo1", waveform="sine", period_seconds=60.0),
        ],
        routes=[
            mod.Route(id="r_dur", source_id="cosmo", destination="generation.duration"),
            mod.Route(id="r_disc", source_id="cosmo", destination="discovery.count"),
            mod.Route(
                id="r_param", source_id="cosmo", destination="modulation.lfo1.period_seconds"
            ),
            mod.Route(id="r_gate", source_id="cosmo", destination="program.trigger", gate=0.5),
        ],
    )
    engine = mod.Engine(mod_plan)

    # Sample with no cosmic observation retained (None)
    samples = engine.sample(0.0, observations=None)
    cosmo_sample = next(s for s in samples if s["source_id"] == "cosmo")
    assert cosmo_sample["value"] is None
    assert cosmo_sample["status"] == "skipped"

    # 1. Run options apply: skipped receipt recorded, options untouched
    base_options = options()
    resolved, applied, skipped = engine.apply(base_options, samples)
    assert not any(a["destination"] == "generation.duration" for a in applied)
    skip_receipt = next(s for s in skipped if s["route_id"] == "r_dur")
    assert "no dispatch" in skip_receipt["reason"]
    assert resolved.duration == base_options.duration

    # 2. Discovery options apply: skipped receipt recorded
    disc_data = {"count": 3}
    _, disc_applied, disc_skipped = engine.apply_discovery(disc_data, samples)
    assert not any(a["destination"] == "discovery.count" for a in disc_applied)
    disc_skip = next(s for s in disc_skipped if s["route_id"] == "r_disc")
    assert "no dispatch" in disc_skip["reason"]

    # 3. Parameter routes: lfo1.period_seconds untouched
    assert "lfo1" not in engine._overrides

    # 4. Program gates: gate route does not open
    gates = engine.gates(samples)
    assert "program.trigger" not in gates


# ---------------------------------------------------------------------------
# Engine


def lfo_modulation(routes):
    return mod.Modulation(
        enabled=True,
        sources=[mod.LFOSource(id="lfo-1", waveform="sine", period_seconds=60.0)],
        routes=routes,
    )


def test_engine_samples_in_declared_order_and_keeps_history():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[
                mod.LFOSource(id="lfo-1", waveform="saw", period_seconds=60.0),
                mod.RandomSource(id="rand-1", seed=1),
            ],
            routes=[],
        )
    )
    samples = engine.sample(0.0, 2, 3)
    assert [sample["source_id"] for sample in samples] == ["lfo-1", "rand-1"]
    assert samples[0]["cycle"] == 2 and samples[0]["step"] == 3
    assert samples[0]["value"] == pytest.approx(0.0)
    for _ in range(mod.MAX_HISTORY + 5):
        engine.sample(0.0, 0, 0)
    assert len(engine.history) == mod.MAX_HISTORY
    assert len(engine.last) == 2


def test_engine_step_ordinal():
    engine = mod.Engine(mod.Modulation(), steps_per_cycle=4)
    assert engine.step_ordinal(2, 3) == 11.0


def test_engine_inactive_without_enabled_or_routes():
    disabled = mod.Engine(
        mod.Modulation(
            sources=[mod.LFOSource(id="l")],
            routes=[mod.Route(id="r1", source_id="l", destination="listening.seconds")],
        )
    )
    assert disabled.active is False
    enabled = mod.Engine(
        lfo_modulation([mod.Route(id="r1", source_id="lfo-1", destination="listening.seconds")])
    )
    assert enabled.active is True


def test_engine_applies_one_route_and_reports_the_change():
    engine = mod.Engine(
        lfo_modulation([mod.Route(id="r1", source_id="lfo-1", destination="listening.seconds")])
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, skipped = engine.apply(options(), samples)
    assert resolved.source.seconds == pytest.approx(60.0)
    assert resolved is not None and skipped == []
    assert applied == [
        {"destination": "listening.seconds", "from": 10.0, "to": 60.0, "routes": ["r1"]}
    ]


def test_engine_choice_route_sets_source_and_label():
    engine = mod.Engine(
        lfo_modulation(
            [
                mod.Route(
                    id="r1",
                    source_id="lfo-1",
                    destination="source.ref",
                    options=["b" * 64],
                )
            ]
        )
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, _ = engine.apply(options(), samples, labels={"b" * 64: "Stream"})
    assert resolved.source.ref == "b" * 64
    assert resolved.source.label == "Stream"
    assert applied[0]["to"] == "b" * 64


def test_engine_switch_routes_change_attention():
    engine = mod.Engine(
        lfo_modulation(
            [
                mod.Route(id="r1", source_id="lfo-1", destination="attention.seek_contrast"),
                mod.Route(
                    id="r2", source_id="lfo-1", destination="listening.specialist.transcribe"
                ),
            ]
        )
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, _ = engine.apply(options(), samples)
    assert resolved.attention["seek_contrast"] is True
    assert "transcribe" in resolved.source.specialist_tasks
    kinds = {change["destination"]: change for change in applied}
    assert kinds["attention.seek_contrast"]["from"] is False
    assert kinds["listening.specialist.transcribe"]["to"] is True


def test_engine_generation_switch_needs_plan_permission():
    engine = mod.Engine(
        lfo_modulation([mod.Route(id="r1", source_id="lfo-1", destination="generation.enabled")])
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, skipped = engine.apply(options(), samples, plan={"allow_generation": True})
    assert resolved.generation == "listening"
    assert skipped == [] and applied

    resolved, applied, skipped = engine.apply(options(), samples, plan={"allow_generation": False})
    assert resolved.generation == "off"
    assert applied == []
    assert skipped == [
        {
            "route_id": "r1",
            "destination": "generation.enabled",
            "reason": "generation is not permitted by this plan",
        }
    ]


def test_engine_generation_routes_follow_the_permission():
    engine = mod.Engine(
        lfo_modulation([mod.Route(id="r1", source_id="lfo-1", destination="generation.duration")])
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, skipped = engine.apply(
        options(generation="listening", generation_model="medium"),
        samples,
        plan={"allow_generation": True},
    )
    assert resolved.duration == pytest.approx(380.0)
    assert skipped == []
    resolved, applied, skipped = engine.apply(
        options(generation="listening"), samples, plan={"allow_generation": False}
    )
    assert resolved.duration == pytest.approx(10.0)
    assert applied == [] and len(skipped) == 1


def test_engine_validator_refusal_falls_back_per_field():
    engine = mod.Engine(
        lfo_modulation([mod.Route(id="r1", source_id="lfo-1", destination="generation.duration")])
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, refused = engine.apply(
        options(generation="listening", generation_model="synth-additive"),
        samples,
        plan={
            "allow_generation": True,
            # T7: the deployment's admitted range arrives with the plan from
            # GERM's catalog; the hardcoded table is gone.
            "generator_range": {"min_duration": 0.1, "max_duration": 30.0},
        },
    )
    assert resolved.duration == pytest.approx(10.0)
    assert applied == []
    assert refused and "admitted range" in refused[0]["reason"]
    assert refused[0]["destination"] == "generation.duration"


def test_engine_combines_numbers_by_sum_and_choice_last_wins():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="l1", waveform="saw", period_seconds=60.0)],
            routes=[
                mod.Route(id="r1", source_id="l1", destination="listening.seconds"),
                mod.Route(
                    id="r2",
                    source_id="l1",
                    destination="listening.seconds",
                    amount=0.0,
                    offset=1.0,
                ),
            ],
        )
    )
    samples = engine.sample(15.0, 0, 0)
    resolved, applied, _ = engine.apply(options(), samples)
    assert resolved.source.seconds == pytest.approx(60.0)

    chooser = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="l1", waveform="saw", period_seconds=60.0)],
            routes=[
                mod.Route(
                    id="r1",
                    source_id="l1",
                    destination="listening.route_preset",
                    options=["basic", "deep", "granular"],
                ),
                mod.Route(
                    id="r2",
                    source_id="l1",
                    destination="listening.route_preset",
                    options=["contrast"],
                ),
            ],
        )
    )
    resolved, applied, _ = chooser.apply(options(), samples)
    assert resolved.source.route_preset == "contrast"


def test_engine_gates_edge_detection():
    engine = mod.Engine(
        lfo_modulation(
            [
                mod.Route(
                    id="r1",
                    source_id="lfo-1",
                    destination="program.trigger",
                    edge="rising",
                )
            ]
        )
    )
    low = [{"source_id": "lfo-1", "value": 0.1, "basis": "", "stale": False}]
    high = [{"source_id": "lfo-1", "value": 0.9, "basis": "", "stale": False}]
    assert engine.gates(low)["trigger"] is False
    assert engine.gates(low)["trigger"] is False
    assert engine.gates(high)["trigger"] is True
    assert engine.gates(high)["trigger"] is False


def test_engine_stop_gate_holds_for_two_samples():
    engine = mod.Engine(
        lfo_modulation(
            [
                mod.Route(
                    id="r1",
                    source_id="lfo-1",
                    destination="program.stop",
                    hold_samples=2,
                )
            ]
        )
    )
    high = [{"source_id": "lfo-1", "value": 0.9, "basis": "", "stale": False}]
    first = engine.gates(high)
    assert first["stop"] is False
    assert engine.gates(high)["stop"] is True


def test_engine_interval_route():
    engine = mod.Engine(
        lfo_modulation(
            [mod.Route(id="r1", source_id="lfo-1", destination="program.interval_seconds")]
        )
    )
    half = [{"source_id": "lfo-1", "value": 0.5, "basis": "", "stale": False}]
    assert engine.gates(half)["interval_seconds"] == pytest.approx(1800.0)


def test_engine_agent_function_evaluates_feedback():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[
                mod.AgentSource(
                    id="agent-1",
                    kind="function",
                    expression="clamp(1 - relations.new_last_step / 3, 0, 1)",
                )
            ],
            routes=[],
        )
    )
    samples = engine.sample(0.0, 0, 0, inputs=mod.feedback(extra={"relations_new_last_step": 2}))
    assert samples[0]["value"] == pytest.approx(1.0 - 2.0 / 3.0, abs=1e-6)
    assert samples[0]["stale"] is False
    assert samples[0]["basis"].startswith("function")


def test_engine_agent_holds_between_decisions():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[
                mod.AgentSource(
                    id="agent-1",
                    kind="function",
                    expression="budget.used",
                    every_n_steps=2,
                )
            ],
            routes=[],
        )
    )
    inputs = mod.feedback(budget={"operations_used": 4})
    first = engine.sample(0.0, 0, 0, inputs=inputs)
    held = engine.sample(0.0, 0, 1, inputs=inputs)
    due = engine.sample(0.0, 0, 2, inputs=inputs)
    assert held[0]["value"] == first[0]["value"]
    assert "held between evaluations" in held[0]["basis"]
    assert "held between decisions" not in due[0]["basis"]


def test_engine_agent_refused_expression_falls_back():
    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.AgentSource(id="agent-1", kind="function", expression="budget.used")],
            routes=[],
        )
    )
    samples = engine.sample(0.0, 0, 0, inputs={})
    assert samples[0]["value"] == pytest.approx(0.5)
    assert samples[0]["stale"] is True
    assert "expression refused" in samples[0]["basis"]


def test_engine_cosmic_reader_is_injected():
    def reader(signal_id, mode):
        assert mode == "live"
        return {"normalized": 0.42}

    engine = mod.Engine(
        mod.Modulation(
            enabled=True,
            sources=[mod.CosmicSource(id="c", signal_id="solar_wind")],
            routes=[],
        ),
        cosmic_reader=reader,
    )
    samples = engine.sample(0.0, 0, 0)
    assert samples[0]["value"] == pytest.approx(0.42)
    assert samples[0]["stale"] is False


def test_engine_snapshot_shape():
    engine = mod.Engine(lfo_modulation([]), program_id="prog-1")
    engine.sample(15.0, 0, 0)
    snapshot = engine.snapshot()
    assert snapshot["program_id"] == "prog-1"
    assert snapshot["enabled"] is True
    assert len(snapshot["samples"]) == 1
    assert len(snapshot["history"]) == 1


# ---------------------------------------------------------------------------
# Destination catalog


def test_catalog_contract_and_shapes():
    listing = mod.catalog({"listening.route_preset": ["basic", "deep"]})
    assert listing["contract"] == "listeningstackweb/modulation-catalog/v1"
    by_id = {entry["id"]: entry for entry in listing["destinations"]}
    assert by_id["listening.seconds"]["shape"] == "number"
    assert by_id["listening.seconds"]["min"] == 1 and by_id["listening.seconds"]["max"] == 60
    assert by_id["listening.seconds"]["integer"] is False
    assert by_id["generation.steps"]["integer"] is True
    assert by_id["program.trigger"]["shape"] == "gate"
    assert by_id["listening.route_preset"]["options"] == ["basic", "deep"]
    assert by_id["generation.direction"]["shape"] == "text"
    assert "listening.specialist.transcribe" in by_id
    assert "attention.widen_field" in by_id


# ---------------------------------------------------------------------------
# Shared fixture vectors stay honest


def test_vector_contract_lfo():
    for entry in VECTORS["lfo"]:
        spec = mod.LFOSource.model_validate(entry["spec"])
        for case in entry["cases"]:
            value, _ = mod.lfo_value(spec, case["seconds"], case["steps"])
            assert value == pytest.approx(case["value"], abs=1e-9)


def test_vector_contract_sequencer():
    for entry in VECTORS["sequencer"]:
        spec = mod.SequencerSource.model_validate(entry["spec"])
        for case in entry["cases"]:
            value, _ = mod.sequencer_value(spec, case["seconds"], case["steps"])
            assert value == pytest.approx(case["value"], abs=1e-9)


def test_vector_contract_curve_and_slew():
    for case in VECTORS["curve"]:
        assert mod.curve_value(case["curve"], case["value"]) == pytest.approx(
            case["result"], abs=1e-9
        )
    for case in VECTORS["slew"]:
        result = mod.slew_value(case["previous"], case["target"], case["dt"], case["seconds"])
        assert result == pytest.approx(case["result"], abs=1e-9)


def test_vector_contract_mapping():
    for case in VECTORS["mapping"]:
        destination = mod.Destination(
            id=case["destination"]["id"],
            shape=case["destination"]["shape"],
            group=case["destination"]["group"],
            label=case["destination"]["label"],
            minimum=case["destination"].get("min", 0.0),
            maximum=case["destination"].get("max", 1.0),
            step=case["destination"].get("step"),
            integer=case["destination"].get("integer", False),
        )
        route = mod.Route.model_validate(case["route"])
        result = mod.map_value(route, case["value"], destination, base=case["base"])
        assert result == pytest.approx(case["result"], abs=1e-9)


# ---------------------------------------------------------------------------
# Modulating modulators (M5) — depth one


def modulated_pair(modulator_first=True):
    lfo_1 = mod.LFOSource(id="lfo-1", waveform="sine", period_seconds=60.0)
    lfo_2 = mod.LFOSource(id="lfo-2", waveform="sine", period_seconds=60.0)
    route = mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.period_seconds")
    sources = [lfo_1, lfo_2] if modulator_first else [lfo_2, lfo_1]
    return mod.Modulation(
        enabled=True,
        sources=sources,
        routes=[route],
    )


def test_parameter_destination_is_a_valid_route():
    plan = modulated_pair()
    assert plan.routes[0].destination == "modulation.lfo-2.period_seconds"


def test_parameter_route_refuses_unknown_source_or_param():
    with pytest.raises(ValueError, match="names no source"):
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1")],
            routes=[mod.Route(id="r1", source_id="lfo-1", destination="modulation.ghost.phase")],
        )
    with pytest.raises(ValueError, match="no modulatable parameter"):
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1")],
            routes=[mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-1.seed")],
        )
    with pytest.raises(ValueError, match="does not currently use"):
        mod.Modulation(
            enabled=True,
            sources=[
                mod.LFOSource(id="lfo-1"),
                mod.LFOSource(id="lfo-2", period_seconds=None, period_steps=4.0),
            ],
            routes=[
                mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.period_seconds")
            ],
        )


def test_depth_one_forbids_a_modulated_source_from_modulating():
    with pytest.raises(ValueError, match="cannot modulate"):
        mod.Modulation(
            enabled=True,
            sources=[mod.LFOSource(id="lfo-1"), mod.LFOSource(id="lfo-2")],
            routes=[
                mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.phase"),
                mod.Route(id="r2", source_id="lfo-2", destination="modulation.lfo-1.phase"),
            ],
        )
    # A modulated source may still route normally onto run options; depth one
    # forbids only a parameter chain of length two.
    assert mod.Modulation(
        enabled=True,
        sources=[mod.LFOSource(id="lfo-1"), mod.LFOSource(id="lfo-2")],
        routes=[
            mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.phase"),
            mod.Route(id="r2", source_id="lfo-2", destination="listening.seconds"),
        ],
    )


def test_parameter_override_applies_in_the_same_sample():
    engine = mod.Engine(modulated_pair(modulator_first=True))
    samples = engine.sample(15.0, 0, 0)
    # lfo-1 at phase 0.25 says 1.0; set-mapping resolves lfo-2's period to the
    # top of its range before lfo-2 is evaluated in the same sample.
    target = next(s for s in samples if s["source_id"] == "lfo-2")
    assert "period 86400s" in target["basis"]
    assert engine.last_parameter_changes == [
        {
            "destination": "modulation.lfo-2.period_seconds",
            "from": 60.0,
            "to": pytest.approx(86400.0, rel=1e-6),
            "routes": ["r1"],
        }
    ]


def test_parameter_override_reaches_a_later_sample():
    engine = mod.Engine(modulated_pair(modulator_first=False))
    first = engine.sample(15.0, 0, 0)
    target = next(s for s in first if s["source_id"] == "lfo-2")
    assert "period 60s" in target["basis"]  # declared before its modulator
    second = engine.sample(16.0, 0, 1)
    target = next(s for s in second if s["source_id"] == "lfo-2")
    assert "period 86400s" in target["basis"]


def test_parameter_override_quantizes_integers():
    plan = mod.Modulation(
        enabled=True,
        sources=[
            mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95),
            mod.AgentSource(id="agent-1", kind="function", expression="budget.used"),
        ],
        routes=[
            mod.Route(id="r1", source_id="lfo-1", destination="modulation.agent-1.every_n_steps")
        ],
    )
    engine = mod.Engine(plan)
    engine.sample(0.0, 0, 0, inputs=mod.feedback(budget={"operations_used": 4}))
    change = engine.last_parameter_changes[0]
    assert change["to"] == 8  # integer, clamped to the parameter's range
    assert change["destination"] == "modulation.agent-1.every_n_steps"


def test_apply_ignores_parameter_routes():
    from khipu.control import RunOptions

    plan = mod.Modulation(
        enabled=True,
        sources=[
            mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95),
            mod.LFOSource(id="lfo-2", waveform="sine", period_seconds=60.0),
        ],
        routes=[
            mod.Route(id="r1", source_id="lfo-1", destination="modulation.lfo-2.phase"),
            mod.Route(id="r2", source_id="lfo-1", destination="listening.seconds"),
        ],
    )
    engine = mod.Engine(plan)
    samples = engine.sample(0.0, 0, 0)
    resolved, applied, skipped = engine.apply(
        RunOptions(
            source={
                "kind": "library",
                "ref": "a" * 64,
                "label": "Rain",
                "model_id": "instruct",
                "route_preset": "basic",
            }
        ),
        samples,
    )
    assert [change["destination"] for change in applied] == ["listening.seconds"]
    assert engine.last_parameter_changes[0]["destination"] == "modulation.lfo-2.phase"


def test_sequencer_swing_is_modulatable():
    plan = mod.Modulation(
        enabled=True,
        sources=[
            mod.LFOSource(id="lfo-1", waveform="square", pulse_width=0.95),
            mod.SequencerSource(id="seq-1", values=[0.0, 1.0]),
        ],
        routes=[mod.Route(id="r1", source_id="lfo-1", destination="modulation.seq-1.swing")],
    )
    engine = mod.Engine(plan)
    engine.sample(0.0, 0, 0)
    assert engine._overrides["seq-1"]["swing"] == pytest.approx(0.5)


def test_a_future_timestamp_keeps_its_own_reason():
    """An observation from the future is invalid, not merely old."""
    spec = mod.CosmicSource(id="c", signal_id="solar_wind")
    held = mod.cosmic_value(
        spec, {"normalized": 0.5, "timestamp": 2000.0}, now=1000.0, previous=0.2
    )
    assert held.status == "held"
    assert held.reason == "invalid-input"
    assert "future timestamp" in held.basis

    refused = mod.cosmic_value(
        mod.CosmicSource(id="c", signal_id="solar_wind", hold_stale=False),
        {"normalized": 0.5, "timestamp": 2000.0},
        now=1000.0,
    )
    assert refused.value is None
    assert refused.status == "refused"
    assert refused.reason == "invalid-input"


def test_the_uncertainty_field_the_interface_offers_is_in_the_schema():
    """A control the operator can set must be a field the contract admits."""
    schema = mod.CosmicSource.model_json_schema()
    assert "uncertainty_output" in schema["properties"]
