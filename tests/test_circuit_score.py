"""A score for circuits: a LISTENING.md whose policy block names the stations, the rules and the bounds."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from khipu.circuit_score import (
    ScoreError,
    as_station_rules,
    check_sources,
    compile_score,
    run_options,
)
from khipu.run_contracts import RunOptions

ROOT = Path(__file__).resolve().parents[1]
PROPOSED = ROOT / "scores/proposed/open-microphones-circuit/LISTENING.md"


def written(tmp_path, **changes):
    """The proposed score with fields of its policy block changed."""
    raw = PROPOSED.read_text(encoding="utf-8")
    head, _, rest = raw.partition("```khipu-circuit-v1\n")
    block, _, tail = rest.partition("\n```")
    policy = json.loads(block)
    for key, value in changes.items():
        if value is None:
            policy.pop(key, None)
        else:
            policy[key] = value
    path = tmp_path / "LISTENING.md"
    path.write_text(
        head + "```khipu-circuit-v1\n" + json.dumps(policy, indent=2) + "\n```" + tail,
        encoding="utf-8",
    )
    return path


def test_the_proposed_score_compiles_to_a_valid_run():
    score, orientation, digests = compile_score(PROPOSED)
    assert score.purpose == "publication" and len(score.stations) == 5
    assert "partial evidence" in orientation and "khipu-circuit-v1" not in orientation
    assert all(len(value) == 64 for value in digests.values())
    options = run_options(score, digests)
    run = RunOptions.model_validate(options)
    assert (
        run.source.kind == "radio"
        and run.source.ref == "locustream_1010"
        and run.source.max_new_tokens == 640
    )
    assert (
        run.decision.enabled
        and run.decision.provider_id == "akouo"
        and run.decision.limits.max_steps == 12
    )
    rules = as_station_rules(options)
    assert rules.pattern == "daylight" and rules.session_windows == 40 and rules.max_depth == 1
    assert (
        rules.score.policy_sha256 == digests["policy_sha256"]
        and rules.score.purpose == "publication"
    )
    assert run.retention_mode == "do_not_preserve" and run.reasoning is False


def test_the_policy_digest_follows_the_policy_and_not_the_prose(tmp_path):
    _, _, first = compile_score(PROPOSED)
    same = tmp_path / "same.md"
    same.write_text(
        PROPOSED.read_text().replace("Say what cannot be", "Say plainly what cannot be")
    )
    assert same.read_text() != PROPOSED.read_text()
    _, _, reworded = compile_score(same)
    assert reworded["policy_sha256"] == first["policy_sha256"]
    assert reworded["orientation_sha256"] != first["orientation_sha256"]
    assert reworded["score_sha256"] != first["score_sha256"]
    changed = written(
        tmp_path,
        bounds={"max_steps": 12, "max_relistens": 4, "max_generations": 2, "session_windows": 41},
    )
    assert compile_score(changed)[2]["policy_sha256"] != first["policy_sha256"]
    # A default written out and a default left out are one policy.
    explicit = written(
        tmp_path,
        decider={
            "provider_id": "akouo",
            "allowed_actions": ["stop", "relisten", "switch_source", "generate"],
            "fallback_provider_id": None,
        },
    )
    assert compile_score(explicit)[2]["policy_sha256"] == first["policy_sha256"]


def test_a_local_score_takes_only_stations_khipu_offers(tmp_path):
    # A candidate microphone: its terms allow analysis, and Khipu does not offer it until admitted.
    candidate = written(tmp_path, purpose="local", stations=["locustream_1010", "locustream_814"])
    with pytest.raises(ScoreError, match="does not offer yet"):
        check_sources(compile_score(candidate)[0])
    check_sources(
        compile_score(written(tmp_path, purpose="local", stations=["locustream_1010", "dublab"]))[0]
    )


def test_a_score_for_publication_takes_only_admitted_sources(tmp_path):
    for stations, words in (
        (["locustream_1010", "wnyc"], "have not been read"),
        (["kexp"], "do not allow"),
        (["no_such_station"], "not in the source registry"),
    ):
        score, _, _ = compile_score(written(tmp_path, stations=stations))
        with pytest.raises(ScoreError, match=words):
            check_sources(score)
    # For local analysis an unchecked station may be heard, and a refused one may not.
    local, _, digests = compile_score(
        written(tmp_path, purpose="local", stations=["locustream_1010", "wnyc"])
    )
    assert [s.id for s in check_sources(local)] == ["locustream_1010", "wnyc"]
    assert run_options(local, digests)["circuit"]["score"]["purpose"] == "local"
    refused, _, _ = compile_score(written(tmp_path, purpose="local", stations=["somafm_lush"]))
    with pytest.raises(ScoreError, match="permission"):
        check_sources(refused)


@pytest.mark.parametrize(
    "changes, words",
    [
        ({"contract": "khipu/circuit-score/v2"}, "not a valid circuit score"),
        ({"stations": []}, "not a valid circuit score"),
        ({"stations": ["locustream_1010", "locustream_1010"]}, "named twice"),
        ({"rules": {"dwell_min": 3, "dwell_max": 2}}, "dwell_max"),
        ({"bounds": {"max_steps": 65}}, "not a valid circuit score"),
        ({"unknown": 1}, "not a valid circuit score"),
        ({"decider": {"provider_id": "akouo", "fallback_provider_id": "akouo"}}, "fallback"),
    ],
)
def test_a_score_that_is_not_one_is_refused_with_the_reason(tmp_path, changes, words):
    with pytest.raises(ScoreError, match=words):
        compile_score(written(tmp_path, **changes))


def test_a_file_without_one_block_or_without_words_is_not_a_score(tmp_path):
    bare = tmp_path / "bare.md"
    bare.write_text("# A score\n\nNo block here.\n")
    with pytest.raises(ScoreError, match="exactly one"):
        compile_score(bare)
    block = PROPOSED.read_text().split("```khipu-circuit-v1", 1)[1]
    wordless = tmp_path / "wordless.md"
    wordless.write_text("```khipu-circuit-v1" + block)
    with pytest.raises(ScoreError, match="no orientation"):
        compile_score(wordless)


def test_the_script_prints_digests_and_refuses_with_the_reason(tmp_path):
    script = ROOT / "scripts/circuit_score.py"
    ok = subprocess.run(
        [sys.executable, str(script), str(PROPOSED), "--options"], capture_output=True, text=True
    )
    assert ok.returncode == 0, ok.stderr
    value = json.loads(ok.stdout)
    assert value["options"]["circuit"]["score"]["policy_sha256"] == value["policy_sha256"]
    bad = subprocess.run(
        [sys.executable, str(script), str(written(tmp_path, stations=["wnyc"]))],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 1 and "refused:" in bad.stderr and "have not been read" in bad.stderr


def test_a_chain_says_which_score_set_it(tmp_path):
    from test_circuit import radio_world

    runner, source, calls, heard, puts, policy = radio_world(tmp_path, ["fragment"])
    score, _, digests = compile_score(PROPOSED)
    policy["circuit"]["score"] = run_options(score, digests)["circuit"]["score"]
    result = runner.follow("akm_1", source, policy=policy)
    assert result["circuit"]["rules"]["score"]["policy_sha256"] == digests["policy_sha256"]
    assert result["circuit"]["rules"]["score"]["title"] == "open microphones, a circuit"


def test_a_score_may_name_a_memory_rest_and_one_that_does_not_keeps_its_digest(tmp_path):
    """For a session the loom's supervisor drives (14 November 2026): the rest is the score's,
    read by the supervisor; a score written before the field existed compiles to the same policy."""
    plain = compile_score(written(tmp_path))[2]["policy_sha256"]
    assert plain == compile_score(PROPOSED)[2]["policy_sha256"]
    (tmp_path / "rest").mkdir()
    score, _, digests = compile_score(written(tmp_path / "rest", memory_rest={"max_swap_mb": 8192}))
    assert score.memory_rest.max_swap_mb == 8192 and score.memory_rest.max_pressure_level == 2
    assert score.memory_rest.give_up_minutes == 60 and digests["policy_sha256"] != plain
    (tmp_path / "bad").mkdir()
    with pytest.raises(ScoreError):
        compile_score(
            written(tmp_path / "bad", memory_rest={"max_swap_mb": 8192, "max_pressure_level": 4})
        )
