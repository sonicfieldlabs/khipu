"""Orders in plain words: the planner's answer validated, never repaired; nothing starts."""

import json

import pytest
import test_sessions
from test_sessions import order

from khipu import direction, sessions

world = test_sessions.world


def ids(world):
    from khipu import pools

    folder = pools.get_pool("field")["folders"][0]["id"]
    a, b = world.stations
    return {"<x>": folder, "<z>": folder, "<station x>": a, "<station y>": b, "<some>": [a, b],
            "<preset>": "whole"}  # fmt: skip


def concrete(value, names):
    if isinstance(value, str) and value in names:
        return names[value]
    if isinstance(value, dict):
        return {k: concrete(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [concrete(v, names) for v in value]
    return value


def planner(answer):
    """Oída's direction route, answered as the planner would."""
    sent = []

    def call(owner, path, payload=None, **kwargs):
        assert (owner, path) == ("oida", "/reasoning/workspace/direction")
        sent.append(payload)
        return dict(answer, provider_id="local_ecology", model_id="qwen", input_sha256="a" * 64)

    return call, sent


def with_devices(world):
    previous = world.control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/inputs/devices":
            return {"devices": [{"id": "0", "label": "Interface", "default": True}]}
        return previous(owner, path, payload, **kwargs)

    world.control.call = call


@pytest.mark.parametrize("index", range(8))
def test_each_example_becomes_the_order_a_person_would_write(world, index):
    with_devices(world)
    example = direction.examples()["examples"][index]
    names = ids(world)
    written = concrete(example["expect"], names)
    if example["sentence"].startswith("listen to the microphone"):
        written["timing"]["hours"] = 10
    if (
        "radio" in written.get("sources", {})
        and written["sources"]["radio"]["stations"] == names["<some>"]
    ):
        written["sources"]["radio"]["stations"] = names["<some>"]
    if written.get("selection", {}).get("mode") == "count" and written.get("timing") is None:
        written["timing"] = dict(form="open")
    written.setdefault("timing", dict(form="bounded", hours=1))
    call, sent = planner(dict(order=written, unplaced=[], assumed=["Each file is heard whole"]))
    answer = direction.direct(world.sessions, example["sentence"], call=call)
    assert answer["contract"] == "khipu/direction/v1"
    assert answer["valid"] is True, answer["problems"]
    expected = concrete(example["expect"], names)
    assert direction.matches(expected, answer["order"]), (expected, answer["order"])
    assert answer["digest"].startswith("sha256:")
    assert (
        answer["order"]["listening"]["preset"] == "whole"
    )  # filled as the form fills it, and said
    assert (
        any("preset" in a for a in answer["assumed"])
        and answer["order"]["title"] == example["sentence"][:120]
    )
    # The planner was given the sentence, the names and the shape; never a record or a note.
    body = sent[0]
    assert set(body) == {"sentence", "catalog", "order_schema", "examples"}
    assert set(body["catalog"]) == {"pools", "stations", "inputs", "presets"}
    assert "akm_" not in json.dumps(body)


def test_what_is_wrong_is_said_and_never_repaired(world):
    call, _ = planner(dict(order=dict(sources=dict(pools=[dict(pool="nowhere")]), timing=dict(form="open", hours=2)),
                           unplaced=["y elige tú"], assumed=[]))  # fmt: skip
    answer = direction.direct(world.sessions, "escucha la pool nowhere dos horas", call=call)
    assert answer["valid"] is False and answer["digest"] is None
    assert "No pool here is called nowhere" in answer["problems"]
    assert any(p.startswith("timing") for p in answer["problems"])
    assert answer["order"]["sources"]["pools"][0]["pool"] == "nowhere"  # as written, not guessed
    assert answer["unplaced"] == ["y elige tú"]
    call, _ = planner(dict(order={}, unplaced=["dance"], assumed=[]))
    empty = direction.direct(world.sessions, "dance", call=call)
    assert empty["valid"] is False and any("sources" in p for p in empty["problems"])
    with pytest.raises(ValueError):
        direction.direct(world.sessions, "x" * 501, call=call)


def test_an_order_from_a_sentence_is_proposed_by_a_model_and_admitted_by_its_owner(world):
    raw = order(timing=dict(form="bounded", sounds=1), hearing=dict(file=dict(mode="first")))
    preview = world.sessions.prepare(raw)[0]
    origin = dict(
        ingress="loopback",
        **sessions.proposed_of(dict(proposed=dict(by="local_planner", sentence_sha256="b" * 64))),
    )
    started = world.sessions.start(raw, preview["digest"], origin=origin)
    world.sessions.live[started["id"]]["thread"].join(10) if started[
        "id"
    ] in world.sessions.live else None
    value = world.sessions.get(started["id"])
    assert (
        value["origin"]["proposed_by"] == "local_planner"
        and value["origin"]["direction"] == "b" * 64
    )
    run_ = world.control.get(value["runs"][0])
    assert run_["initiator_class"] == "model_proposed_admitted"
    assert sessions.proposed_of(dict(proposed=dict(by="somebody"))) == {}


def test_saved_orders_are_the_owners_and_kept_validated(world):
    raw = order(timing=dict(form="bounded", hours=2))
    saved = world.sessions.save_preset("field-two-hours", "Field, two hours", raw, 0)
    assert saved["contract"] == "khipu/session-preset/v1" and saved["revision"] == 1
    assert saved["digest"] == world.sessions.prepare(raw)[0]["digest"]
    with pytest.raises(sessions.SessionError, match="changed since"):
        world.sessions.save_preset("field-two-hours", "Again", raw, 0)
    with pytest.raises(sessions.SessionError, match="timing"):
        world.sessions.save_preset("broken", "Broken", order(timing=dict(form="open", hours=1)), 0)
    assert [p["id"] for p in world.sessions.presets()] == ["field-two-hours"]
    world.sessions.delete_preset("field-two-hours")
    assert world.sessions.presets() == []


def test_the_routes_of_direction_and_saved_orders(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from khipu.server import create_app

    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "ws" / "station"))
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "ws" / "akousmata"))
    app = create_app(owner_urls={"oida": "http://127.0.0.1:19991"})
    http = TestClient(app, client=("127.0.0.1", 50000))
    agent = {"X-Khipu-Agent": "listener"}
    assert (
        http.post("/api/owner/direction", json=dict(sentence="x"), headers=agent).status_code == 403
    )
    assert http.post("/api/owner/direction", json=dict(sentence="")).status_code == 422
    assert http.get("/api/owner/sessions/presets").json()["presets"] == []
    assert http.put("/api/owner/sessions/presets/x1", json=dict(name="x", order={}, expected_revision=0),
                    headers=agent).status_code == 403  # fmt: skip
    assert http.delete("/api/owner/sessions/presets/none").status_code == 404
