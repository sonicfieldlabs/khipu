from copy import deepcopy
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu import observatory
from khipu.server import create_app


def record(identifier, tag="pulse"):
    return dict(
        akousma_id=identifier,
        summary=identifier,
        tags=[tag],
        created_at="2026-09-10T00:00:00Z",
        listening_count=2,
        honest_absence_count=1,
    )


def test_explicit_lineage_does_not_turn_shared_labels_into_agreement():
    parts = dict(
        memory=dict(records=[record("a"), record("b")]),
        library=dict(
            items=[
                dict(sound_id="clip", key="a" * 64, kind="recording", memory_ids=["a"]),
                dict(
                    sound_id="new",
                    key="b" * 64,
                    kind="generated",
                    parents=["clip", "older"],
                    memory_influences=[dict(record_id="b", excerpt="Retained pulse")],
                ),
            ]
        ),
    )
    before = deepcopy(parts)
    graph = observatory.project(parts)
    assert parts == before
    edges = graph["edges"]
    assert any(
        e["kind"] == "influence" and e["source"] == "memory:b" and e["target"] == "sound:new"
        for e in edges
    )
    assert not any(e["kind"] == "influence" and e["source"] == "memory:a" for e in edges)
    shared = [e for e in edges if e["kind"] == "shared_label"]
    assert len(shared) == 1 and shared[0]["basis"] == "derived"
    assert not any(e["kind"] in {"agreement", "convergence"} for e in edges)
    ancestor = next(n for n in graph["nodes"] if n["id"] == "sound:older")
    assert ancestor["stub"] and not ancestor.get("audio_key")
    assert graph["counts"]["absences"] == 2


def test_next_move_requires_an_actual_receipt_to_connect_an_output():
    path = dict(
        id="path",
        status="complete",
        record_ids=["a"],
        decisions=[
            dict(
                id="decision",
                record_id="a",
                action="relisten",
                status="complete",
                decision=dict(
                    summary="A reported contrast",
                    next_move=dict(action="relisten", reason="Test the uncertain rhythm"),
                    findings=[dict(kind="divergence", text="Two accounts differ")],
                ),
            )
        ],
        moves=[],
    )
    graph = observatory.project(dict(attention=dict(chains=[path])))
    proposal = next(e for e in graph["edges"] if e["kind"] == "next_move")
    assert proposal["basis"] == "proposed" and proposal["reason"] == "Test the uncertain rhythm"
    assert not any(e["source"] == "action:decision" for e in graph["edges"])
    path["moves"] = [
        dict(decision_id="decision", action="relisten", status="complete", record_id="b")
    ]
    graph = observatory.project(dict(attention=dict(chains=[path])))
    assert any(
        e["source"] == "action:decision" and e["target"] == "memory:b" for e in graph["edges"]
    )
    assert "memory:b" in graph["trajectories"][0]["nodes"]
    assert (
        next(n for n in graph["nodes"] if n["id"] == "attention:decision")["findings"][0]["kind"]
        == "divergence"
    )


def test_comparative_listening_and_forks_keep_their_actual_bases():
    parent = dict(
        id="parent",
        status="complete",
        record_ids=["a", "b"],
        moves=[
            dict(
                action="relisten",
                from_record_id="a",
                record_id="b",
                status="complete",
                detail="Compare with signal mode",
                source=dict(model_id="signal", route_preset="basic"),
            )
        ],
        comparisons=[
            dict(
                from_record_id="a",
                record_id="b",
                reason="Configured modality comparison",
            )
        ],
    )
    child = dict(id="child", parent_id="parent", status="complete", record_ids=["b"])
    graph = observatory.project(dict(attention=dict(chains=[parent, child])))
    assert any(
        e["kind"] == "relisten" and e["reason"] == "Compare with signal mode"
        for e in graph["edges"]
    )
    fork = next(e for e in graph["edges"] if e["kind"] == "fork")
    assert fork["source"] == "pathref:parent" and fork["target"] == "pathref:child"


def test_active_swarm_shares_source_without_fabricating_convergence():
    def run(i, status, results, stage, waiting=None):
        return dict(
            id=i,
            status=status,
            results=results,
            stage=stage,
            waiting_for=waiting,
            options=dict(
                source=dict(kind="library", ref="same", label="Shared clip", model_id="signal")
            ),
        )

    parts = dict(
        control=dict(
            runs=[
                run("one", "running", {"record_id": "a"}, "generation"),
                run("two", "running", {}, "listening", "listening hardware"),
            ]
        ),
        programs=dict(
            programs=[
                dict(
                    id="p1",
                    status="running",
                    swarm_id="swarm",
                    plan=dict(kind="loop", cycles=2),
                    run_ids=["one"],
                ),
                dict(
                    id="p2",
                    status="running",
                    swarm_id="swarm",
                    plan=dict(kind="loop", cycles=2),
                    run_ids=["two"],
                ),
            ]
        ),
    )
    graph = observatory.project(parts)
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["listening:run:one"]["status"] == "complete"
    assert not any(identifier.startswith("activity:run:") for identifier in nodes)
    assert nodes["listening:run:two"]["waiting_for"] == "listening hardware"
    assert len([n for n in graph["nodes"] if n["id"].startswith("signal:")]) == 1
    assert graph["counts"]["active_loops"] == 2
    assert len([t for t in graph["trajectories"] if t.get("swarm_id") == "swarm"]) == 2
    assert not any(e["kind"] == "compare" for e in graph["edges"])


def test_projection_is_bounded_and_marks_referenced_ancestors():
    graph = observatory.project(
        dict(
            memory=dict(records=[record(str(i)) for i in range(100)]),
            library=dict(items=[dict(sound_id="one", memory_ids=["outside"])]),
        )
    )
    assert graph["counts"]["memories"] == 80
    assert next(n for n in graph["nodes"] if n["id"] == "memory:outside")["stub"]
    assert not any(n["id"] == "memory:99" for n in graph["nodes"])


def test_paused_loop_holds_its_child_activity():
    graph = observatory.project(
        dict(
            control=dict(
                runs=[
                    dict(
                        id="run",
                        status="running",
                        stage="listening",
                        options={},
                        results={},
                    )
                ]
            ),
            programs=dict(
                programs=[
                    dict(
                        id="loop",
                        status="paused",
                        plan=dict(kind="loop"),
                        run_ids=["run"],
                    )
                ]
            ),
        )
    )
    assert next(n for n in graph["nodes"] if n["id"] == "listening:run:run")["status"] == "paused"
    assert not any(n["id"].startswith("activity:run:") for n in graph["nodes"])


def test_feed_retains_evidence_on_owner_failure_and_recovers(monkeypatch):
    tick = [100]
    monkeypatch.setattr(observatory.time, "monotonic", lambda: tick[0])
    data = {"records": [record("a")]}
    calls = []

    def read():
        calls.append(1)
        return data

    feed = observatory.Feed({"memory": read})
    first = feed.read()
    tick[0] += 3
    assert feed.read()["counts"]["memories"] == 1 and len(calls) == 1
    data = {"records": [None]}  # Malformed owner response must not erase the archive.
    tick[0] += 11
    stale = feed.read()
    assert stale["nodes"] == first["nodes"]
    assert stale["parts"]["memory"]["state"] == "stale"
    data = {"records": [record("b")]}
    tick[0] += 11
    recovered = feed.read()
    assert recovered["parts"]["memory"]["state"] == "live"
    assert recovered["nodes"][0]["id"] == "memory:b"


def test_unavailable_owner_is_distinct_from_an_empty_archive():
    missing = observatory.Feed({"memory": lambda: None}).read()
    empty = observatory.Feed({"memory": lambda: {"records": []}}).read()
    assert missing["parts"]["memory"] == dict(state="unavailable", cached=False, observed_at=None)
    assert empty["parts"]["memory"]["state"] == "live"
    assert empty["parts"]["memory"]["observed_at"]


def test_router_uses_read_only_owners_and_never_recovers_attention(monkeypatch):
    calls, recoveries, limits = [], [], []

    def request(origin, path, **kwargs):
        calls.append((origin, path, kwargs))
        assert not kwargs.get("payload")
        return {"records": []} if origin == "memory" else {"items": []}

    def state(*, recover, limit):
        recoveries.append(recover)
        limits.append(limit)
        return {"chains": []}

    def programs(*, limit):
        limits.append(limit)
        return {"programs": []}

    monkeypatch.setattr(observatory, "owner_request", request)
    app = FastAPI()
    app.include_router(
        observatory.build_router(
            {"akousmata": "memory", "germ": "library"},
            lambda: SimpleNamespace(state=lambda: {"runs": []}),
            lambda: SimpleNamespace(state=programs),
            SimpleNamespace(state=state),
            lambda: SimpleNamespace(state=lambda: {"runs": []}),
        )
    )
    client = TestClient(app)
    assert client.get("/api/owner/observatory").status_code == 200
    assert client.post("/api/owner/observatory").status_code == 405
    assert recoveries == [False]
    assert limits == [25, 25]
    assert {p for _, p, _ in calls} == {
        "/api/records?app_filter=oida&accountable=true&limit=81",
        "/workspace/library",
    }
    assert all(k["timeout"] == 4 for _, _, k in calls)


def test_observatory_is_omitted_from_public_mode_and_private_api_is_opt_in(tmp_path):
    (tmp_path / "index.html").write_text("<html>fixture</html>")
    for public, address, status in [
        (False, "127.0.0.1", 200),
        (True, "127.0.0.1", 404),
        (False, "203.0.113.4", 404),
    ]:
        with TestClient(create_app(tmp_path, public_only=public), client=(address, 1234)) as client:
            assert client.get("/observatory").status_code == status
            assert client.get("/api/owner/observatory").status_code == 404


def test_modulation_nodes_attach_to_the_run_that_received_them():
    parts = dict(
        memory=dict(records=[]),
        library=dict(items=[]),
        control=dict(
            runs=[
                dict(
                    id="run-1",
                    status="complete",
                    stage="memory",
                    created_at="2026-09-10T00:00:00Z",
                    options=dict(
                        source=dict(
                            kind="library", ref="a" * 64, label="Rain", route_preset="basic"
                        )
                    ),
                    results=dict(),
                    steps=[],
                )
            ]
        ),
        programs=dict(
            programs=[
                dict(
                    id="prog",
                    status="complete",
                    plan=dict(kind="loop", name="L", cycles=2),
                    run_ids=["run-1"],
                    events=[
                        dict(
                            type="modulation",
                            cycle=1,
                            step=1,
                            at="2026-09-10T00:00:00Z",
                            samples=[dict(source_id="lfo-1", value=0.5, basis="", stale=False)],
                            applied=[
                                {
                                    "destination": "listening.seconds",
                                    "from": 10,
                                    "to": 30.5,
                                    "routes": ["r1"],
                                }
                            ],
                            gates={},
                            skipped=[],
                        ),
                        dict(
                            type="run",
                            run_id="run-1",
                            cycle=1,
                            step=1,
                            status="complete",
                            at="2026-09-10T00:00:00Z",
                        ),
                        dict(
                            type="modulation",
                            cycle=2,
                            step=1,
                            at="2026-09-10T00:00:01Z",
                            samples=[],
                            applied=[],
                            gates=dict(program_skip_step=True),
                            skipped=[],
                        ),
                    ],
                )
            ]
        ),
    )
    graph = observatory.project(parts)
    node = next(n for n in graph["nodes"] if n["kind"] == "modulation")
    assert node["id"] == "modulation:prog:1:1"
    assert "listening.seconds" in node["detail"]
    edge = next(e for e in graph["edges"] if e["kind"] == "modulation")
    assert edge["basis"] == "recorded"
    assert edge["source"] == node["id"]
    assert edge["target"] == "listening:run:run-1"
    # The skipped step has no run to receive it; it is a node without a run edge.
    skipped = next(n for n in graph["nodes"] if n["id"] == "modulation:prog:2:1")
    assert skipped["kind"] == "modulation"
    assert not any(
        e["kind"] == "modulation" and e["source"] == "modulation:prog:2:1" for e in graph["edges"]
    )


def test_configuration_epoch_is_projected_as_an_iso_timestamp(monkeypatch):
    monkeypatch.setattr(observatory.Feed, "read", lambda self: {"nodes": [], "edges": []})
    store = SimpleNamespace(
        snapshots=lambda: [
            {"id": "one", "name": "Fixture", "created_at": 1789200000.0, "revision": 1}
        ],
        entries=lambda: [],
    )
    router = observatory.build_router(
        {}, None, None, None, None, lambda: SimpleNamespace(store=store)
    )
    app = FastAPI()
    app.include_router(router)
    node = TestClient(app).get("/api/owner/observatory").json()["nodes"][0]
    assert node["at"] == "2026-09-12T08:00:00+00:00"


def test_observatory_edges_have_canonical_edge_types():
    parts = dict(
        memory=dict(records=[record("a"), record("b")]),
        library=dict(
            items=[
                dict(sound_id="clip", key="a" * 64, kind="recording", memory_ids=["a"]),
                dict(
                    sound_id="new",
                    key="b" * 64,
                    kind="generated",
                    parents=["clip"],
                    memory_influences=[dict(record_id="b", excerpt="Retained pulse")],
                ),
            ]
        ),
    )
    graph = observatory.project(parts)
    allowed_types = {
        "source_input",
        "derivation",
        "reuse",
        "account_context",
        "operator_config",
        "execution_succession",
        # Ours, not the record's: a shared saved label is a reading.
        "interpretive",
    }
    for e in graph["edges"]:
        assert "edge_type" in e, f"Edge {e} missing edge_type"
        assert e["edge_type"] in allowed_types, (
            f"Edge {e} has unrecognized edge_type {e['edge_type']}"
        )


def test_observatory_edges_have_traffic_types():
    parts = dict(
        memory=dict(records=[record("a"), record("b")]),
        library=dict(
            items=[
                dict(sound_id="clip", key="a" * 64, kind="recording", memory_ids=["a"]),
                dict(
                    sound_id="new",
                    key="b" * 64,
                    kind="generated",
                    parents=["clip"],
                    memory_influences=[dict(record_id="b", excerpt="Retained pulse")],
                ),
            ]
        ),
    )
    graph = observatory.project(parts)
    allowed_traffic = {"audio", "context", "control"}
    for e in graph["edges"]:
        assert "traffic_type" in e, f"Edge {e} missing traffic_type"
        assert e["traffic_type"] in allowed_traffic, (
            f"Edge {e} has unrecognized traffic_type {e['traffic_type']}"
        )


def test_a_shared_label_is_interpretive_and_carries_no_sound():
    """A saved tag two records share is our reading, never their lineage."""
    from khipu import observatory

    first = record("a")
    second = record("b")
    first["tags"] = ["harbour"]
    second["tags"] = ["harbour"]
    first["created_at"] = "2026-09-01T00:00:00Z"
    second["created_at"] = "2026-09-02T00:00:00Z"

    graph = observatory.project(dict(memory=dict(records=[first, second])))
    shared = [e for e in graph["edges"] if e["kind"] == "shared_label"]
    assert shared, "the fixture should produce a shared-label edge"
    for edge in shared:
        assert edge["edge_type"] == "interpretive"
        assert edge["basis"] == "derived"
        assert edge["traffic_type"] == "context"


def test_reusing_an_analysis_passes_a_receipt_not_sound():
    from khipu import observatory

    graph = observatory.project(
        dict(
            control=dict(
                runs=[
                    dict(
                        id="run-a",
                        status="complete",
                        options=dict(source=dict(kind="library", ref="x", label="x")),
                        results=dict(
                            record_id="a",
                            analysis_receipt=dict(reused=False, producer_run_id="run-a"),
                        ),
                    ),
                    dict(
                        id="run-b",
                        status="complete",
                        options=dict(source=dict(kind="library", ref="x", label="x")),
                        results=dict(
                            record_id="b",
                            analysis_receipt=dict(reused=True, producer_run_id="run-a"),
                        ),
                    ),
                ]
            ),
            memory=dict(records=[record("a"), record("b")]),
        )
    )
    reuse = [e for e in graph["edges"] if e["edge_type"] == "reuse"]
    for edge in reuse:
        assert edge["traffic_type"] == "context", "a receipt is not audio"


def test_a_circuit_marks_its_stations_and_soundings_and_reads_its_moves():
    def decision(i, action):
        return dict(
            id=f"d{i}",
            record_id="a",
            action=action,
            status="complete",
            decision=dict(summary="s", next_move=dict(action=action, reason="r")),
        )

    path = dict(
        id="circuit-path",
        status="complete",
        record_ids=["a", "b", "c"],
        source=dict(kind="radio", ref="locustream_1010", label="acra"),
        decisions=[decision(0, "relisten"), decision(1, "generate"), decision(2, "switch_source")],
        moves=[
            dict(
                decision_id="d0",
                action="relisten",
                status="complete",
                record_id="b",
                source=dict(kind="radio", ref="locustream_1010", route_preset="signal"),
                window_lease=dict(id="wl_x", sha256="a" * 64),
                circuit=dict(
                    move="relisten_same",
                    layer="focused",
                    depth=0,
                    primary="signal-inspection-listening",
                    confidence="high",
                    decider="akouo",
                    alternative_reading="as music",
                ),
            ),
            dict(
                decision_id="d1",
                action="generate",
                status="complete",
                sounds=[dict(sound_id="snd1")],
                circuit=dict(move="sound", layer="sounding", depth=1, decider="akouo"),
            ),
            dict(
                decision_id="d2",
                action="switch_source",
                status="complete",
                record_id="c",
                source=dict(kind="radio", ref="locustream_2588", label="amsterdam"),
                circuit=dict(
                    move="switch_source", layer="general", depth=0, decider="local_ecology"
                ),
            ),
        ],
        circuit=dict(memory=dict(session_id="s")),
    )
    library = dict(items=[dict(key="k1", sound_id="snd1", title="sounded", kind="generated")])
    graph = observatory.project(dict(attention=dict(chains=[path]), library=library))
    nodes = {n["id"]: n for n in graph["nodes"]}
    focus = nodes["action:d0"]
    assert (
        focus["circuit_move"],
        focus["layer"],
        focus["ear"],
        focus["decider"],
        focus["held"],
    ) == ("relisten_same", "focused", "signal-inspection-listening", "akouo", True)
    assert focus["alternative_reading"] == "as music" and focus["station"] == "locustream_1010"
    stations = [n for n in graph["nodes"] if n.get("circuit_station")]
    assert [n["label"] for n in stations] == ["amsterdam"], (
        "a station is marked where a window was heard anew"
    )
    assert any(
        e["source"] == stations[0]["id"] and e["target"] == "memory:c" for e in graph["edges"]
    )
    assert nodes["sound:snd1"]["circuit_sounding"] is True
    plain = observatory.project(
        dict(attention=dict(chains=[{**path, "circuit": None}]), library=library)
    )
    assert not any(n.get("circuit_station") for n in plain["nodes"])


def test_direct_roles_show_reported_models_without_text_or_invented_evidence_edges():
    info = dict(
        requested=dict(harness_id="codex", provider_id="openai"),
        effective_model="confirmed",
        effort="medium",
        operation="private-turn",
        report="private-prose",
    )
    dec = dict(id="move", action="stop", direct=info, model_id="confirmed", provider_id="openai")
    graph = observatory.project(
        dict(attention=dict(chains=[dict(id="one", direct_inquiries=[info], decisions=[dec])]))
    )
    rows = [n for n in graph["nodes"] if n.get("harness_id") == "codex"]
    assert len(rows) == 2 and all(
        n["model"] == "confirmed" and n["effort"] == "medium" for n in rows
    )
    assert not graph["edges"] and "private-" not in str(graph)
