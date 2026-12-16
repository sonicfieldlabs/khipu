from types import SimpleNamespace

import pytest
from conftest import options

from khipu.control import Start
from khipu.ecology import SharedAnalysis, listen_shared, relation_keys, retrieve
from khipu.programs import Plan, ProgramService, SwarmSubmit
from khipu.swarm_recipes import recipes


def test_cache_identity_requires_same_bytes_settings_and_execution(tmp_path):
    path = tmp_path / "sound.wav"
    path.write_bytes(b"first")
    heard = []
    s = SimpleNamespace(
        shared_analysis=SharedAnalysis(),
        call=lambda *a: {"path": str(path)} if "resolve" in a[1] else {"revision": "p6"},
        listen=lambda source, **kw: heard.append(kw) or {"result": {"akousma_id": "record"}},
    )
    source = options().source
    run = {"id": "one", "execution_owner": "swarm-one", "options": {"share_analysis": True}}
    first, receipt = listen_shared(s, source, run, "op1")
    assert not receipt["reused"]
    run["id"] = "two"
    second, receipt = listen_shared(s, source, run, "op2")
    assert receipt["reused"] and receipt["producer_run_id"] == "one" and len(heard) == 1
    second["result"]["akousma_id"] = "changed"
    assert listen_shared(s, source, run, "op3")[0] == first
    path.write_bytes(b"second")
    assert not listen_shared(s, source, run, "op4")[1]["reused"]
    run["execution_owner"] = "swarm-other"
    assert not listen_shared(s, source, run, "op5")[1]["reused"]
    source = source.model_copy(update={"seconds": 5.0})
    assert not listen_shared(s, source, run, "op6")[1]["reused"]
    from khipu.acoustics import Aperture

    source = source.model_copy(update={"aperture": Aperture(mode="beyond")})
    assert not listen_shared(s, source, run, "aperture-new")[1]["reused"]
    assert listen_shared(s, source, run, "aperture-same")[1]["reused"]
    source = source.model_copy(update={"kind": "radio"})
    assert not listen_shared(s, source, run, "op7")[1]["reused"]
    assert not listen_shared(s, source, run, "op8")[1]["reused"]


def test_roles_keep_models_and_permissions():
    original = options(
        generation="listening",
        generation_model="ace-turbo",
        reasoning=True,
        aperture={"mode": "centaur"},
    )
    before = original.model_dump()
    controls = {
        "specialist_tasks": [{"id": i, "available": True} for i in ["tag_events", "track_beats"]],
        "route_presets": [{"id": "signal", "enabled_by_default": True}],
    }
    values = recipes(original, controls)
    assert original.model_dump() == before
    assert [v["role"] for v in values] == ["field", "archive", "material"]
    assert len({str(v["steps"][0]["source"]) for v in values}) == 1
    assert all(v["steps"][0]["source"]["aperture"]["mode"] == "centaur" for v in values)
    assert values[0]["steps"][1]["source"]["specialist_tasks"] == ["tag_events"]
    assert values[1]["steps"][1]["acoustic_retrieval"] == "contrast"
    assert values[2]["steps"][1]["review_generation"] and values[2]["allow_generation"]
    assert all(v["steps"][1]["generation_model"] == "ace-turbo" for v in values)
    with pytest.raises(ValueError):
        recipes(original, {"specialist_tasks": []})
    # Two roles listen on the signal route; a Swarm that cannot is refused by name
    # rather than at its first preflight.
    with pytest.raises(ValueError, match="signal listening route"):
        recipes(original, {**controls, "route_presets": []})


def test_acoustic_candidates_are_bounded_non_generated_and_failure_visible():
    calls = []

    def call(*args, **kwargs):
        calls.append(args)
        return {
            "results": [{"score": i, "generated": i == 11} for i in range(12, 0, -1)],
            "space": {"id": "clap"},
        }

    s = SimpleNamespace(call=call)
    result = retrieve(s, options().source, "record", "contrast")
    assert len(result["results"]) == 6 and result["results"][0]["score"] == 1
    assert calls[0][2]["include_generated"] is False
    s.call = lambda *a, **kw: (_ for _ in ()).throw(ValueError("Index this sound"))
    assert retrieve(s, options().source, "record", "related")["status"] == "unavailable"


def test_generated_and_unreferenced_relations_do_not_extend_loop():
    f = {"kind": "convergence", "text": "same source", "evidence_refs": ["a", "b"]}
    path = {"decisions": [{"decision": {"findings": [f]}}]}
    assert relation_keys(path) == {"same source"}
    assert not relation_keys(path, generated=True)
    f["evidence_refs"] = []
    assert not relation_keys(path)


def test_three_real_control_lanes_share_one_analysis_and_stop(service, tmp_path):
    control, calls, heard, _ = service
    path = tmp_path / "sound.wav"
    path.write_bytes(b"fixed")
    original = control.call

    def call(owner, route, payload=None, **kwargs):
        if route == "/listening":
            return {"sha256": "covenant"}
        if route.endswith("/resolve"):
            return {"path": str(path), "sound_id": "same", "sha256": "d" * 64}
        return original(owner, route, payload, **kwargs)

    control.call = call
    programs = ProgramService(control)
    plans = [
        Plan(
            name=name,
            kind="loop",
            cycles=3,
            steps=[options(share_analysis=True, aperture={"mode": "centaur"})],
            limits={"patience": 1},
        )
        for name in ["Field", "Archive", "Material"]
    ]
    result = programs.start_swarm(SwarmSubmit(request_id="shared", agents=plans))
    threads = [v["thread"] for v in list(programs.live.values())]
    for t in threads:
        t.join(6)
    result = programs.swarm(result["id"])
    assert result["status"] == "complete", result
    assert len(heard) == 1
    runs = [control.get(p["run_ids"][0]) for p in result["agents"]]
    assert sum(r["results"]["analysis_receipt"]["reused"] for r in runs) == 2
    assert all("No new evidenced relation" in p["stopping_reason"] for p in result["agents"])


def test_generated_review_has_new_subject_and_only_one_listening(service):
    control, calls, heard, _ = service
    original = control.listen

    def listen(source, **kw):
        if kw["operation_id"].startswith("control-review-"):
            heard.append(source)
            return {"result": {"akousma_id": "generated-review"}}
        return original(source, **kw)

    control.listen = listen
    control.start(
        Start(
            request_id="review",
            options=options(
                generation="listening", review_generation=True, aperture={"mode": "beyond"}
            ),
        )
    )
    control.thread.join(5)
    run = control.get("review")
    assert run["status"] == "complete", run
    review = run["results"]["generation_review"]
    assert review["record_id"] == "generated-review" and review["parent_record_id"] == "akm_run"
    assert review["independent_corroboration"] is False and len(heard) == 2
    assert all(source.aperture.mode == "beyond" for source in heard)
    assert heard[1].declared_lineage.model_dump()["parent_akousma_ids"] == ["akm_run"]


def test_old_run_idempotence_survives_new_optional_defaults(service):
    control, _, heard, _ = service
    request = Start(request_id="legacy", options=options())
    control.start(request)
    control.thread.join(5)
    value = control.get("legacy")
    for key in ["share_analysis", "review_generation", "acoustic_retrieval"]:
        value["options"].pop(key)
    control.save(value)
    assert control.start(request)["id"] == "legacy" and len(heard) == 1
