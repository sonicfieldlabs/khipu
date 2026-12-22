"""Offline station regressions across jobs, sessions, programs and workspace changes."""

import json
import time

import pytest
import test_direct_text as text
import test_sessions as sessions
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_parallel_programs import request as swarm_request

from khipu.benchmark import presets
from khipu.compatibility import workspace_headers
from khipu.harness_runtime import Refused
from khipu.programs import ProgramService
from khipu.run_contracts import RunOptions, Start
from khipu.server import create_app
from khipu.sessions import SessionError

direct = text.direct
openai_station = text.openai_station
google_station = text.google_station
world = sessions.world
BASE = text.BASE


def test_recursive_input_past_both_history_limits(direct, world, monkeypatch):
    """The 64-window tail and 100-job index must not truncate accounting or evidence."""
    d = direct
    path = d.s.folder / "limits.json"
    limit = json.loads(path.read_bytes())
    limit[d.dec["provider_id"]].update(calls=101, tokens=101000)
    path.write_text(json.dumps(limit))
    world.control.situated.direct_text = d.service
    d.state.origin = "live-input"
    d.reply(*[text.choice("input_again")] * 101)

    def listen(value, live, selection):
        assert selection["kind"] == "microphone"
        n = value["windows"] + 1
        return dict(id=f"run{n}", status="complete", results=dict(record_id=f"akm_{n}"))

    monkeypatch.setattr(world.sessions, "_listen", listen)
    result = sessions.run(
        world,
        sessions.order(
            sources=dict(inputs=[dict(input="default")]),
            timing=dict(form="bounded", sounds=102),
            recursion=text.recursive(d),
        ),
    )
    assert result["end"] == "sounds_heard", result["end_reason"]
    assert result["windows"] == 102 and len(result["moves"]) == 64
    assert len(world.sessions.decisions(result["id"])) == len(d.prompts()) == 101
    packets = [json.loads(block["text"].split("\nData: ")[1]) for (block,) in d.prompts()]
    assert [len(p["accounts"]) for p in packets] == [*range(1, 9)] + [9] * 93
    assert "akm_" not in str(packets) and "Private rationale" not in str(packets)
    first = result["id"][4:] + "-d00010"
    d.s.config.unlink()
    reopened = d.client()
    usage = reopened.get(BASE + "usage").json()
    assert not usage["allowances"] and len(usage["jobs"]) == 100
    assert first not in {job["operation"] for job in usage["jobs"]}
    (provider,) = usage["providers"]
    assert provider["calls"] == 101 and provider["audio_ms"] == provider["held_tokens"] == 0
    assert reopened.get(BASE + "jobs/" + first).json()["status"] == "complete"
    assert reopened.get(BASE + "jobs/" + first + "/answer").json()["accounts"] == {"A1": "akm_1"}
    assert len(d.prompts()) == 101


def test_exhausted_reader_does_not_interrupt_local_swarm_siblings(direct, service, tmp_path):
    d = direct
    control, calls, heard, _ = service
    runner, _, _, _, policy = text.routing_fixture(tmp_path, [], relisten="never")
    runner.direct_text = d.service
    runner.policy = lambda: policy
    runner.call = control.call
    control.situated = runner
    d.reply(*[text.ANSWER] * 3)
    request = swarm_request("bounded", cycles=24)
    for agent in request.agents:
        agent.limits.max_operations = 100
    request.agents[0].steps = [
        RunOptions(
            source=d.src,
            reasoning=True,
            provider_id=d.pin["provider_id"],
            model_id=d.pin["model_id"],
            reasoning_harness=d.pin,
            reasoning_effort="high",
        )
    ]
    programs = ProgramService(control)
    swarm = programs.start_swarm(request)
    until = time.monotonic() + 20
    while programs.live:
        assert time.monotonic() < until
        time.sleep(0.01)
    reopened = ProgramService(control)
    failed, *local = reopened.swarm(swarm["id"])["agents"]
    assert failed["status"] == "needs_review", (failed["status"], failed["stopping_reason"])
    assert len(d.prompts()) == len(failed["run_ids"]) == 3
    assert "limit" in failed["stopping_reason"].lower(), failed["stopping_reason"]
    assert all(row["status"] == "complete" and len(row["run_ids"]) == 24 for row in local)
    runs = [rid for row in [failed, *local] for rid in row["run_ids"]]
    assert len(set(runs)) == len(runs) == len(heard)
    assert not [path for _, path, _ in calls if path.startswith("/reasoning/workspace/")]
    assert control.reserved_by is None
    assert reopened.start_swarm(request)["id"] == swarm["id"]
    assert not reopened.live and len(d.prompts()) == 3


def test_eval_binding_refuses_even_correctly_addressed_registration(direct, monkeypatch):
    d = direct
    d.reply(text.ANSWER)
    assert d.c.post(BASE + "inquire", json=d.data).is_success
    s = d.s
    original = s.config.read_bytes()
    template = presets.Template(preset_id="sound_matter-v1", slug="eval-matter", name="Matter")
    presets.create_template(
        s.registry,
        presets.CreateTemplate(
            **template.model_dump(), expected=presets.preview_template(template)["sha256"]
        ),
    )
    ctx = s.registry.publish_active(template.slug)
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(ctx.paths["station"]))
    s.config.write_text(json.dumps(dict(json.loads(original), workspace_id=ctx.id)))
    client = TestClient(
        create_app(owner_urls=text.ORIGINS, workspace_registry=s.registry, workspace_context=ctx),
        client=("127.0.0.1", 5551),
        headers=workspace_headers(ctx.id, ctx.generation),
    )
    usage = client.get(BASE + "usage").json()
    assert not usage["jobs"] and not usage["allowances"]
    assert usage["providers"][0]["calls"] == 1
    assert client.get(BASE + "jobs/research").status_code == 404
    assert client.get(BASE + "jobs/research/answer").status_code == 404
    assert client.post(BASE + d.pin["harness_id"] + "/discover").status_code == 409
    assert client.post(BASE + "inquire", json=d.data | dict(operation="new")).status_code == 409
    assert not list(ctx.root.rglob("direct-text.sqlite3"))
    assert len(d.prompts()) == 1


@pytest.mark.parametrize("scenario", ["relisten", "expired", "after_rest", "withdrawn"])
def test_radio_window_keeps_its_own_permission_and_expiry(direct, world, monkeypatch, scenario):
    from datetime import UTC, datetime, timedelta

    from khipu import recursion, source_registry

    d = direct
    d.state.origin = "system-output"
    world.control.situated.direct_text = d.service
    monkeypatch.setattr(world.sessions, "_modes", lambda live: ["ambient"])
    key = world.stations[0]
    order = sessions.order(
        sources=dict(radio=dict(stations=[key])),
        timing=dict(form="bounded", sounds=2),
        recursion=dict(text.recursive(d), lease_seconds=120),
    )
    # Change a registry copy for one simulated station, without opening it.
    registry = source_registry.load().model_copy(deep=True)
    uses = source_registry.find(key, registry).rights.uses
    monkeypatch.setattr(source_registry, "load", lambda: registry)
    uses.external_processing = "ask"
    with pytest.raises(SessionError, match="Radio terms"):
        world.sessions.prepare(order)
    assert not d.s.script.calls
    uses.external_processing = "allowed"
    now = datetime.now(UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now

    monkeypatch.setattr(recursion, "datetime", Clock)
    seen = []
    original_next = world.sessions._next

    def next_window(value, files):
        nonlocal now
        if seen and scenario == "after_rest":
            now += timedelta(seconds=121)
        return original_next(value, files)

    def listen(value, live, selection):
        seen.append(selection)
        return dict(
            id=f"run{len(seen)}",
            status="complete",
            results=dict(
                record_id=f"akm_{len(seen)}",
                window_lease=dict(
                    status="leased",
                    id="private-lease",
                    sha256="a" * 64,
                    expires_at=(now + timedelta(seconds=120)).isoformat(),
                ),
            ),
        )

    def submit():
        nonlocal now
        d.s.script.text = json.dumps(text.choice("relisten_0" if len(seen) == 1 else "stop"))
        if scenario == "expired":
            now += timedelta(seconds=121)
        elif scenario == "withdrawn":
            uses.external_processing = "ask"

    monkeypatch.setattr(world.sessions, "_listen", listen)
    monkeypatch.setattr(world.sessions, "_next", next_window)
    d.s.script.before_submit = submit
    result = sessions.run(world, order)
    if scenario == "relisten":
        assert result["end"] == "stopped", result["end_reason"]
        assert len(seen) == len(d.prompts()) == 2
        assert seen[1]["lease_id"] == "private-lease" and seen[1]["lease_sha256"] == "a" * 64
        assert d.c.get(BASE + "jobs/" + result["id"][4:] + "-d00020/answer").json()["accounts"] == {
            "A1": "akm_2"
        }
    else:
        assert result["end"] == "failed" and len(seen) == 1, result.get("end_reason")
        if scenario in {"expired", "after_rest"}:
            assert "expired" in result["end_reason"].lower()
        else:
            assert d.service.runtime.ledger.summary()[0]["calls"] == 0
    assert "private-lease" not in str(d.prompts()) and key not in str(d.prompts())


@pytest.mark.parametrize(
    "kind, origin",
    [
        ("file", "file"),
        ("library", "file"),
        ("simulated", "generated"),
        ("microphone", "live-input"),
    ],
)
def test_direct_decision_gets_only_cleared_text(direct, kind, origin):
    d = direct
    d.src = text.bind(text.Selection(kind=kind, ref="a" * 64, label="Private name"))
    d.state.origin = origin
    req = text.route_request(d)
    d.reply(text.choice("next"))
    result, gate = text.route(d, req)
    assert gate.admit(req, result)["authority"] == "khipu"
    (blocks,) = d.prompts()
    assert [b["type"] for b in blocks] == ["text"]
    assert d.src.ref not in str(blocks) and "Private name" not in str(blocks)
    assert d.service.runtime.ledger.summary()[0]["audio_ms"] == 0
    d.src.external = None
    with pytest.raises(HTTPException, match="permission"):
        gate.admit(req, result)


@pytest.mark.parametrize("reason", ["tokens", "unknown"])
def test_unavailable_capacity_after_restart_blocks_capture_but_not_local_use(
    direct, service, reason
):
    d = direct
    if reason == "tokens":
        path = d.s.folder / "limits.json"
        limit = json.loads(path.read_bytes())
        limit[d.pin["provider_id"]]["tokens"] = d.s.settings.tokens_per_turn
        path.write_text(json.dumps(limit))
        d.reply(text.ANSWER)
    elif d.pin["harness_id"] == "codex":
        d.s.script.notifications = [Refused("disconnected")]
    else:
        d.s.script.before = [Refused("disconnected")]
    reply = d.c.post(BASE + "inquire", json=d.data)
    assert reply.status_code == (200 if reason == "tokens" else 409)
    control, calls, heard, _ = service
    control.situated.direct_text = d.client().app.state.direct_text
    opts = RunOptions(
        source=d.src,
        decision=d.cfg,
        decision_harness=d.dec,
        decision_effort="high",
    )
    with pytest.raises(HTTPException, match="limit"):
        control.start(Start(request_id="blocked", options=opts))
    assert not heard and not calls and len(d.prompts()) == 1
    local = RunOptions(source=d.src.model_copy(update={"external": None}))
    control.start(Start(request_id="local", options=local))
    control.thread.join(5)
    assert control.get("local")["status"] == "complete"
    assert len(heard) == len(d.prompts()) == 1
