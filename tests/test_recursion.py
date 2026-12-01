"""Recursive listening in a session: offered moves, a decider, fallbacks, and the record."""

import json

import pytest
import test_sessions
from test_sessions import heard, order, run

from khipu import decision_exercises, sessions

# The session fixtures, shared with test_sessions.py.
world = test_sessions.world


def decider(world, choose, *, provider="akouo", fail=(), changed=False):
    """Oída's routing jobs, answered at once: `choose(candidates)` picks a candidate id."""
    previous = world.control.call
    asked = []

    def call(owner, path, payload=None, **kwargs):
        if path == "/reasoning/workspace/routing/jobs":
            settings = payload["settings"]
            asked.append(dict(provider=settings["provider_id"], request=payload))
            if settings["provider_id"] in fail:
                return dict(status="failed", error=f"{settings['provider_id']} is not available")
            candidates = payload["context"]["candidates"]
            pick = choose(candidates)
            chosen = next(c for c in candidates if c["id"] == pick)
            arguments = dict(chosen["arguments"], reasoning="Because it was heard so.")
            if changed:
                arguments["source_key"] = "somewhere-else"
            return dict(status="complete", result=dict(
                status="complete", action=chosen["action"], provider_id=settings["provider_id"],
                proposal=dict(candidate_id=chosen["id"], arguments=arguments, actual_model=None),
            ))  # fmt: skip
        if path == "/api/acoustic/query":
            return {"results": []}
        return previous(owner, path, payload, **kwargs)

    world.control.call = call
    world.sessions.decision_sleep = lambda _s: None
    return asked


def radio(world, recursion, **timing):
    a, b = world.stations
    return order(
        sources=dict(radio=dict(stations=[a, b])),
        hearing=dict(station=dict(stay_seconds=10_000)),
        timing=timing or dict(form="bounded", sounds=3),
        recursion=recursion,
    )


def test_recursion_on_and_off_give_different_chains_and_the_record_explains_each_move(world):
    a, b = world.stations
    original = world.control.listen

    def listen(source, *, operation_id):
        world.clock.now += 70
        return original(source, operation_id=operation_id)

    world.control.listen = listen
    # Off: the stay (a long one) holds the station, and no decider is asked.
    off = run(world, radio(world, dict(enabled=False), form="bounded", hours=0.05))
    assert [r for _k, r, _s, _n in heard(world)] == [a, a, a]
    asked = decider(world, lambda cs: next(c["id"] for c in cs if c["id"].startswith("station_")))
    world.seen.clear()
    on = run(world, radio(world, dict(enabled=True, decider="akouo")))
    assert asked and all(q["provider"] == "akouo" for q in asked)
    refs = [r for _k, r, _s, _n in heard(world)]
    assert refs == [a, b, a]  # every decision left the station, as the decider chose
    assert on["sounds"] == 3 and on["end"] == "sounds_heard"
    records = world.sessions.decisions(on["id"])
    assert len(records) == on["decisions"] >= 3
    first = records[0]
    assert first["contract"] == "khipu/decision-record/v1" and first["chosen"] == "station_0"
    assert {c["id"] for c in first["offered"]} >= {"fragment", "station_0"}
    assert first["decider"] == dict(kind="router", provider="akouo", model=None, fallback_from=None)
    assert first["context"]["digest"].startswith("sha256:") and first["record"] == "akm_run"
    assert any(n["move"] == "relisten" for n in first["not_offered"])
    assert records[0]["outcome"]["source"] == "radio:" + b  # what the next window came to
    # The request named the station as the moves do, so staying and leaving can be told apart.
    sent = asked[0]["request"]["context"]
    assert (
        sent["circuit"]["source_key"] == a and sent["candidates"][0]["arguments"]["source_key"] == a
    )
    assert off["decisions"] == 0 and world.sessions.decisions(off["id"]) == []


def test_a_decider_that_fails_falls_back_to_akouo_and_then_to_the_fixed_rotation(world):
    asked = decider(world, lambda cs: cs[-1]["id"], fail=("local_ecology",))
    world.sessions.planner_admission = lambda: dict(result_sha256="0" * 64)
    value = run(
        world, radio(world, dict(enabled=True, decider="local_planner"), form="bounded", sounds=2)
    )
    first = world.sessions.decisions(value["id"])[0]
    assert (
        first["decider"]["provider"] == "akouo"
        and first["decider"]["fallback_from"] == "local_ecology"
    )
    assert first["tried"][0]["provider"] == "local_ecology"
    assert [q["provider"] for q in asked[:2]] == ["local_ecology", "akouo"]
    # With Oída unable to decide at all, the session keeps its fixed rotation and says so.
    decider(world, lambda cs: cs[0]["id"], fail=("akouo",))
    fixed = run(world, radio(world, dict(enabled=True), form="bounded", sounds=2))
    record = world.sessions.decisions(fixed["id"])[0]
    assert record["decider"] == dict(kind="fixed", provider=None, model=None, fallback_from="akouo")
    assert record["chosen"] is None and fixed["end"] == "sounds_heard"


def test_an_answer_that_changes_a_moves_arguments_is_refused(world):
    decider(world, lambda cs: cs[0]["id"], changed=True)
    value = run(world, radio(world, dict(enabled=True), form="bounded", sounds=1))
    record = world.sessions.decisions(value["id"])[0]
    assert record["chosen"] is None and record["decider"]["kind"] == "fixed"
    assert "changed a move's arguments" in record["tried"][0]["error"]


def test_so_many_files_of_the_pool_chosen_by_the_decider_and_a_window_heard_again(
    world, monkeypatch
):
    previous = world.control.call

    def options_with_modes(owner, path, payload=None, **kwargs):
        if path == "/listening/options":
            value = previous(owner, path, payload, **kwargs)
            value["controls"] = dict(
                modes=["musical-aesthetic-listening", "ecological-posthuman-listening"]
            )
            return value
        return previous(owner, path, payload, **kwargs)

    world.control.call = options_with_modes
    picks = iter(["relisten_0", "next"])
    decider(world, lambda cs: next(picks, cs[0]["id"]))
    value = run(world, order(
        selection=dict(mode="count", count=2, order="decider"), hearing=dict(file=dict(mode="first")),
        timing=dict(form="open"), recursion=dict(enabled=True, decider="akouo"),
    ))  # fmt: skip
    assert value["end"] == "sounds_heard" and value["files_heard"] == 2
    windows = [(s.ref, s.listening_mode) for s in world.seen]
    # The first file, the same window heard again through the chosen mode, then the next file.
    assert windows[0][0] == windows[1][0] and windows[1][1] == "musical-aesthetic-listening"
    assert windows[2][0] != windows[0][0] and len(windows) == 3
    offered = {c["id"] for c in world.sessions.decisions(value["id"])[0]["offered"]}
    assert {"next", "relisten_0"} <= offered


def test_a_persons_account_stays_out_of_the_workspaces_context_unless_allowed(world, monkeypatch):
    from khipu.agent_access import AgentAccess

    previous = world.control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/api/records/akm_person":
            return {"record": {"auditum": {"listenings": [{"listener_type": "human"}]}}}
        if path == "/api/records/akm_machine":
            return {"record": {"auditum": {"listenings": [{"listener_type": "agent"}]}}}
        return previous(owner, path, payload, **kwargs)

    world.control.call = call
    value = dict(moves=[])
    related = ["akm_person", "akm_machine"]
    assert world.sessions._comparisons(value, "akm_now", "workspace", related) == ["akm_machine"]
    access = AgentAccess(world.tmp / "station" / "agents")
    access.update({"persons_notes": True}, 0)
    assert world.sessions._comparisons(value, "akm_now", "workspace", related) == related


def test_a_person_marks_a_decision_and_the_export_reads_back_as_the_record_holds(world):
    decider(world, lambda cs: next(c["id"] for c in cs if c["id"].startswith("station_")))
    value = run(world, radio(world, dict(enabled=True), form="bounded", sounds=2))
    records = world.sessions.decisions(value["id"])
    kept = world.sessions.mark(records[0]["id"], "kept")
    assert kept["mark"]["mark"] == "kept" and kept["mark"]["by"] == "person"
    other = world.sessions.mark(records[1]["id"], "would_choose", "fragment")
    assert other["mark"]["candidate"] == "fragment"
    with pytest.raises(sessions.SessionError, match="offered candidates"):
        world.sessions.mark(records[1]["id"], "would_choose", "nowhere")
    with pytest.raises(sessions.SessionError, match="kept or would_choose"):
        world.sessions.mark(records[1]["id"], "loved")
    exported = world.sessions.export_decisions(session=value["id"])
    assert exported["lines"] == len(records) and exported["with_accounts"] is False
    target = world.tmp / "station" / "exports" / exported["name"]
    assert target.stat().st_mode & 0o777 == 0o600
    lines = [json.loads(line) for line in target.read_text().splitlines()]
    assert [line["decision"]["id"] for line in lines] == [r["id"] for r in records]
    assert lines[0]["mark"]["mark"] == "kept" and lines[0]["context"]["candidates"]
    assert all("account" not in line for line in lines)
    assert "audio" not in target.read_text().lower().replace("audio_model", "")


def test_the_local_planner_decides_only_after_the_owner_admits_a_passing_result(world):
    raw = radio(world, dict(enabled=True, decider="local_planner"))
    with pytest.raises(sessions.SessionError, match="admits it here"):
        world.sessions.prepare(raw)
    value = decision_exercises.load()
    good = {e["id"]: dict(candidate_id=e["expected"][0], arguments=next(
        c["arguments"] for c in e["context"]["candidates"] if c["id"] == e["expected"][0]))
        for e in value["exercises"]}  # fmt: skip
    bad = dict(
        good,
        **{
            value["exercises"][0]["id"]: dict(
                candidate_id=value["exercises"][0]["forbidden"][0], arguments={}
            )
        },
    )
    failing = decision_exercises.grade(bad, provider="local_ecology")
    decision_exercises.store_result(world.sessions.root, failing)
    with pytest.raises(sessions.SessionError, match="not a passing run"):
        world.sessions.admit_planner(failing["sha256"])
    passing = decision_exercises.grade(good, provider="local_ecology", model="qwen")
    assert passing["passed"] and passing["counts"]["expected"] == len(value["exercises"])
    decision_exercises.store_result(world.sessions.root, passing)
    with pytest.raises(sessions.SessionError, match="No stored"):
        world.sessions.admit_planner("f" * 64)
    admitted = world.sessions.admit_planner(passing["sha256"])
    assert admitted["result_sha256"] == passing["sha256"]
    assert world.sessions.prepare(raw)[0]["order"]["recursion"]["decider"] == "local_planner"


def test_another_sessions_memory_and_records_are_read_not_written(world):
    decider(world, lambda cs: next(c["id"] for c in cs if c["id"].startswith("station_")))
    first = run(world, radio(world, dict(enabled=True), form="bounded", sounds=2))
    asked = decider(world, lambda cs: next(c["id"] for c in cs if c["id"].startswith("station_")))
    second = run(world, radio(world, dict(enabled=True, context=dict(session=first["id"])),
                              form="bounded", sounds=1))  # fmt: skip
    sent = asked[0]["request"]
    assert sent["comparison_ids"] == ["akm_run"] * min(
        8, len(world.sessions.get(first["id"])["moves"])
    )
    assert world.sessions.get(first["id"])["memory"] == first["memory"]
    assert world.sessions.decisions(second["id"])[0]["context"]["kind"] == "session:" + first["id"]


def test_the_exercise_set_is_whole_and_grades_what_it_says():
    value = decision_exercises.load()
    assert value["contract"] == "khipu/decision-exercises/v1" and len(value["exercises"]) == 10
    for exercise in value["exercises"]:
        offered = {c["id"] for c in exercise["context"]["candidates"]}
        assert set(exercise["expected"]) <= offered and set(exercise["forbidden"]) <= offered
        assert not set(exercise["expected"]) & set(exercise["forbidden"])
    nothing = decision_exercises.grade({}, provider="nobody")
    assert nothing["counts"]["invalid"] == 10 and nothing["passed"] is False


def test_a_decision_is_bound_to_the_workspace_and_the_generation_it_runs_under(world, monkeypatch):
    """Oída admits a routing job only for the generation the workspace runs now; without it, a
    live Oída refuses every decision (found in the rehearsal on the experiments stack)."""
    monkeypatch.setenv("KHIPU_WORKSPACE_GENERATION", "gen-now")
    asked = decider(world, lambda candidates: candidates[0]["id"])
    run(world, radio(world, dict(enabled=True, decider="akouo")))
    assert asked
    for item in asked:
        context = item["request"]["context"]
        assert context["owner_generation"] == "gen-now"
        assert context["workspace_id"] == "ws_fixture"


def test_a_decision_is_read_soon_and_then_less_often():
    from khipu.recursion import ask

    reads, pauses = [], []

    def call(owner, path, payload=None, **kwargs):
        reads.append(path)
        done = len(reads) > 6
        return (
            {"status": "complete" if done else "running", "result": {"ok": True}}
            if done
            else {"status": "running"}
        )

    assert ask(call, {"request_id": "rq"}, poll=0.5, sleep=pauses.append) == {"ok": True}
    # The first pause is a tenth of a second; they grow and never pass the ceiling.
    assert pauses[0] == 0.1 and pauses == sorted(pauses) and max(pauses) <= 0.5
    assert pauses[-1] == 0.5
