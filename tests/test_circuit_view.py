"""What Khipu's pages show of a circuit: its stations, whether it can run, and its moves."""

import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu.circuit_view import chain_circuit, readiness, stations
from khipu.control import RunOptions, build_router

OPEN = [
    "locustream_1010",
    "locustream_2588",
    "locustream_1693",
    "locustream_1695",
    "locustream_274",
]
LEASE = {"max_seconds": 1800, "audience": "local"}


def capture(*ids, lease=True, consent="granted"):
    return [{"id": i, "consent": consent, **({"lease": LEASE} if lease else {})} for i in ids]


def run(circuit=None, *, decision=True, source="locustream_1010", **decision_fields):
    return RunOptions.model_validate(
        {
            "source": {
                "kind": "radio",
                "ref": source,
                "label": "acra",
                "model_id": "instruct",
                "route_preset": "basic",
            },
            "memory": "record",
            "retention_mode": "do_not_preserve",
            "decision": {
                "enabled": decision,
                "provider_id": "akouo",
                "allowed_actions": ["stop", "relisten", "switch_source", "generate"],
                **decision_fields,
            },
            **({"circuit": circuit} if circuit is not None else {}),
        }
    )


RULES = {
    "rules": {
        "autonomous": True,
        "loop": True,
        "generate": True,
        "max_generations": 2,
        "max_steps": 8,
        "relisten": "gaps",
        "continuation": "relations",
    }
}


def test_the_station_list_says_what_the_terms_and_oida_allow():
    listing = stations(
        capture(*OPEN[:4]) + capture("locustream_274", lease=False) + capture("kexp")
    )
    rows = {r["id"]: r for r in listing["stations"]}
    acra = rows["locustream_1010"]
    assert acra["tier"] == "R1" and acra["analysis"] and acra["capture"] and acra["lease"] is True
    assert acra["lease_seconds"] == 1800 and acra["publication"] is True
    assert (
        rows["locustream_274"]["lease"] is False
        and "--leases" in rows["locustream_274"]["lease_reason"]
    )
    # A broadcaster whose terms ask before recording: never held, whatever Oída declares.
    assert rows["kexp"]["lease"] is False and "permission" in rows["kexp"]["lease_reason"]
    assert rows["dublab"]["capture"] is False, "no capture source for it in this workspace"
    assert listing["stations"][0]["state"] == "admitted", "admitted stations first"
    unknown = {r["id"]: r for r in stations(None)["stations"]}
    assert (
        unknown["locustream_1010"]["capture"] is None
        and unknown["locustream_1010"]["lease"] is None
    )


def test_a_circuit_off_is_off_and_a_full_one_is_ready():
    listing = stations(capture(*OPEN))
    assert readiness(run(), RULES, listing)["status"] == "off"
    ready = readiness(run({"enabled": True, "stations": OPEN}), RULES, listing)
    assert ready["status"] == "ready", ready
    assert ready["decider"] == {"provider_id": "akouo", "fallback_provider_id": None}
    assert [s["lease"] for s in ready["stations"]] == [True] * 5


def test_why_a_circuit_cannot_run():
    listing = stations(capture(*OPEN))
    unrouted = readiness(run({"enabled": True, "stations": OPEN}, decision=False), RULES, listing)
    assert unrouted["status"] == "refused" and "Decision routing is off" in unrouted["cannot"][0]
    still = readiness(
        run({"enabled": True, "stations": OPEN}),
        {"rules": {**RULES["rules"], "autonomous": False}},
        listing,
    )
    assert any("Autonomy is off" in r for r in still["cannot"])
    fixed = readiness(
        run({"enabled": True, "stations": OPEN}, allowed_actions=["stop", "relisten"]),
        RULES,
        listing,
    )
    assert any("cannot move between stations" in r for r in fixed["cannot"])
    nowhere = readiness(
        run({"enabled": True, "stations": OPEN}), RULES, stations(capture("dublab"))
    )
    assert any("No station of the circuit can be captured" in r for r in nowhere["cannot"])
    empty = readiness(run({"enabled": True, "stations": []}), RULES, listing)
    assert "Choose at least one station." in empty["cannot"]


def test_what_a_ready_circuit_will_not_do():
    listing = stations(capture(*OPEN[:4]) + capture("locustream_274", lease=False))
    limited = readiness(
        run({"enabled": True, "stations": OPEN, "sounding": True}, source="dublab"),
        {"rules": {**RULES["rules"], "generate": False, "loop": False}},
        listing,
    )
    assert limited["status"] == "limited"
    words = " ".join(limited["will_not"])
    assert "one step" in words and "generation is not allowed" in words
    assert "No window is held for" in words and "not a live station" not in words
    assert "first station is not one of the circuit's stations" in words


def test_the_service_and_its_routes(service, tmp_path, monkeypatch):
    s, calls, seen, record = service
    original = s.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/sources/capture":
            return {"sources": capture(*OPEN)}
        return original(owner, path, payload, **kwargs)

    s.call = call
    s.situated = SimpleNamespace(policy=lambda: dict(enabled=False, **RULES))
    preview = s.preview_plan(run({"enabled": True, "stations": OPEN}))
    assert preview["circuit"]["status"] == "ready", preview["circuit"]
    assert s.preview_plan(run())["circuit"]["status"] == "off"

    monkeypatch.setattr("khipu.state_paths.station_path", lambda name: tmp_path / name)
    app = FastAPI()
    app.include_router(build_router({}, lambda *a, **k: None))
    listing = TestClient(app).get("/api/owner/control/circuit/stations").json()
    # No Oída here: the stations are listed, and capture is unknown rather than refused.
    assert listing["oida_connected"] is False
    assert {"locustream_1010", "dublab"} <= {r["id"] for r in listing["stations"]}


def test_a_score_loaded_as_text_sets_a_run_and_starts_nothing(service):
    from pathlib import Path

    s, calls, seen, record = service
    app = FastAPI()
    router = build_router({}, lambda *a, **k: None)
    app.include_router(router)
    client = TestClient(app)
    text = (
        Path(__file__).resolve().parents[1]
        / "scores/proposed/open-microphones-circuit/LISTENING.md"
    ).read_text()
    answer = client.post("/api/owner/control/circuit/score", content=json.dumps({"text": text}))
    assert answer.status_code == 200, answer.text
    value = answer.json()
    assert value["policy_sha256"].startswith("6603e373") and value["purpose"] == "publication"
    options = RunOptions.model_validate(value["options"])
    assert (
        options.circuit.stations == OPEN
        and options.circuit.score.policy_sha256 == value["policy_sha256"]
    )
    refused = client.post(
        "/api/owner/control/circuit/score", content=json.dumps({"text": "no block"})
    )
    assert refused.status_code == 422 and "khipu-circuit-v1" in refused.json()["detail"]
    assert not seen and not calls, "a loaded score starts nothing"


def test_what_a_chain_kept_of_its_circuit():
    chain = {
        "id": "c1",
        "status": "complete",
        "stopping_reason": None,
        "moves": [
            {
                "action": "relisten",
                "status": "complete",
                "at": "t1",
                "record_id": "akm_2",
                "from_record_id": "akm_1",
                "source": {
                    "kind": "radio",
                    "ref": "locustream_1010",
                    "label": "acra",
                    "route_preset": "signal",
                },
                "window_lease": {"id": "wl_x", "sha256": "a" * 64},
                "circuit": {
                    "move": "relisten_same",
                    "layer": "focused",
                    "depth": 0,
                    "primary": "signal-inspection-listening",
                    "confidence": "high",
                    "decider": "akouo",
                    "reasoning": "Focus with the primary ear.",
                    "alternative_reading": "Could be heard as music.",
                },
            },
            {
                "action": "generate",
                "status": "complete",
                "at": "t2",
                "jobs": [{"model": "sm-music"}],
                "sounds": [{"title": "Memory composition"}],
                "circuit": {"move": "sound", "layer": "sounding", "depth": 1, "decider": "akouo"},
            },
            {"action": "review_generated", "status": "complete", "at": "t3", "record_id": "akm_3"},
            {
                "action": "switch_source",
                "status": "complete",
                "at": "t4",
                "record_id": "akm_4",
                "source": {"kind": "radio", "ref": "locustream_2588", "label": "amsterdam"},
                "lease_released": {"reason": "the circuit moved to a new window"},
                "circuit": {
                    "move": "switch_source",
                    "layer": "general",
                    "depth": 0,
                    "decider": "local_ecology",
                },
            },
            {"action": "reason", "status": "complete"},
        ],
        "circuit": {
            "rules": {
                "stations": OPEN,
                "dwell_min": 1,
                "pattern": "daylight",
                "score": {"title": "q", "policy_sha256": "p"},
            },
            "memory": {
                "session_id": "s",
                "revision": 4,
                "unsynced": False,
                "windows": 4,
                "live_windows": 2,
            },
            "lease_receipts": [
                {
                    "id": "wl_x",
                    "sha256": "a" * 64,
                    "status": "released",
                    "audio_deleted": True,
                    "reason": "the circuit moved to a new window",
                    "record_ids": ["akm_1", "akm_2"],
                }
            ],
            "station_failures": [
                {
                    "source_key": "locustream_2588",
                    "error": "HTTP 404",
                    "cooled_until_window": 3,
                    "failures_in_a_row": 1,
                }
            ],
            "step_bound_reached": True,
        },
    }
    view = chain_circuit(chain)
    assert [m["move"] for m in view["moves"]] == [
        "relisten_same",
        "sound",
        "hear_sounding",
        "switch_source",
    ]
    first = view["moves"][0]
    assert (
        first["held"]
        and first["ear"] == "signal-inspection-listening"
        and first["station"] == "locustream_1010"
    )
    assert first["alternative_reading"] == "Could be heard as music."
    assert view["moves"][1]["sounding"] == {"model": "sm-music", "sounds": ["Memory composition"]}
    assert view["moves"][3]["released"] == "the circuit moved to a new window"
    assert view["memory"]["windows"] == 2 and view["memory"]["listenings"] == 4
    assert view["held_windows"][0]["listenings"] == 2 and "id" not in view["held_windows"][0]
    assert (
        view["station_failures"][0]["station"] == "locustream_2588" and view["ended"]["step_bound"]
    )
    assert view["counts"] == {
        "relisten_same": 1,
        "sound": 1,
        "hear_sounding": 1,
        "switch_source": 1,
    }
    assert chain_circuit({"id": "plain", "moves": []}) is None


def test_history_reads_a_chains_circuit_and_its_run_memory(monkeypatch):
    from khipu import memory, reasoning

    chain = {
        "id": "c1",
        "status": "complete",
        "moves": [],
        "circuit": {"memory": {"session_id": "ses", "live_windows": 1}},
    }
    runner = SimpleNamespace(
        get=lambda identifier: chain if identifier == "c1" else {"id": identifier, "moves": []}
    )
    app = FastAPI()
    app.include_router(reasoning.build_router({}, runner))
    asked = []

    def owner(origin, path, **kwargs):
        asked.append((origin, path))
        return {
            "memory": {"session_id": "ses", "revision": 3},
            "steps": [{"move": "switch_source"}],
        }

    monkeypatch.setattr(memory, "owner_request", owner)
    app.include_router(memory.build_router({"akousmata": "http://127.0.0.1:8866"}))
    client = TestClient(app)
    assert client.get("/api/owner/reasoning/chains/c1/circuit").json()["memory"]["windows"] == 1
    assert client.get("/api/owner/reasoning/chains/plain/circuit").status_code == 404
    run = client.get("/api/owner/memory/runs/ses").json()
    assert run["memory"]["revision"] == 3 and run["steps"] == [{"move": "switch_source"}]
    assert run["navigator"] == "http://127.0.0.1:8866/?tab=runs&run=ses", (
        "loopback page: Akousmata's own Runs view"
    )
    assert asked == [("http://127.0.0.1:8866", "/api/runs/ses")]
    assert client.get("/api/owner/memory/runs/..%2Fx").status_code in {400, 404}
