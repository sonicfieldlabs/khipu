"""Backend regression tests for session leases, security boundaries, and queue hardening."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import subprocess
import time
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import options
from fastapi import FastAPI
from fastapi.testclient import TestClient

from khipu import (
    agent_access,
    agent_mcp,
    arrivals,
    folders,
    line,
    listening_queue,
    memory,
    pools,
    reasoning,
    recursion,
    relay,
    relay_receiver,
    sessions,
    situated,
    sqlite_util,
    station_package,
    transport,
    workspace,
)
from khipu.response_disclosure import OwnerJSONResponse
from khipu.server import create_app


def _tone(seconds: float = 2.0, rate: int = 8000, fill: bytes = b"\x01\x00") -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(fill * int(rate * seconds))
    return buf.getvalue()


def test_remote_pool_pagination_terminates_past_200_arrivals(tmp_path, monkeypatch):
    root = tmp_path / "arrivals"
    root.mkdir()
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(root))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    store = arrivals.ArrivalStore(root)
    with store.db() as db:
        for i in range(235):
            aid = f"arr_{i:024x}"
            sha = f"{i:064x}"
            payload = {
                "id": aid,
                "state": "received",
                "bytes": "present",
                "retain_until_epoch": time.time() + 14 * 86400.0,
                "title": f"Item {i}",
                "audio": {"duration_seconds": 12.0, "filename": f"clip-{i}.wav", "sha256": sha},
                "delivered_at": f"2026-11-01T00:{i // 60:02d}:{i % 60:02d}Z",
                "listenings": [],
            }
            db.execute(
                "INSERT INTO arrivals "
                "(id, sha256, received, payload, base, hold_until, present, size, busy_until) "
                "VALUES (?, ?, ?, ?, 'received', 0, 1, 1024, 0)",
                (aid, sha, 1_800_000_000.0 + i, json.dumps(payload)),
            )

    seen_refs: list[str] = []
    cursor: int | None = 0
    pages = 0
    while cursor is not None:
        pages += 1
        assert pages <= 5, "remote pool pagination looped without advancing cursor"
        page = pools.files(pools.REMOTE, limit=200, cursor=cursor)
        seen_refs.extend(row["ref"] for row in page["files"])
        cursor = page["next_cursor"]

    assert pages == 2
    assert len(seen_refs) == 235
    assert len(set(seen_refs)) == 235


def test_situated_generate_without_review_returns_break():
    saved: list[dict] = []
    loop = object.__new__(situated.SituatedLoop)
    loop.counts = {"generate": 0}
    loop.cid = "ch_1"
    loop.check = lambda: None
    loop.admit = lambda kind: None

    def call(owner, path, payload=None, **kw):
        if path == "/workspace/capabilities":
            return {"generators": [dict(id="ace-step", available=True)]}
        if path == "/workspace/render":
            return {"jobs": [{"job_id": "job_1"}]}
        if path == "/jobs/job_1":
            return {
                "job_id": "job_1",
                "status": "done",
                "metrics": {"execution_state": "settled", "receipt_ready": True},
            }
        if path == "/workspace/jobs/job_1/sounds":
            return {"items": [{"sound_id": "snd_1", "key": "a" * 64}]}
        raise AssertionError(f"Unexpected call {owner} {path}")

    loop.runner = SimpleNamespace(save=lambda c: saved.append(dict(c)), call=call)
    loop.chain = {"id": "ch_1", "moves": []}
    loop.policy = {"provider_id": "rules"}
    loop.routing_enabled = True
    loop.rules = {
        "generation_model": "ace-step",
        "generation_seconds": 5,
        "review_generation": False,
        "loop": True,
        "max_steps": 4,
    }
    loop.source = SimpleNamespace(kind="radio", ref="station_a", route_preset="basic")
    loop.rid = "akm_1"
    loop.circuit_on = False
    loop.circuit_rules = SimpleNamespace(sounding=False)

    turn = SimpleNamespace(
        step=1,
        move={"status": "pending"},
        action="generate",
        proposal_arguments={"generation_seconds": 5},
        decision={
            "id": "dec_1",
            "decision": {
                "summary": "Soft rain response",
                "next_move": {"reason": "gentle rain"},
            },
        },
    )
    result = loop.generate(turn)
    assert result is situated.BREAK
    assert turn.move["status"] == "complete"
    assert turn.move["sounds"] == [{"sound_id": "snd_1", "key": "a" * 64}]


def test_queue_agent_authorization_and_agent_access(tmp_path, monkeypatch):
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    access = agent_access.AgentAccess(tmp_path / "station" / "agents")
    access.update({"sources": {"radio": False}}, 0)

    app = create_app(
        owner_urls={
            "oida": "http://127.0.0.1:19991",
            "germ": "http://127.0.0.1:19992",
            "akousmata": "http://127.0.0.1:19993",
        }
    )
    client = TestClient(app)

    # Agent blocked from placing a prepared radio run when sources.radio is False
    run_opt = options()
    run_opt.source.kind = "radio"
    run_opt.source.ref = "locustream_1010"
    res = client.post(
        "/api/owner/queue",
        json={
            "request_id": "req-agent-radio-1",
            "prepared": {"kind": "run", "options": run_opt.model_dump(mode="json")},
        },
        headers={"X-Khipu-Agent": "arpa"},
    )
    assert res.status_code == 403
    assert "sources.radio" in res.json()["detail"]

    # Control run also enforces sources.radio for agents
    res_ctrl = client.post(
        "/api/owner/control/run",
        json={"request_id": "req-agent-radio-2", "options": run_opt.model_dump(mode="json")},
        headers={"X-Khipu-Agent": "arpa"},
    )
    assert res_ctrl.status_code == 403
    assert "sources.radio" in res_ctrl.json()["detail"]

    # Seed a preset directly into control.sqlite3 so the owner can place a queue item
    file_opt = options()
    ctrl_db = tmp_path / "station" / "control" / "control.sqlite3"
    ctrl_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite_util.transaction(ctrl_db) as db:
        db.execute("CREATE TABLE IF NOT EXISTS presets (id TEXT PRIMARY KEY, payload TEXT)")
        db.execute(
            "INSERT OR REPLACE INTO presets VALUES (?, ?)",
            (
                "basic-file",
                json.dumps(
                    {
                        "id": "basic-file",
                        "name": "Basic",
                        "options": file_opt.model_dump(mode="json"),
                    }
                ),
            ),
        )
    placed = client.post(
        "/api/owner/queue",
        json={"request_id": "req-owner-file-1", "preset": "basic-file"},
    )
    assert placed.status_code in {200, 201}
    item_id = placed.json()["id"]

    # Agent cannot bump (`first`) or cancel owner's item
    assert (
        client.post(
            f"/api/owner/queue/{item_id}/first",
            headers={"X-Khipu-Agent": "arpa"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/owner/queue/{item_id}/cancel",
            headers={"X-Khipu-Agent": "arpa"},
        ).status_code
        == 403
    )

    # Agent places own prepared item; another agent cannot cancel it, same agent can
    placed_agent = client.post(
        "/api/owner/queue",
        json={
            "request_id": "req-agent-file-1",
            "prepared": {"kind": "run", "options": file_opt.model_dump(mode="json")},
        },
        headers={"X-Khipu-Agent": "arpa"},
    )
    assert placed_agent.status_code in {200, 201}
    agent_item_id = placed_agent.json()["id"]
    assert (
        client.post(
            f"/api/owner/queue/{agent_item_id}/cancel",
            headers={"X-Khipu-Agent": "other"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/owner/queue/{agent_item_id}/cancel",
            headers={"X-Khipu-Agent": "arpa"},
        ).status_code
        == 200
    )


def test_mcp_station_redacts_persons_notes_and_jsonrpc_validation():
    ws_headers = {"X-Khipu-Workspace": "ws", "X-Khipu-Generation": "g1"}

    def fake_transport(method, path, body=None, headers=None, timeout=15):
        if path == "/runtime.json":
            return {
                "owner_controls": True,
                "workspace": {"id": "ws", "generation": "g1"},
            }, ws_headers
        if path == "/api/owner/agents/access":
            return {"persons_notes": False}, ws_headers
        if path == "/api/owner/station/preview":
            return {
                "content": [
                    {
                        "ref": "a1",
                        "account": "person",
                        "state": "shared",
                        "summary": "Secret diary",
                    },
                    {
                        "ref": "a2",
                        "account": "machine",
                        "state": "shared",
                        "summary": "Traffic hum",
                    },
                    {
                        "ref": "r1",
                        "authors": [{"kind": "person"}],
                        "state": "shared",
                        "text": "Private",
                    },
                    {
                        "ref": "r2",
                        "authors": [{"kind": "agent", "label": "arpa"}],
                        "state": "shared",
                        "text": "Log",
                    },
                ],
            }, ws_headers
        raise AssertionError(f"Unexpected path {path}")

    srv = agent_mcp.KhipuAgentServer(
        profile="read",
        agent="arpa",
        origin="http://127.0.0.1:5180",
        workspace="ws",
        transport=fake_transport,
    )
    out = srv.t_station({})
    by_ref = {item["ref"]: item for item in out["content"]}
    assert by_ref["a1"]["state"] == "not_shared" and "summary" not in by_ref["a1"]
    assert by_ref["r1"]["state"] == "not_shared" and "text" not in by_ref["r1"]
    assert by_ref["a2"]["state"] == "shared"
    assert by_ref["r2"]["state"] == "shared"

    # JSON-RPC validation rejects bool id, non-string method, non-dict params
    bad_id = srv.handle({"jsonrpc": "2.0", "id": True, "method": "tools/list"})
    assert bad_id["error"]["code"] == -32600
    bad_method = srv.handle({"jsonrpc": "2.0", "id": 1, "method": 123})
    assert bad_method["error"]["code"] == -32600
    bad_params = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": ["bad"]})
    assert bad_params["error"]["code"] == -32602

    # Oversized JSON-RPC line rejected safely in serve()
    oversized = "x" * (2 * 1024 * 1024 + 16) + "\n"
    stdout = io.StringIO()
    agent_mcp.serve(srv, stdin=io.StringIO(oversized), stdout=stdout)
    reply = json.loads(stdout.getvalue().strip())
    assert reply["error"]["code"] == -32600


def test_decision1_live_window_lease_relisten_dynamic_ears_and_release(
    service, tmp_path, monkeypatch
):
    control, calls, seen, _record = service
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_lease")

    from khipu.circuit_view import stations as view_stations
    from khipu.source_inputs import RADIOS

    radios = {r["id"] for r in RADIOS}
    rows = [r for r in view_stations([])["stations"] if r["analysis"] and r["id"] in radios]
    station_a, station_b = rows[0]["id"], rows[1]["id"]

    released_paths: list[str] = []
    seen_leases: list[dict | None] = []
    previous_call = control.call
    previous_listen = control.listen
    expires = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()

    def call(owner, path, payload=None, **kwargs):
        if path == "/sources/capture":
            return {
                "sources": [
                    dict(id=station_a, consent="granted"),
                    dict(id=station_b, consent="granted"),
                ]
            }
        if path == "/listening/options":
            base_opts = previous_call(owner, path, payload, **kwargs)
            base_opts["controls"] = {
                "modes": [
                    "musical-aesthetic-listening",
                    "ecological-posthuman-listening",
                    "signal-inspection-listening",
                ]
            }
            return base_opts
        if path.startswith("/sources/window-leases/") and kwargs.get("method") == "DELETE":
            released_paths.append(path)
            return {
                "id": "lease_1",
                "sha256": "a" * 64,
                "status": "released",
                "audio_deleted": True,
            }
        if path == "/reasoning/workspace/routing/jobs":
            offered = payload["context"]["candidates"]
            if not any(c["id"] == "relisten_0" for c in offered):
                pick = offered[0]
            elif len(seen_leases) == 1:
                pick = next(c for c in offered if c["id"] == "relisten_0")
            else:
                pick = next(c for c in offered if c["id"].startswith("station_"))
            return {
                "status": "complete",
                "result": {
                    "provider_id": "akouo",
                    "proposal": {"candidate_id": pick["id"], "arguments": pick["arguments"]},
                },
            }
        return previous_call(owner, path, payload, **kwargs)

    def listen(source, *, operation_id):
        from khipu.listening import WINDOW_LEASE

        intent = WINDOW_LEASE.get()
        seen_leases.append(intent)
        res = previous_listen(source, operation_id=operation_id)
        res["result"]["listening_event"]["audio_route"] = {
            "kind": "signal",
            "confidence": 0.91,
            "preset": "signal",
            "primary_ear": "signal-inspection-listening",
        }
        if intent and "seconds" in intent:
            res["window_lease"] = {
                "status": "leased",
                "id": "lease_1",
                "sha256": "a" * 64,
                "expires_at": expires,
            }
        return res

    control.call = call
    control.listen = listen

    preset = options()
    preset.source.seconds = 10.0
    with control.db() as db:
        db.execute(
            "INSERT INTO presets VALUES (?, ?)",
            (
                "radio",
                json.dumps(dict(id="radio", name="Radio", options=preset.model_dump(mode="json"))),
            ),
        )

    clock_val = [1_800_000_000.0]
    svc = sessions.SessionService(
        control,
        clock=lambda: clock_val[0],
        free=lambda _p: 500 * 1024**3,
        pressure=lambda: "normal",
    )
    svc.decision_sleep = lambda _s: None
    order = {
        "title": "Held live window",
        "sources": {"radio": {"stations": [station_a, station_b]}},
        "timing": {"form": "bounded", "sounds": 1},
        "recursion": {"enabled": True, "decider": "akouo", "lease_seconds": 120},
        "listening": {"preset": "radio"},
    }
    preview = svc.prepare(order)[0]
    assert preview["decider"] == {"kind": "router", "provider": "akouo"}
    started = svc.start(order, preview["digest"], origin={"ingress": "loopback"})
    svc.live[started["id"]]["thread"].join(20)
    final = svc.get(started["id"])

    assert final["end"] == "sounds_heard", repr(final.get("end_reason"))
    assert seen_leases[0] == {"seconds": 120.0}
    assert seen_leases[1] == {"id": "lease_1", "sha256": "a" * 64}
    # Jev's primary_ear ("signal-inspection-listening") promoted to relisten_0 ahead of CIRCUIT_MODES
    assert seen[1].listening_mode == "signal-inspection-listening"
    assert any(p.startswith("/sources/window-leases/lease_1?") for p in released_paths)


def test_session_last_file_relisten_no_index_error(service, tmp_path, monkeypatch):
    control, calls, seen, _record = service
    root = tmp_path / "sounds"
    (root / "one").mkdir(parents=True)
    (root / "one" / "solo.wav").write_bytes(_tone(10.0))
    monkeypatch.setenv("KHIPU_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    monkeypatch.setenv("KHIPU_WORKSPACE_ID", "ws_solo")
    pool = pools.save_pool(
        "solo",
        pools.PoolChanges(name="Solo", folders=[pools.FolderChange(path=str(root / "one"))]),
        0,
    )
    pools.read_folder("solo", pool["folders"][0]["id"])

    previous_call = control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/listening/options":
            base_opts = previous_call(owner, path, payload, **kwargs)
            base_opts["controls"] = {"modes": ["musical-aesthetic-listening"]}
            return base_opts
        if path == "/reasoning/workspace/routing/jobs":
            offered = payload["context"]["candidates"]
            pick = offered[0]
            return {
                "status": "complete",
                "result": {
                    "provider_id": "akouo",
                    "proposal": {"candidate_id": pick["id"], "arguments": pick["arguments"]},
                },
            }
        return previous_call(owner, path, payload, **kwargs)

    control.call = call
    preset = options()
    preset.source.seconds = 10.0
    with control.db() as db:
        db.execute(
            "INSERT INTO presets VALUES (?, ?)",
            (
                "whole",
                json.dumps(dict(id="whole", name="Whole", options=preset.model_dump(mode="json"))),
            ),
        )
    svc = sessions.SessionService(
        control,
        clock=lambda: 1_800_000_000.0,
        free=lambda _p: 500 * 1024**3,
        pressure=lambda: "normal",
    )
    svc.decision_sleep = lambda _s: None
    order = {
        "title": "Single file relisten",
        "sources": {"pools": [{"pool": "solo"}]},
        "timing": {"form": "bounded", "hours": 1},
        "recursion": {"enabled": True, "decider": "akouo"},
        "listening": {"preset": "whole"},
    }
    preview = svc.prepare(order)[0]
    started = svc.start(order, preview["digest"], origin={"ingress": "loopback"})
    svc.live[started["id"]]["thread"].join(20)
    final = svc.get(started["id"])

    assert final["end"] == "heard_all", repr(final.get("end_reason"))
    assert final["windows"] == 2
    assert seen[1].listening_mode == "musical-aesthetic-listening"


def test_session_records_child_table_preserves_past_500_moves(service, tmp_path, monkeypatch):
    control, _calls, _seen, _record = service
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    svc = sessions.SessionService(
        control,
        clock=lambda: 1_800_000_000.0,
        free=lambda _p: 500 * 1024**3,
        pressure=lambda: "normal",
    )
    sid = "ses_" + "1" * 24
    value = {
        "contract": sessions.SESSION,
        "id": sid,
        "title": "Long",
        "order": {
            "listening": {"preset": "whole"},
            "timing": {"form": "open"},
            "recursion": {"enabled": False},
        },
        "state": "ended",
        "started_epoch": 1_800_000_000.0,
        "ended_epoch": 1_800_001_000.0,
        "sounds": 505,
        "windows": 505,
        "moves": [],
        "marks": [],
        "dropped": {},
        "plan": {"base": {"source": {"route_preset": "basic"}}},
    }
    for seq in range(1, 506):
        move = {
            "move": seq,
            "source": f"folder:file-{seq:04d}.wav",
            "record": f"akm_{seq:04d}",
            "status": "complete",
        }
        svc._record_move(sid, move)
        value["moves"].append(move)
    value["moves"] = value["moves"][-sessions.MAX_MOVES :]
    svc.save(value)

    assert all(m["record"] != "akm_0001" for m in value["moves"])
    assert "folder:file-0001.wav" in svc._heard_sources(value)
    assert svc._record_to_source(value)["akm_0001"] == "folder:file-0001.wav"
    brief = svc.brief(sid)
    assert len(brief["heard"]["by_source"]) == 505
    rep = svc.write_report(
        sid,
        "rep_long-1",
        {
            "title": "Summary",
            "text": "Cites first window.",
            "cites": ["akm_0001"],
            "expected_revision": 0,
        },
    )
    assert rep["cites"] == ["akm_0001"]
    assert "folder:file-0001.wav" in rep["basis"]["sources"]


def test_session_workspace_context_on_radio_and_yielded_seconds_and_skip_resting(
    service, tmp_path, monkeypatch
):
    control, _calls, _seen, _record = service
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))
    now_t = [1_800_000_000.0]
    svc = sessions.SessionService(
        control, clock=lambda: now_t[0], free=lambda _p: 500 * 1024**3, pressure=lambda: "normal"
    )
    svc.decision_sleep = lambda _s: None

    val = {
        "order": {
            "timing": {"form": "bounded", "hours": 1.0},
            "selection": {"mode": "all", "order": "listed"},
        },
        "started_epoch": now_t[0] - 4000.0,
        "yielded_seconds": 1000.0,
        "sounds": 0,
        "computer": {},
    }
    live = {"stop": SimpleNamespace(is_set=lambda: False), "reason": None}
    assert svc._bounds(val, live) is None
    assert svc._time_left(val) == pytest.approx(600.0)

    queried_acoustic = []
    previous_call = control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/api/acoustic/query":
            queried_acoustic.append(payload)
            return {"results": [{"asset_id": "record:akm_related"}]}
        if path == "/api/records/akm_related":
            return {"record": {"auditum": {"listenings": [{"listener_type": "agent"}]}}}
        if path == "/reasoning/workspace/routing/jobs":
            offered = payload["context"]["candidates"]
            return {
                "status": "complete",
                "result": {
                    "provider_id": "akouo",
                    "proposal": {
                        "candidate_id": offered[0]["id"],
                        "arguments": offered[0]["arguments"],
                    },
                },
            }
        return previous_call(owner, path, payload, **kwargs)

    control.call = call
    sid = "ses_" + "2" * 24
    radio_val = {
        "id": sid,
        "title": "Workspace radio",
        "order": {
            "recursion": {"enabled": True, "context": "workspace", "decider": "local_planner"},
            "timing": {"form": "open"},
        },
        "plan": {"slots": [{"kind": "radio", "key": "st1", "label": "St 1"}]},
        "cursor": {"slot": 0, "file": 0, "window": 0, "stay_started": None},
        "memory": recursion.empty_memory(),
        "dropped": {},
        "moves": [],
        "decisions": 0,
    }
    svc.save(radio_val)
    svc._decide(
        radio_val,
        radio_val["plan"]["slots"][0],
        [],
        "akm_cur",
        {"kind": "radio", "ref": "st1", "label": "St 1"},
        {"modes": []},
    )
    assert queried_acoustic, "radio slot with context='workspace' must query acoustic retrieval"
    decs = svc.decisions(sid)
    assert decs[0]["decider"]["provider"] == "akouo"
    assert decs[0]["decider"]["fallback_from"] == "local_ecology"

    woke = [False]
    fake_live = {
        "thread": SimpleNamespace(is_alive=lambda: True),
        "run": None,
        "skip": False,
        "wake": SimpleNamespace(set=lambda: woke.__setitem__(0, True)),
    }
    svc.live[sid] = fake_live
    res = svc.skip()
    assert res == {"session": sid, "run": None}
    assert woke[0] is True
    assert fake_live["skip"] is False


def test_transport_yields_resting_pulsed_session():
    yields = []
    fake_sessions = SimpleNamespace(
        running=lambda: {"id": "ses_rest", "background": False, "yielding": False, "resting": True},
        request_yield=lambda sid, reason: yields.append((sid, reason)),
        yielded=lambda: [],
    )
    mgr = object.__new__(transport.Transport)
    mgr._sessions = lambda: fake_sessions
    mgr.queue = SimpleNamespace(peek=lambda: {"id": "q1", "next": False})
    mgr.dispatch_queued = lambda: None
    mgr.line_step()
    assert yields == [("ses_rest", "an item of the line")]


def test_line_workspace_registry_and_request_id_and_sources_bern_europe(tmp_path):
    sources_path = Path(__file__).resolve().parents[1] / "src" / "khipu" / "sources.json"
    entries = json.loads(sources_path.read_text())["sources"]
    bern = next(e for e in entries if e["id"] == "locustream_2835")
    assert bern["place"]["region"] == "Europe"

    reg = workspace.WorkspaceRegistry(tmp_path / "custom-ws-root")
    reg.create(slug="alpha", name="Alpha", kind="manual")
    alpha_q = listening_queue.ListeningQueue(reg.workspaces / "alpha" / "station" / "control")
    alpha_q.enqueue(
        identifier=listening_queue.new_identifier(),
        request_id="req-alpha-waiting-1",
        kind="run",
        body={"options": options().model_dump(mode="json")},
        preset=None,
        origin={"ingress": "loopback"},
        arrival_id=None,
        summary={"label": "Alpha run"},
        expires=time.time() + 3600,
    )
    q_dir = tmp_path / "station" / "control"
    q_dir.mkdir(parents=True)
    q = listening_queue.ListeningQueue(q_dir)
    item, _created, _expired = q.enqueue(
        identifier=listening_queue.new_identifier(),
        request_id="req-line-match-1",
        kind="run",
        body={"options": options().model_dump(mode="json")},
        preset=None,
        origin={"ingress": "loopback"},
        arrival_id=None,
        summary={"label": "My run"},
        expires=time.time() + 3600,
    )

    fake_transport = SimpleNamespace(
        mode="running",
        queue=q,
        store=SimpleNamespace(
            list=lambda: [], upcoming=lambda: [], entries=lambda: [], clock=time.time
        ),
    )
    app = FastAPI()
    app.include_router(
        line.build_router(
            q,
            lambda: SimpleNamespace(running=lambda: None, yielded=lambda: []),
            lambda: fake_transport,
            lambda: SimpleNamespace(list=lambda: [], get=lambda _i: None, threads={}),
            lambda: SimpleNamespace(list=lambda: [], live={}),
            workspace=SimpleNamespace(id="ws_here", slug="here"),
            workspace_registry=reg,
        )
    )
    client = TestClient(app)
    resp = client.get("/api/owner/line?request_id=req-line-match-1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["requested"]["id"] == item["id"]
    assert any(e["workspace"] == "alpha" and e["waiting"] == 1 for e in body["elsewhere"])


def test_station_package_accepts_extended_audio_formats():
    digest = "a" * 64
    for ext in (
        "wav",
        "flac",
        "mp3",
        "ogg",
        "oga",
        "m4a",
        "opus",
        "aiff",
        "aif",
        "webm",
        "aac",
        "caf",
    ):
        manifest = {
            "contract": station_package.CONTRACT,
            "audience": "local",
            "created_at": "2026-11-01T00:00:00Z",
            "session": {"kind": "run", "id": "s1", "key": "run:s1"},
            "producer": {"system": "khipu", "version": "0.15.0"},
            "sharing": {"content": {"summary": True}},
            "counts": {"timeline": 0, "content": 0, "audio_included": 1, "audio_bytes": 100},
            "cannot_establish": [],
            "files": [
                {"path": "timeline.json", "sha256": digest, "bytes": 10},
                {"path": "content.json", "sha256": digest, "bytes": 10},
                {"path": "audio.json", "sha256": digest, "bytes": 10},
                {"path": f"audio/{digest}.{ext}", "sha256": digest, "bytes": 100},
            ],
        }
        assert station_package.validate_manifest(manifest) == manifest
        assert ("." + ext) in station_package.FILE_TYPES


def test_security_reasoning_provider_id_memory_tailnet_and_relay_receiver(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(reasoning.build_router({"oida": "http://127.0.0.1:19991"}))
    client = TestClient(app)
    assert (
        client.put("/api/owner/reasoning/providers/bad$id/credential", json={}).status_code == 400
    )
    assert client.delete("/api/owner/reasoning/providers/..evil/credential").status_code == 400

    mem_app = FastAPI()

    @mem_app.middleware("http")
    async def mark_tailnet(request, call_next):
        request.state.ingress = "tailnet"
        return await call_next(request)

    monkeypatch.setattr(
        memory, "owner_request", lambda *a, **kw: {"memory": {"session_id": "s1"}, "steps": []}
    )
    mem_app.include_router(memory.build_router({"akousmata": "http://127.0.0.1:8866"}))
    mem_client = TestClient(mem_app)
    assert mem_client.get("/api/owner/memory/runs/s1").json()["navigator"] is None

    rec = relay_receiver.Receiver(tmp_path / "rx", "/sessions")
    blob_bytes = b"hello"
    sha = hashlib.sha256(blob_bytes).hexdigest()
    rec.blob(sha, blob_bytes)
    with pytest.raises(ValueError, match="unsafe manifest file path"):
        rec.received(
            {
                "contract": "khipu/relay/v1",
                "session": "ses_" + "a" * 24,
                "idempotency_key": "k1",
                "part": {"index": 1},
                "manifest": {"files": [{"path": "../escape.txt", "sha256": sha}]},
            },
            authorized=True,
        )


def test_relay_disabled_tick_and_prune(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    svc = relay.RelayService(tmp_path / "relay", ws, lambda: None)
    # Disabled relay tick returns [] immediately without touching outbox
    assert svc.tick() == []
    # Stuck pending handoff gets reset by hand_again() with updated settings
    sid = "ses_" + "3" * 24
    svc.settings.update({"enabled": True, "address": "http://127.0.0.1:5320/sessions"}, 0)
    svc._session = lambda _sid: {"id": sid, "state": "ended", "ended_at": "2026-11-01T00:00:00Z"}
    svc._save(
        {
            "contract": relay.CONTRACT,
            "session": sid,
            "part": 1,
            "state": "pending",
            "attempts": 2,
            "next_epoch": 9_999_999_999.0,
            "reason": "old address",
            "settings": {"address": "http://127.0.0.1:9999/old"},
        }
    )
    retried = svc.hand_again(sid)
    assert retried["state"] == "pending"
    assert retried["reason"] is None
    assert retried["settings"]["address"] == "http://127.0.0.1:5320/sessions"
    assert retried["next_epoch"] < 9_000_000_000.0
    # Outbox pruning removes old handed outbox directories safely
    outbox = svc.root / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    old_dir = outbox / "old-pkg"
    old_dir.mkdir()
    (old_dir / "manifest.json").write_text("{}")
    done_entry = {
        "contract": relay.CONTRACT,
        "session": "ses_" + "4" * 24,
        "part": 1,
        "state": "handed",
        "handed_at": "2020-01-01T00:00:00Z",
        "publication": "old-pkg",
    }
    svc._save(done_entry)
    svc.prune(keep=0)
    assert not old_dir.exists()


def test_folders_zero_copy_inspect_sqlite_util_and_owner_json_response(tmp_path, monkeypatch):
    db_path = tmp_path / "test #1.sqlite3"
    with sqlite_util.transaction(db_path) as db:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
        db.execute("CREATE TABLE t (k TEXT)")
        db.execute("INSERT INTO t VALUES ('ok')")
    with sqlite_util.readonly(db_path) as rdb:
        assert rdb.execute("SELECT k FROM t").fetchone()[0] == "ok"
        with pytest.raises(sqlite3.OperationalError):
            rdb.execute("INSERT INTO t VALUES ('nope')")

    monkeypatch.setenv("KHIPU_FOLDER_ROOTS", str(tmp_path))
    wav_path = tmp_path / "clip.wav"
    data = _tone(1.5)
    wav_path.write_bytes(data)

    def fake_run(cmd, **kwargs):
        assert str(wav_path) in cmd
        return SimpleNamespace(
            stdout=json.dumps({"format": {"duration": "1.5"}, "streams": [{"sample_rate": "8000"}]})
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    info = folders.inspect(wav_path, time.monotonic() + 10.0, [10 * 1024 * 1024])
    assert info["sha256"] == hashlib.sha256(data).hexdigest()
    assert info["duration"] == pytest.approx(1.5)

    resp = OwnerJSONResponse({"a": 1})
    assert resp._rendered is False
    assert resp._content == {"a": 1}


def test_control_auto_fallback_when_jev_offline(service):
    control, _calls, _seen, _record = service
    previous_call = control.call

    def call(owner, path, payload=None, **kwargs):
        if path == "/listening/options":
            opts = previous_call(owner, path, payload, **kwargs)
            opts["route_presets"] = [
                p for p in opts["route_presets"] if p["id"] not in {"auto", "auto-speech"}
            ]
            return opts
        return previous_call(owner, path, payload, **kwargs)

    control.call = call
    opt = options()
    opt.source.route_preset = "auto"
    # Preflight falls back to `basic` instead of refusing `auto` with 400 when Jev is offline
    control.preflight(opt)


def test_stack_jev_roots_includes_arrivals(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "khipu_stack_script", Path(__file__).resolve().parents[1] / "scripts" / "stack.py"
    )
    stack_mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(stack_mod)

    op_root = tmp_path / "operator"
    trial_root = tmp_path / "trial"
    op_root.mkdir()
    trial_root.mkdir()
    monkeypatch.setenv("KHIPU_ARRIVALS_ROOT", str(tmp_path / "custom-arrivals"))
    sup = object.__new__(stack_mod.Supervisor)
    sup.config = {"operator_root": str(op_root), "trial_root": str(trial_root)}
    roots = sup.jev_roots()
    assert str((op_root / "arrivals").resolve()) in roots
    assert str((tmp_path / "custom-arrivals").resolve()) in roots
