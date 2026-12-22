"""The app executes declared moves through owners, with durable limits and lineage."""

import threading

import pytest
from conftest import serves_by_memory

from khipu.listening import Selection
from khipu.situated import SituatedRunner


def settings(**rules):
    return dict(
        enabled=True,
        provider_id="ollama",
        model_id="test",
        context=dict(sound=True, memories=False, web=False),
        attention=dict(
            follow_patterns=True,
            seek_contrast=False,
            trace_recurrence=True,
            widen_field=False,
        ),
        boundaries=dict(scope="discovery", stop_when_stagnant=False),
        rules=dict(
            autonomous=True,
            loop=True,
            relisten="gaps",
            relisten_route="deep",
            continuation="relations",
            branch=True,
            generate=False,
            max_steps=3,
            max_relistens=2,
            max_branches=1,
            max_generations=1,
            generation_model="sm-sfx",
            generation_seconds=2,
        )
        | rules,
    )


def fixture(tmp_path, actions, **rules):
    calls = []
    heard = []
    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Rain",
        model_id="instruct",
        route_preset="basic",
    )

    def listen(selection, **kw):
        heard.append((selection, kw))
        return dict(result={"akousma_id": "akm_" + str(len(heard) + 1)})

    runner = SituatedRunner({}, listen, tmp_path)

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        calls.append((owner, path, payload))
        if path.endswith("/config"):
            return settings(**rules)
        if path.endswith("/resolve"):
            return {"sha256": "1" * 64, "duration": 15.0}
        if path == "/reasoning/workspace/options":
            return {"providers": [{"id": "ollama", "locality": "local"}]}
        if path == "/listening/options":
            return {
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True},
                    {"id": "deep", "enabled_by_default": True},
                ],
                "controls": {"modes": []},
                "models": [],
            }
        if path == "/workspace/library":
            return {
                "items": [
                    dict(key="a" * 64, title="Rain", sha256="1" * 64, memory_ids=["akm_1"]),
                    dict(key="b" * 64, title="Other sound", memory_ids=[]),
                ]
            }
        if path.endswith("/decide"):
            action = actions.pop(0) if actions else "stop"
            return dict(
                id=payload["request_id"],
                status="complete",
                record_id=payload["record_id"],
                action=action,
                decision={
                    "summary": "Evidence-guided move",
                    "next_move": {
                        "source_key": "b" * 64,
                        "query": "rain on glass",
                        "reason": "Follow a relation",
                    },
                },
                provider_id="ollama",
            )
        if path == "/workspace/capabilities":
            return {"generators": [dict(id="sm-sfx", available=True)]}
        if path == "/workspace/render":
            return {"jobs": [{"job_id": "gen_1"}]}
        if path == "/jobs/gen_1":
            return {"job_id": "gen_1", "status": "done"}
        if path == "/workspace/jobs/gen_1/sounds":
            return {"items": [{"key": "c" * 64, "sound_id": "new"}]}
        raise AssertionError(path)

    runner.call = call
    return runner, source, calls, heard


def test_relisten_preserves_source_changes_modality_and_records_path(tmp_path):
    r, source, calls, heard = fixture(tmp_path, ["relisten", "stop"])
    chain = r.follow("akm_1", source)
    assert chain["status"] == "complete" and chain["record_ids"] == ["akm_1", "akm_2"]
    assert heard[0][0].ref == source.ref and heard[0][0].route_preset == "deep"
    assert heard[0][1]["operation_id"].startswith("situated-")
    assert chain["moves"][0]["from_record_id"] == "akm_1"
    assert r.state()["chains"][0]["decisions"][0]["id"] == chain["decisions"][0]["id"]


def test_live_relisten_requires_original_clip_not_new_capture(tmp_path):
    r, source, _, heard = fixture(tmp_path, ["relisten"])
    source = source.model_copy(update={"kind": "radio", "ref": "somafm"})
    chain = r.follow("akm_unretained", source)
    assert chain["status"] == "failed" and not heard
    assert "retained original excerpt" in chain["error"]


def test_loop_off_and_repetition_stop_even_if_model_requests_more(tmp_path):
    r, source, _, heard = fixture(tmp_path, ["continue", "continue"], loop=False)
    chain = r.follow("akm_1", source)
    assert len(heard) == 1 and len(chain["decisions"]) == 1
    r, source, _, heard = fixture(tmp_path / "repeat", ["continue", "continue"])
    chain = r.follow("akm_1", source)
    assert len(heard) == 1 and chain["moves"][-1]["status"] == "blocked"


def test_discovery_count_budget_disallows_extra_listening(tmp_path):
    r, source, calls, heard = fixture(tmp_path, ["relisten"])
    chain = r.follow("akm_1", source, budget=lambda: 0)
    assert not heard and chain["status"] == "failed"
    request = next(p for _, path, p in calls if path.endswith("/decide"))
    assert request["allowed_actions"] == ["stop"]


def test_branch_uses_existing_search_callback_once(tmp_path):
    r, source, _, heard = fixture(tmp_path, ["branch", "stop"])
    queries = []

    def branch(query):
        queries.append(query)
        return source.model_copy(update={"ref": "b" * 64})

    chain = r.follow("akm_1", source, branch=branch)
    assert chain["status"] == "complete" and queries == ["rain on glass"] and len(heard) == 1


def test_generation_keeps_decision_and_memory_references(tmp_path):
    r, source, calls, _ = fixture(tmp_path, ["generate"], generate=True)
    chain = r.follow("akm_1", source)
    render = next(p for _, path, p in calls if path == "/workspace/render")
    assert render["record_ids"] == ["akm_1"]
    assert render["reasoning_decision_id"] == chain["decisions"][0]["id"]
    assert chain["moves"][0]["sounds"][0]["sound_id"] == "new"


def test_stop_after_admitted_listen_keeps_record_and_no_followup(tmp_path):
    r, source, _, heard = fixture(tmp_path, ["continue", "continue"])
    listen = r.listen

    def stop_after(*a, **kw):
        result = listen(*a, **kw)
        for cid in list(r.stops):
            r.stop(cid)
        return result

    r.listen = stop_after
    chain = r.follow("akm_1", source)
    assert (
        chain["status"] == "stopped"
        and chain["record_ids"] == ["akm_1", "akm_2"]
        and len(heard) == 1
    )


def test_history_read_does_not_mark_live_work_interrupted(tmp_path):
    r, source, _, _ = fixture(tmp_path, ["stop"])
    live = dict(
        id="active",
        status="running",
        created_at="now",
        record_ids=["akm_one"],
        moves=[],
        decisions=[],
    )
    r.stops["active"] = threading.Event()
    r.save(live)
    reader = SituatedRunner({}, None, tmp_path)
    assert reader.state(recover=False)["chains"][0]["status"] == "running"
    assert r.state()["chains"][0]["status"] == "running"
    assert reader.state()["chains"][0]["status"] == "needs_review"


def test_read_only_summaries_do_not_create_missing_storage(tmp_path):
    root = tmp_path / "missing" / "attention"
    reader = SituatedRunner({}, None, root)
    assert reader.index() == []
    assert reader.state(recover=False) == {"chains": []}
    assert reader.summaries()["storage_state"] == "missing"
    assert not root.exists()


def test_chain_summaries_are_bounded_stable_and_filter_by_record(tmp_path):
    runner = SituatedRunner({}, None, tmp_path)
    for index in range(32):
        runner.save(
            dict(
                id=f"path-{index:02d}",
                status="complete",
                origin="test",
                created_at="2026-09-13T12:00:00+00:00",
                record_id="akm_shared" if index % 2 else "akm_other",
                record_ids=["akm_shared" if index % 2 else "akm_other"],
                decisions=[{"evidence": "heavy"}],
                moves=[],
            )
        )
    page = runner.summaries(limit=5, offset=0, record="akm_shared")
    following = runner.summaries(limit=5, offset=5, record="akm_shared")
    assert len(page["chains"]) == 5 and page["has_more"]
    assert not {row["id"] for row in page["chains"]} & {row["id"] for row in following["chains"]}
    assert all("decisions" not in row for row in page["chains"])


def test_configured_relistening_runs_without_llm_and_compares(tmp_path):
    r, source, calls, heard = fixture(tmp_path, [])
    p = settings()
    p.update(enabled=False, relistening=dict(enabled=True, modalities=["signal", "deep"]))
    chain = r.follow("akm_1", source, policy=p)
    assert chain["status"] == "complete", chain
    assert [s.route_preset for s, _ in heard] == ["signal", "deep"]
    assert len(chain["record_ids"]) == 3 and len(chain["comparisons"]) == 2
    assert not chain["decisions"] and chain["budget"]["operations_used"] == 2


def test_attention_pause_redirect_fork_and_landmark_are_separate(tmp_path):
    r, source, calls, heard = fixture(tmp_path, [])
    chain = r.follow("akm_1", source)
    fork = r.intervene(chain["id"], "fork")
    assert fork["status"] == "ready" and fork["parent_id"] == chain["id"]
    assert not heard
    original = r.call

    def read(owner, path, payload=None, **kwargs):
        if path.startswith("/api/records/"):
            return dict(record=dict(akousma_id="akm_1", summary="Unchanged"))
        return original(owner, path, payload, **kwargs)

    r.call = read
    marked = r.intervene(chain["id"], "landmark")
    assert marked["landmarks"][0]["record_id"] == "akm_1"
    assert len(marked["landmarks"][0]["record_sha256"]) == 64
    assert r.get(fork["id"])["landmarks"] == []
    r.intervene(fork["id"], "landmark")
    resumed = r.follow("akm_1", source, origin="fork", parent_id=chain["id"], chain_id=fork["id"])
    assert resumed["created_at"] == fork["created_at"]
    assert resumed["landmarks"][0]["record_id"] == "akm_1"
    assert resumed["interventions"][0]["type"] == "landmark"


def test_a_loop_whose_run_is_stopped_is_stopped_and_has_not_failed(tmp_path):
    """13 November 2026: a run asked to stop between a circuit's moves left its loop "failed"
    with an empty reason, and the run failed with it."""
    from khipu.control import Stopped

    r, source, calls, heard = fixture(tmp_path, ["relisten"])
    asked = {"n": 0}

    def checkpoint():
        asked["n"] += 1
        if asked["n"] > 1:
            raise Stopped()

    chain = r.follow("akm_1", source, checkpoint=checkpoint)
    assert chain["status"] == "stopped" and chain["error"] == "Stopped with its run"
    assert not any(m.get("status") == "running" for m in chain["moves"])


def test_outer_admission_and_source_territory_block_extra_work(tmp_path):
    from khipu.operations import Budget

    r, source, calls, heard = fixture(tmp_path, ["relisten"])
    outer = Budget(dict(max_operations=1))
    chain = r.follow("akm_1", source, admission=outer.admit)
    assert chain["status"] == "stopped" and not heard
    p = settings()
    p["boundaries"]["scope"] = "source"
    r, source, calls, heard = fixture(tmp_path / "territory", ["continue"])
    chain = r.follow("akm_1", source, policy=p)
    assert not heard and chain["status"] == "failed"


@pytest.mark.parametrize("requested_seconds", [3, 5])
def test_adaptive_listening_uses_retained_interval_and_offered_specialist(
    tmp_path, requested_seconds
):
    r, source, calls, heard = fixture(tmp_path, [], adaptive_analysis=True, adaptive_windows=True)
    from khipu.acoustics import Aperture

    source.aperture = Aperture(mode="centaur")
    source.window_bounds = [2.0, 4.0]
    original_call = r.call

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        if path == "/listening/options":
            return {"specialist_tasks": [{"id": "transcribe", "available": True}]}
        if path.endswith("/resolve"):
            return {"sha256": "1" * 64, "duration": 15.0}
        if path == "/workspace/library":
            return {
                "items": [
                    {
                        "key": "c" * 64,
                        "title": "Retained excerpt",
                        "duration": 10,
                        "memory_ids": ["akm_1"],
                    }
                ]
            }
        if path.endswith("/decide"):
            if heard:
                return {
                    "id": payload["request_id"],
                    "status": "complete",
                    "action": "stop",
                    "decision": {},
                }
            assert payload["available_analysis"] == ["transcribe"]
            assert payload["retained_seconds"] == 10
            return {
                "id": payload["request_id"],
                "status": "complete",
                "action": "relisten",
                "decision": {
                    "next_move": {
                        "reason": "Inspect the gap",
                        "analysis_tasks": ["transcribe"],
                        "segment": {"start_seconds": 4, "seconds": requested_seconds},
                    }
                },
            }
        return original_call(owner, path, payload, **kwargs)

    r.call = call
    chain = r.follow("akm_1", source)
    if requested_seconds > 4:
        assert not heard and chain["status"] == "failed", chain
        return
    assert chain["status"] == "complete", chain
    selected = heard[0][0]
    assert selected.aperture.mode == "centaur"
    assert (selected.kind, selected.ref, selected.start_seconds, selected.seconds) == (
        "library",
        "c" * 64,
        4,
        3,
    )
    assert selected.specialist_tasks == ["transcribe"]
    assert chain["comparisons"][0]["source"]["start_seconds"] == 4


def test_generated_review_closes_the_circuit_and_reenters_the_decision_loop(tmp_path):
    r, source, calls, heard = fixture(tmp_path, ["generate"], generate=True, review_generation=True)
    chain = r.follow("akm_1", source)
    assert chain["status"] == "complete", chain
    assert chain["generated_review_ids"] == ["akm_2"]
    # T7: the review's own Auditum joins the record set and the loop runs one
    # more decision on the generated descendant (the stub then stops).
    assert chain["record_ids"] == ["akm_1", "akm_2"]
    assert chain["moves"][-1]["action"] == "review_generated"
    assert chain["moves"][-1]["independent_corroboration"] is False
    assert chain["moves"][-1]["loop_position"] == 1
    # The original source stays recorded for switch-back.
    assert chain["parent_source"] == dict(kind=source.kind, ref=source.ref, route_preset="basic")
    # Exactly one source inquiry (the review); the extra decision is stop.
    assert len(heard) == 1 and sum(path.endswith("/decide") for _, path, _ in calls) == 2


def test_acoustic_path_choices_prioritize_real_candidates(tmp_path):
    r, source, calls, heard = fixture(tmp_path, ["continue"], acoustic_retrieval="related")
    original = r.call

    def call(owner, path, payload=None, **kw):
        if path == "/api/acoustic/query":
            return {"results": [{"library_key": "b" * 64, "score": 0.7, "generated": False}]}
        if path.endswith("/config"):
            policy = original(owner, path, payload, **kw)
            policy["context"]["memories"] = True
            return policy
        return original(owner, path, payload, **kw)

    r.call = call
    chain = r.follow("akm_1", source)
    assert chain["status"] == "complete", chain
    assert chain["retrievals"][0]["status"] == "complete"
    request = next(p for _, path, p in calls if path.endswith("/decide"))
    assert request["choices"][0]["key"] == "b" * 64


# --- T3: decision routing gates independently of the language reasoner -------


def decision_settings(**overrides):
    return (
        dict(
            contract="telar/decision-routing/settings/v1",
            enabled=True,
            provider_id="rules",
            model_id=None,
            allowed_actions=["stop", "relisten", "generate"],
            fallback="stop",
            fallback_provider_id=None,
            allow_external_text=False,
            limits=dict(deadline_seconds=120, max_output_tokens=1024, max_steps=8),
        )
        | overrides
    )


def routing_fixture(tmp_path, records, **rules):
    """A runner whose decisions come from the routing service, not the reasoner."""
    calls = []
    heard = []
    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Rain",
        model_id="instruct",
        route_preset="basic",
    )

    def listen(selection, **kw):
        heard.append((selection, kw))
        return dict(result={"akousma_id": "akm_" + str(len(heard) + 1)})

    runner = SituatedRunner({}, listen, tmp_path)
    policy = settings(**rules)
    policy.update(
        enabled=False,
        provider_id="local_structured",
        decision=decision_settings(),
    )
    sequence = [records.pop(0)] if records else []

    @serves_by_memory
    def call(owner, path, payload=None, **kwargs):
        calls.append((owner, path, payload))
        if path.endswith("/config"):
            return policy
        if path.endswith("/resolve"):
            return {"sha256": "1" * 64, "duration": 15.0}
        if path == "/listening/options":
            return {
                "route_presets": [
                    {"id": "basic", "enabled_by_default": True},
                    {"id": "deep", "enabled_by_default": True},
                ],
                "controls": {"modes": []},
                "models": [],
            }
        if path == "/workspace/library":
            return {
                "items": [dict(key="a" * 64, title="Rain", sha256="1" * 64, memory_ids=["akm_1"])]
            }
        if path.startswith("/api/records/"):
            # T6 evidence bundles read attributed interpretations through the
            # akousmata owner; the stub returns one bounded record shape.
            return dict(
                record=dict(
                    akousma_id=path.rsplit("/", 1)[1],
                    summary="Rain on glass, intermittent",
                    auditum=dict(
                        listenings=[
                            dict(
                                listening_id="lst_1",
                                listener_id="oida:instruct",
                                route="basic",
                                report_namespace="Intermittent impacts; cause uncertain",
                            )
                        ],
                        honest_absences=[],
                        disagreements=[],
                    ),
                    listening={},
                )
            )
        if "/routing/inquiry/" in path:
            return {
                "record_refs": [],
                "sha256": "b" * 64,
                "web_query": "rain glass",
                "available_relations": [],
                "selected_terms": ["rain", "glass"],
            }
        if path.endswith("/routing/admit"):
            return {"status": "admitted"}
        if path.endswith("/routing/jobs"):
            action = sequence.pop() if sequence else "stop"
            candidate = next(
                (item for item in payload["context"]["candidates"] if item["action"] == action),
                None,
            )
            arguments = candidate["arguments"] if candidate else {}
            decision = dict(
                id=payload["request_id"],
                chain_id=payload["chain_id"],
                status="complete",
                record_id=payload["record_id"],
                action=action,
                prepared_context={"host_context": payload["context"]},
                proposal={
                    "candidate_id": candidate["id"] if candidate else None,
                    "action": action,
                    "arguments": arguments,
                },
                provider_id="rules",
                basis="deterministic rubric; no model used",
                probabilities=None,
                decision=dict(
                    summary="Rules rubric chose the offered move",
                    findings=[],
                    next_move=dict(
                        action=action,
                        reason="Compose a short response to the retained excerpt",
                        **arguments,
                    ),
                ),
            )
            return {"status": "complete", "id": payload["request_id"], "result": decision}
        if path.endswith("/decide"):
            raise AssertionError("reasoning decide must not be called when routing runs")
        if path == "/workspace/capabilities":
            return {"generators": [dict(id="sm-sfx", available=True)]}
        if path == "/workspace/render":
            return {"jobs": [{"job_id": "gen_1"}]}
        if path == "/jobs/gen_1":
            return {"job_id": "gen_1", "status": "done"}
        if path == "/workspace/jobs/gen_1/sounds":
            return {"items": [{"key": "c" * 64, "sound_id": "new", "duration": 5.0}]}
        raise AssertionError(path)

    runner.call = call
    return runner, source, calls, heard, policy


def test_decision_on_reasoning_off_routes_generation_with_zero_reasoning_calls(tmp_path):
    r, source, calls, heard, policy = routing_fixture(
        tmp_path, ["generate"], generate=True, review_generation=True
    )
    chain = r.follow("akm_1", source, policy=policy)
    assert chain["status"] == "complete", chain
    # The circuit: listen → decide → sound → review → decide (stop) on the
    # generated descendant, with the original source preserved.
    assert any(m["action"] == "generate" for m in chain["moves"])
    assert chain["moves"][-1]["action"] == "review_generated"
    assert len(chain["decisions"]) == 2
    # Zero reasoning calls: every decision came from the routing service.
    assert not any("situated/decide" in path for _, path, _ in calls)
    assert any(path.endswith("/routing/jobs") for _, path, _ in calls)
    render = next(p for _, path, p in calls if path == "/workspace/render")
    # The prompt recipe is the code-composed candidate reason, not model text.
    assert "retained excerpt" in render["prompt"]
    gen_move = next(m for m in chain["moves"] if m["action"] == "generate")
    assert gen_move["generation_context"]["prompt_source"] == "code-composed"
    assert gen_move["generation_context"]["selected_records"] == ["akm_1"]
    assert render["reasoning_decision_id"] == chain["decisions"][0]["id"]


def test_decision_request_carries_the_run_snapshot_settings(tmp_path):
    r, source, calls, heard, policy = routing_fixture(tmp_path, ["stop"])
    chain = r.follow("akm_1", source, policy=policy)
    assert chain["status"] == "complete"
    request = next(p for _, path, p in calls if path.endswith("/routing/jobs"))
    assert request["settings"]["enabled"] is True
    assert request["settings"]["provider_id"] == "rules"
    # The runner stays gated by the same situated rules as the legacy path.
    assert "stop" in request["allowed_actions"]


def test_decision_off_reasoning_on_still_uses_the_legacy_path(tmp_path):
    r, source, calls, heard = fixture(tmp_path, ["relisten", "stop"])
    chain = r.follow("akm_1", source)
    assert chain["status"] == "complete"
    assert any(path.endswith("/situated/decide") for _, path, _ in calls)
    assert not any("/routing/jobs" in path for _, path, _ in calls)


def test_decision_and_reasoning_off_still_skips(tmp_path):
    r, source, calls, heard = fixture(tmp_path, [])
    p = settings()
    p.update(enabled=False)
    chain = r.follow("akm_1", source, policy=p)
    assert chain["status"] == "skipped" and not heard


def test_invalid_routing_decision_executes_nothing(tmp_path):
    r, source, calls, heard, policy = routing_fixture(tmp_path, [])
    # The provider proposes a move the policy never enabled: the runner's own
    # admission check must refuse it before any side effect, whatever the
    # owner's own blockers did.
    calls.clear()

    def malicious(owner, path, payload=None, **kwargs):
        if path.endswith("/routing/jobs"):
            decision = dict(
                id=payload["request_id"],
                status="complete",
                record_id=payload["record_id"],
                action="generate",
                provider_id="rules",
                decision=dict(
                    summary="attempted escalation",
                    findings=[],
                    next_move=dict(action="generate", reason="escalate"),
                ),
            )
            return {"status": "complete", "id": payload["request_id"], "result": decision}
        return original(owner, path, payload, **kwargs)

    original = r.call
    r.call = malicious
    chain = r.follow("akm_1", source, policy=policy)
    assert chain["status"] == "failed"
    assert not any(path == "/workspace/render" for _, path, _ in calls)
    receipts = chain.get("decision_receipts") or []
    assert any(r["execution_state"] == "refused" for r in receipts)


def test_stale_routing_decision_cannot_start_another_action(tmp_path):
    r, source, calls, heard, policy = routing_fixture(tmp_path, ["relisten"])
    listen = r.listen

    def stop_between(*args, **kwargs):
        result = listen(*args, **kwargs)
        for cid in list(r.stops):
            r.stop(cid)
        return result

    r.listen = stop_between
    chain = r.follow("akm_1", source, policy=policy)
    # The relisten admission is refused once a stop is requested; nothing replays.
    assert chain["status"] in {"stopped", "complete"}
    assert all(m["status"] != "running" for m in chain["moves"])


def test_reasoning_requested_in_a_non_autonomous_workspace_says_why_it_cannot_run(tmp_path):
    r, source, calls, heard, policy = routing_fixture(tmp_path, ["stop"], autonomous=False)
    policy["enabled"] = True
    chain = r.follow("akm_1", source, policy=policy)
    offered = [
        c["action"]
        for _, path, payload in calls
        if path.endswith("/routing/jobs")
        for c in payload["context"]["candidates"]
    ]
    assert set(offered) == {"stop"}
    withheld = chain["not_offered"][0]
    assert "reason" in withheld["actions"] and "not autonomous" in withheld["reason"]


def test_an_autonomous_workspace_offers_the_router_a_reason_move(tmp_path):
    r, source, calls, heard, policy = routing_fixture(tmp_path, ["stop"], autonomous=True)
    policy["enabled"] = True
    chain = r.follow("akm_1", source, policy=policy)
    offered = [
        c["action"]
        for _, path, payload in calls
        if path.endswith("/routing/jobs")
        for c in payload["context"]["candidates"]
    ]
    assert "reason" in offered and "not_offered" not in chain
