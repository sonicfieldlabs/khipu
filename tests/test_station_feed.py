"""The Listening Station feed, its routes, and the Station section's owner routes.

A temporary workspace is built from the constructed receipts in
``docs/contracts/station/fixtures/receipts.synthetic.json``; the owners are fakes
that answer the exact paths Khipu reads. Strings containing CANARY are content.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import wave
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from khipu import station_projection as sp
from khipu.station_api import StationService, build_router, scrub
from khipu.station_feed import Journal, OwnerReads, ResetRequired
from khipu.station_settings import CONTRACT as SETTINGS_CONTRACT

FIXTURES = Path(__file__).resolve().parent.parent / "docs" / "contracts" / "station" / "fixtures"
GENERATED_KEY = "1" * 64
EXCERPT_KEY = "2" * 64
LOOPBACK = ("127.0.0.1", 50000)


def receipts() -> dict:
    return json.loads((FIXTURES / "receipts.synthetic.json").read_text(encoding="utf-8"))


def write_workspace(root: Path, data: dict) -> None:
    def table(
        relative, name, rows, columns="id TEXT PRIMARY KEY, updated TEXT, payload TEXT", values=None
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
        for row in rows:
            db.execute(
                f"INSERT OR REPLACE INTO {name} VALUES ({','.join('?' * len(values(row)))})",
                values(row),
            )
        db.commit()
        db.close()

    updated = lambda r: (r["id"], r.get("updated_at") or r.get("created_at"), json.dumps(r))  # noqa: E731
    table("station/control/control.sqlite3", "runs", data["runs"], values=updated)
    table("station/control/programs.sqlite3", "programs", data["programs"], values=updated)
    table(
        "station/control/programs.sqlite3",
        "swarms",
        data["swarms"],
        "id TEXT PRIMARY KEY, payload TEXT",
        lambda r: (r["id"], json.dumps(r)),
    )
    table(
        "station/control/programs.sqlite3",
        "transport_state",
        [{"mode": "running"}],
        "id INTEGER PRIMARY KEY, mode TEXT",
        lambda r: (1, r["mode"]),
    )
    table("station/situated/chains.sqlite3", "chains", data["chains"], values=updated)
    table("station/discovery/discovery.sqlite3", "runs", data["discoveries"], values=updated)
    table(
        "station/monitoring/operations.sqlite3",
        "operations",
        data["operations"],
        "id TEXT PRIMARY KEY, created TEXT, payload TEXT",
        lambda r: (r["id"], r["created_at"], json.dumps(r)),
    )


class Owners:
    """Fake Oída, Akousmata and GERM, answering only the paths Khipu reads."""

    def __init__(self, tmp: Path):
        data = receipts()
        self.records = {r["akousma_id"]: r for r in data["records"]}
        self.withheld: set[str] = set()
        self.undisclosed: set[str] = set()
        generated = data["runs"][0]["results"]["sounds"][0]
        self.library = [
            {**generated, "key": GENERATED_KEY},
            {
                "sound_id": "sound_library_CANARY_excerpt_name",
                "key": EXCERPT_KEY,
                "kind": "recording",
                "title": "CANARY excerpt title",
                "memory_ids": ["akm_synthetic_a"],
                "created_at": "2026-09-23T10:00:40+00:00",
            },
        ]
        self.samples: list[dict] = []
        # Oída's batch of states and digests (`oida/archive-digests/v1`); an older Oída has none.
        self.digests, self.digest_requests, self.whole_reads = True, 0, 0
        self.audio = {}
        for key in (GENERATED_KEY, EXCERPT_KEY):
            path = tmp / "germ-audio" / f"{key[:4]}.wav"
            path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(8000)
                out.writeframes(
                    b"".join(
                        struct.pack("<h", int(8000 * ((i % 80) / 40 - 1))) for i in range(8000)
                    )
                )
            self.audio[key] = path

    def __call__(self, origin, path, data=None, **_):
        owner = {"http://oida": "oida", "http://akousmata": "akousmata", "http://germ": "germ"}[
            origin
        ]
        url = urlsplit(path)
        if owner == "akousmata" and url.path == "/api/records":
            offset = int(parse_qs(url.query).get("offset", ["0"])[0])
            cards = [{k: v for k, v in r.items()} for r in self.records.values()]
            return {"records": cards[offset : offset + 101]}
        if owner == "oida" and url.path == "/reasoning/workspace/routing/archive/visibility":
            ids = json.loads(data)["ids"]
            return {"states": {i: "withheld" if i in self.withheld else "available" for i in ids}}
        if owner == "oida" and url.path == "/reasoning/workspace/routing/archive/digests":
            if not self.digests:
                raise HTTPException(405, "Method Not Allowed")
            self.digest_requests += 1
            views = {}
            for i in json.loads(data)["ids"]:
                record = self.records.get(i)
                if i in self.withheld:
                    views[i] = {"state": "withheld", "record_sha256": None}
                elif record is None:
                    views[i] = {"state": "unavailable", "record_sha256": None}
                else:
                    raw = json.dumps(
                        record, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                    )
                    views[i] = {
                        "state": "available",
                        "record_sha256": hashlib.sha256(raw.encode()).hexdigest(),
                    }
            return {"contract": "oida/archive-digests/v1", "views": views}
        if owner == "oida" and url.path.startswith("/reasoning/workspace/routing/archive/"):
            self.whole_reads += 1
            rid = url.path.rsplit("/", 1)[1]
            state = "withheld" if rid in self.withheld else "available"
            return {"view": {"state": state}, "record": self.records.get(rid)}
        if owner == "oida" and url.path == "/reasoning/workspace/routing/disclosure":
            return {"states": {i: i not in self.undisclosed for i in json.loads(data)["ids"]}}
        if owner == "oida" and url.path == "/sources/research-samples":
            return {"contract": "oida/research-samples/v1", "samples": self.samples}
        if (
            owner == "oida"
            and url.path.startswith("/sources/research-samples/")
            and url.path.endswith("/resolve")
        ):
            sample = next((s for s in self.samples if s["id"] == url.path.split("/")[3]), None)
            if sample is None:
                raise HTTPException(404, "No sample")
            return {
                "contract": "oida/research-sample-location/v1",
                "sample": sample,
                "path": str(self.sample_root / f"{sample['id']}.wav"),
            }
        if owner == "germ" and url.path.endswith("/authorization"):
            key = url.path.split("/")[3]
            item = next((item for item in self.library if item["key"] == key), None)
            if item is None:
                raise HTTPException(404, "No longer authorized")
            return {
                **item,
                "contract": "germ/audio-authorization/v1",
                "path": str(self.audio.get(key, self.audio[GENERATED_KEY])),
            }
        if owner == "germ" and url.path == "/workspace/library":
            return {"items": self.library}
        if (
            owner == "germ"
            and url.path.startswith("/library/audio/")
            and url.path.endswith("/resolve")
        ):
            return {"path": str(self.audio[url.path.split("/")[3]])}
        raise AssertionError(f"unexpected owner read {owner} {path}")


ORIGINS = {"oida": "http://oida", "akousmata": "http://akousmata", "germ": "http://germ"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    write_workspace(workspace, receipts())
    owners = Owners(tmp_path)
    monkeypatch.setenv("GERM_OUTPUT_DIR", str(tmp_path / "germ-audio"))
    service = StationService(
        workspace / "station" / "feed", workspace, ORIGINS, OwnerReads(ORIGINS, owners)
    )
    app = FastAPI()

    @app.middleware("http")
    async def ingress(request: Request, call_next):
        if request.headers.get("x-test-ingress") == "tailnet":
            request.state.ingress = "tailnet"
        return await call_next(request)

    app.include_router(build_router(ORIGINS, service_factory=lambda: service))
    client = TestClient(app, client=LOOPBACK)
    return dict(service=service, owners=owners, client=client, workspace=workspace, app=app)


def share(world, **changes) -> None:
    svc = world["service"]
    revision = svc.settings.read()["revision"]
    svc.settings.update({"enabled": True, **changes}, revision)


# ── journal ──────────────────────────────────────────────────────────────────


def test_the_journal_is_idempotent_paged_and_refuses_stale_cursors(tmp_path):
    journal = Journal(tmp_path)
    events = sp.timeline(
        sp.Receipts(**{k: v for k, v in receipts().items() if k != "note"}), "swarm:swarm-synthetic"
    )["events"]
    assert journal.insert(events) == len(events)
    assert journal.insert(events) == 0
    epoch = journal.epoch
    first = journal.read(epoch=None, after=0, limit=10)
    assert len(first["events"]) == 10 and first["has_more"]
    rest = journal.read(epoch=epoch, after=first["offset"], limit=500)
    assert len(first["events"]) + len(rest["events"]) == len(events)
    assert [e["seq"] for e in first["events"] + rest["events"]] == list(range(1, len(events) + 1))
    with pytest.raises(ResetRequired):
        journal.read(epoch="another", after=0)
    with pytest.raises(ResetRequired):
        journal.read(epoch=None, after=3)
    with pytest.raises(ResetRequired):
        journal.read(epoch=epoch, after=10_000)
    graph_only = journal.read(epoch=epoch, after=0, limit=500, families={"graph"})
    assert graph_only["events"] and {e["family"] for e in graph_only["events"]} == {"graph"}


def test_record_numbers_are_workspace_ordinals_and_survive_a_reset(tmp_path):
    journal = Journal(tmp_path)
    cards = [receipts()["records"][2], receipts()["records"][0]]
    journal.insert(
        [e for c in cards for e in sp.record_events(c, basis="reconstructed_from_receipt")]
    )
    assert journal.ordinals() == {"akm_synthetic_older": 1, "akm_synthetic_a": 2}
    journal.reset()
    assert journal.count() == 0
    journal.insert(
        [
            e
            for c in receipts()["records"]
            for e in sp.record_events(c, basis="reconstructed_from_receipt")
        ]
    )
    assert journal.ordinals() == {
        "akm_synthetic_older": 1,
        "akm_synthetic_a": 2,
        "akm_synthetic_review": 3,
    }
    numbered = {e["subject"]["id"]: e["facts"]["ordinal"] for e in journal.tail(10)}
    assert numbered["akm_synthetic_review"] == 3


# ── projector ────────────────────────────────────────────────────────────────


def test_the_first_pass_reconstructs_and_later_changes_are_observed_live(world):
    svc = world["service"]
    written = svc.projector.tick()
    assert written > 50
    events = svc.journal.tail(1000)
    assert {e["basis"] for e in events if e["family"] != "graph"} == {"reconstructed_from_receipt"}
    assert not any("observed_at" in e for e in events if e["family"] != "graph")
    assert {e["kind"] for e in events} >= {
        "run.admitted",
        "program.step",
        "memory.record_retained",
        "sounding.available",
        "graph.node_added",
        "transport.mode",
    }
    assert svc.projector.tick() == 0

    # A run gains a step: its new events are observed live, with the projector's clock.
    data = receipts()
    run = data["runs"][2]
    run["steps"].append(
        {"stage": "reasoning", "at": "2026-09-23T10:03:05+00:00", "latency_ms": 900}
    )
    run["updated_at"] = "2026-09-23T10:03:30+00:00"
    db = sqlite3.connect(world["workspace"] / "station/control/control.sqlite3")
    db.execute(
        "UPDATE runs SET updated=?, payload=? WHERE id=?",
        (run["updated_at"], json.dumps(run), run["id"]),
    )
    db.commit()
    db.close()
    assert svc.projector.tick() >= 1
    fresh = [e for e in svc.journal.tail(5) if e["kind"] == "run.stage_completed"]
    assert fresh and fresh[-1]["basis"] == "observed_live" and fresh[-1]["observed_at"]
    assert fresh[-1]["facts"]["stage"] == "reasoning"


def test_swarm_lanes_reach_live_runs(world):
    svc = world["service"]
    svc.projector.tick()
    lanes = {
        e["refs"]["run"]: e["actor"]["lane"]
        for e in svc.journal.tail(1000)
        if e["kind"] == "run.admitted"
    }
    assert lanes == {
        "run-synthetic-a": "listener-1",
        "run-synthetic-c": "listener-1",
        "run-synthetic-b": "listener-2",
    }


def test_a_record_that_becomes_withheld_keeps_its_number_and_says_so(world):
    svc = world["service"]
    svc.projector.tick()
    number = svc.journal.ordinals()["akm_synthetic_a"]
    world["owners"].withheld.add("akm_synthetic_a")
    svc.projector.owner_at = svc.projector.visibility_at = 0
    svc.projector.reads.cache.clear()
    svc.projector.tick()
    withheld = [e for e in svc.journal.tail(50) if e["kind"] == "memory.record_withheld"]
    assert len(withheld) == 1
    assert withheld[0]["facts"] == {"ordinal": number, "visibility": "withheld"}
    assert svc.journal.ordinals()["akm_synthetic_a"] == number


def test_a_transport_change_is_one_event(world):
    svc = world["service"]
    svc.projector.tick()
    db = sqlite3.connect(world["workspace"] / "station/control/programs.sqlite3")
    db.execute("UPDATE transport_state SET mode='paused'")
    db.commit()
    db.close()
    svc.projector.tick()
    svc.projector.tick()
    modes = [e["facts"]["mode"] for e in svc.journal.tail(1000) if e["kind"] == "transport.mode"]
    assert modes == ["running", "paused"]


def test_an_owner_outage_does_not_stop_the_khipu_feed(world):
    svc = world["service"]

    def down(*_args, **_kwargs):
        raise ConnectionError("owner down")

    svc.reads.request = down
    assert svc.projector.tick() > 20
    assert svc.projector.health["owner_reads"].startswith("owner down")
    assert not [e for e in svc.journal.tail(1000) if e["family"] == "graph"]


# ── Station routes ───────────────────────────────────────────────────────────


def test_the_station_routes_follow_khipus_peer_rule_and_answer_only_its_own_pages(world):
    client = world["client"]
    assert client.get("/api/station/v1/hello").status_code == 403  # sharing is off by default
    share(world)
    assert client.get("/api/station/v1/hello").status_code == 200
    # A token from the retired pairing is neither needed nor checked.
    stale = {"Authorization": "Bearer from-a-retired-pairing"}
    assert client.get("/api/station/v1/hello", headers=stale).status_code == 200
    serve = client.get("/api/station/v1/hello", headers={"x-test-ingress": "tailnet"})
    assert serve.status_code == 200
    remote = TestClient(world["app"], client=("203.0.113.9", 50000))
    assert remote.get("/api/station/v1/hello").status_code == 403
    for site in ("cross-site", "same-site"):
        refused = client.get("/api/station/v1/hello", headers={"sec-fetch-site": site})
        assert refused.status_code == 403
    same = client.get("/api/station/v1/hello", headers={"sec-fetch-site": "same-origin"})
    assert same.status_code == 200
    elsewhere = {"origin": "https://elsewhere.example"}
    assert client.get("/api/station/v1/hello", headers=elsewhere).status_code == 403
    own = {"origin": "http://testserver"}
    assert client.get("/api/station/v1/hello", headers=own).status_code == 200
    assert client.post("/api/station/v1/feed").status_code == 405
    svc = world["service"]
    svc.settings.update({"enabled": False}, svc.settings.read()["revision"])
    assert client.get("/api/station/v1/hello").status_code == 403


def test_the_pairing_routes_are_gone(world):
    client = world["client"]
    assert client.post("/api/owner/station/pairing", json={"label": "desk"}).status_code == 404
    assert client.delete("/api/owner/station/pairing/pair_000000000000").status_code == 404
    assert "clients" not in client.get("/api/owner/station/status").json()


def test_the_feed_pages_follow_streams_and_carry_no_content(world):
    share(world, streams={"graph": False})
    world["service"].projector.tick()
    client = world["client"]
    hello = client.get("/api/station/v1/hello").json()
    assert (
        hello["contract"] == "telar/station-hello/v1"
        and hello["sharing"]["streams"]["graph"] is False
    )
    page = client.get("/api/station/v1/feed", params={"limit": 500}).json()
    assert page["events"] and "graph" not in {e["family"] for e in page["events"]}
    assert "CANARY" not in json.dumps(page)
    stale = client.get("/api/station/v1/feed", params={"epoch": "old", "after": 1})
    assert stale.status_code == 409
    snapshot = client.get("/api/station/v1/snapshot", params={"tail": 5}).json()
    assert snapshot["contract"] == "telar/station-snapshot/v1" and len(snapshot["tail"]) <= 5


def test_an_event_that_depends_on_an_undisclosed_routing_decision_is_withheld(world):
    share(world)
    world["service"].projector.tick()
    world["owners"].undisclosed.add("routing-synthetic-1")
    page = world["client"].get("/api/station/v1/feed", params={"limit": 500}).json()
    withheld = [e for e in page["events"] if e.get("status") == "withheld"]
    assert withheld and all("facts" not in e and "refs" not in e for e in withheld)
    assert {e["kind"] for e in withheld} == {
        "reasoning.decision_requested",
        "reasoning.decision_completed",
    }


def content(world, *refs):
    params = [("ref", json.dumps(r)) for r in refs]
    return world["client"].get("/api/station/v1/content", params=params).json()["items"]


def test_content_is_resolved_under_current_visibility_and_settings(world):
    share(world)
    record, source, decision, program = content(
        world,
        {"kind": "record_summary", "id": "akm_synthetic_a"},
        {"kind": "run_source", "id": "run-synthetic-a"},
        {"kind": "decision_reason", "id": "chain-synthetic-a", "decision": "decision-synthetic-1"},
        {"kind": "program_name", "id": "program-synthetic-loop"},
    )
    assert (
        record["state"] == "shared"
        and record["text"] == "CANARY record summary"
        and record["tags"] == ["CANARY-tag"]
    )
    assert source["state"] == "shared" and source["text"] == "CANARY source label"
    assert decision["state"] == "shared" and "CANARY decision summary" in decision["text"]
    assert program["state"] == "not_shared"  # program names are off by default

    world["owners"].withheld.add("akm_synthetic_a")
    world["owners"].undisclosed.add("routing-synthetic-1")
    record, decision = content(
        world,
        {"kind": "record_summary", "id": "akm_synthetic_a"},
        {"kind": "decision_reason", "id": "chain-synthetic-a", "decision": "decision-synthetic-1"},
    )
    assert record["state"] == "withheld" and "text" not in record
    assert decision["state"] == "withheld"


def test_a_persons_own_account_is_shared_by_its_own_switch(world):
    """The note of an arrival becomes a human account whose summary is the note itself. It is
    shared with record summaries, marked as a person's, until the owner turns its switch off;
    then the Station says the record exists and carries none of its text."""
    share(world)
    assert world["service"].settings.read()["content"]["persons_notes"] is True
    record = world["owners"].records["akm_synthetic_a"]
    record["auditum"] = dict(listenings=[dict(listener_type="human")])
    (item,) = content(world, {"kind": "record_summary", "id": "akm_synthetic_a"})
    assert item["state"] == "shared" and item["text"] == "CANARY record summary"
    assert item["account"] == "person"

    share(world, content={"persons_notes": False})
    (item,) = content(world, {"kind": "record_summary", "id": "akm_synthetic_a"})
    assert item["state"] == "not_shared" and "person's own account" in item["reason"]
    assert "text" not in item and "tags" not in item and "CANARY" not in json.dumps(item)
    # A machine's account of the same sound is shared as before, and is not marked.
    record["auditum"] = dict(listenings=[dict(listener_type="agent")])
    (item,) = content(world, {"kind": "record_summary", "id": "akm_synthetic_a"})
    assert item["state"] == "shared" and item["text"] == "CANARY record summary"
    assert "account" not in item

    # Record summaries off withholds a person's words too, whatever their own switch says.
    record["auditum"] = dict(listenings=[dict(listener_type="human")])
    share(world, content={"persons_notes": True, "record_summaries": False, "tags": False})
    (item,) = content(world, {"kind": "record_summary", "id": "akm_synthetic_a"})
    assert item["state"] == "not_shared" and "CANARY" not in json.dumps(item)


def test_agent_access_is_the_owners_and_off_by_default(world):
    client = world["client"]
    value = client.get("/api/owner/agents/access").json()
    assert value["persons_notes"] is False and value["revision"] == 0
    refused = client.put(
        "/api/owner/agents/access",
        json={"changes": {"persons_notes": True}, "expected_revision": 0},
        headers={"X-Khipu-Agent": "arpa"},
    )
    assert refused.status_code == 403
    assert client.get("/api/owner/agents/access").json()["persons_notes"] is False
    bad = client.put(
        "/api/owner/agents/access", json={"changes": {"anything": True}, "expected_revision": 0}
    )
    assert bad.status_code == 400
    done = client.put(
        "/api/owner/agents/access",
        json={"changes": {"persons_notes": True}, "expected_revision": 0},
    )
    assert done.status_code == 200 and done.json() == {
        "contract": "khipu/agent-access/v2",
        "revision": 1,
        "sources": {"radio": True, "pools": True, "inputs": False},
        "deciders": {"local": True, "external": False},
        "generation": False,
        "discovery": False,
        "persons_notes": True,
        "sessions": {"own_word_hours": 3},
        "reports": True,
    }
    stale = client.put(
        "/api/owner/agents/access",
        json={"changes": {"persons_notes": False}, "expected_revision": 0},
    )
    assert stale.status_code == 409
    stored = world["service"].workspace / "station" / "agents" / "access.json"
    assert stored.stat().st_mode & 0o777 == 0o600


def test_content_kinds_can_be_switched_off(world):
    share(world, content={"record_summaries": False, "tags": False, "source_labels": False})
    record, source = content(
        world,
        {"kind": "record_summary", "id": "akm_synthetic_a"},
        {"kind": "run_source", "id": "run-synthetic-a"},
    )
    assert record["state"] == "not_shared" and source["state"] == "not_shared"


def test_shared_text_is_scrubbed_of_paths_hosts_and_secrets():
    text = scrub(
        "read /Users/someone/audio/take.wav via box.tail0000.ts.net at 100.64.1.2 token=abc123"
    )
    assert "/Users/" not in text and "take.wav" in text
    assert "ts.net" not in text and "100.64" not in text and "abc123" not in text


def test_audio_follows_the_audio_settings_and_record_visibility(world):
    share(world)
    generated = sp.sound_alias(world["owners"].library[0]["sound_id"])
    excerpt = sp.sound_alias(world["owners"].library[1]["sound_id"])
    get = world["client"].get
    assert get(f"/api/station/v1/audio/{generated}").status_code == 403
    assert get("/api/station/v1/audio/not-an-alias").status_code == 400
    svc = world["service"]
    svc.settings.update({"audio": {"generated": True}}, svc.settings.read()["revision"])
    response = get(f"/api/station/v1/audio/{generated}")
    assert response.status_code == 200 and response.content[:4] == b"RIFF"
    assert get(f"/api/station/v1/audio/{excerpt}").status_code == 403
    svc.settings.update({"audio": {"input_excerpts": True}}, svc.settings.read()["revision"])
    assert get(f"/api/station/v1/audio/{excerpt}").status_code == 200
    world["owners"].withheld.add("akm_synthetic_a")
    assert get(f"/api/station/v1/audio/{excerpt}").status_code == 423
    peaks = get(f"/api/station/v1/peaks/{generated}").json()
    assert (
        peaks["state"] == "derived"
        and len(peaks["bins"]) == 160
        and peaks["basis"] == "deterministic_derived"
    )
    assert all(-1 <= low <= high <= 1 for low, high in peaks["bins"])


def test_sessions_and_timelines_are_served(world):
    share(world)
    get = world["client"].get
    index = get("/api/station/v1/sessions").json()
    assert index["counts"] == {
        "run": 3,
        "loop": 1,
        "chain": 1,
        "swarm": 1,
        "attention": 2,
        "discovery": 1,
        "session": 0,
    }
    value = get("/api/station/v1/sessions/swarm/swarm-synthetic/timeline").json()
    assert value["contract"] == "telar/station-timeline/v1" and value["events"]
    world["service"].projector.tick()
    numbered = get("/api/station/v1/sessions/swarm/swarm-synthetic/timeline").json()
    ordinals = world["service"].journal.ordinals()
    retained = [e for e in numbered["events"] if e["kind"] == "memory.record_retained"]
    assert retained and all(e["facts"]["ordinal"] == ordinals[e["subject"]["id"]] for e in retained)
    assert "CANARY" not in json.dumps(value["events"])
    assert get("/api/station/v1/sessions/swarm/nothing/timeline").status_code == 404


# ── the Station section ──────────────────────────────────────────────────────


def test_settings_are_revisioned_and_a_stored_pairing_is_dropped(world):
    client = world["client"]
    path = world["service"].root / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    # A settings file written before pairing was retired still loads; its client is ignored.
    path.write_text(
        json.dumps(
            {
                "contract": SETTINGS_CONTRACT,
                "revision": 3,
                "enabled": False,
                "clients": [{"id": "pair_000000000000", "token_sha256": "0" * 64}],
            }
        )
    )
    value = client.get("/api/owner/station/settings").json()
    assert value["enabled"] is False and value["audience"] == "local"
    assert value["revision"] == 3 and value["clients"] == []
    saved = client.put(
        "/api/owner/station/settings",
        json={"changes": {"enabled": True}, "expected_revision": value["revision"]},
    ).json()
    assert saved["enabled"] is True
    stored = json.loads(path.read_text())
    assert stored["contract"] == SETTINGS_CONTRACT and stored["clients"] == []
    assert "token_sha256" not in path.read_text()
    stale = client.put(
        "/api/owner/station/settings",
        json={"changes": {"enabled": False}, "expected_revision": value["revision"]},
    )
    assert stale.status_code == 409
    bad = client.put(
        "/api/owner/station/settings",
        json={"changes": {"audience": "public"}, "expected_revision": saved["revision"]},
    )
    assert bad.status_code == 400


def test_preview_and_reset(world):
    client = world["client"]
    share(world)
    world["service"].projector.tick()
    preview = client.get("/api/owner/station/preview").json()
    assert preview["hello"]["events"] > 0 and preview["tail"]
    epoch = preview["hello"]["epoch"]
    assert (
        client.post("/api/owner/station/journal/reset", json={"expected_epoch": "old"}).status_code
        == 409
    )
    reset = client.post("/api/owner/station/journal/reset", json={"expected_epoch": epoch}).json()
    assert reset["epoch"] != epoch and world["service"].journal.count() == 0


def test_the_station_section_offers_exactly_the_settings_khipu_accepts():
    import re

    from khipu.station_settings import AUDIO, CONTENT, STREAMS

    source = (Path(__file__).resolve().parent.parent / "web/src/stationSettings.ts").read_text()

    def names(block):
        body = source.split(f"export const {block} = [", 1)[1].split("] as const", 1)[0]
        return re.findall(r'^\s*\[?\s*"([a-z_]+)"', body, re.M)

    assert tuple(names("STREAMS")) == STREAMS
    assert tuple(names("CONTENT")) == CONTENT
    assert tuple(names("AUDIO")) == AUDIO


def test_sound_roles_follow_germs_own_kinds(world):
    assert [
        sp.sound_role(k)
        for k in ("generated", "output", "recording", "discovery", "wavetable", None)
    ] == ["output", "output", "input", "input", "other", "other"]
    share(world, audio={"generated": True, "input_excerpts": True})
    world["owners"].library.append(
        {
            "sound_id": "sound_wavetable_x",
            "key": "3" * 64,
            "kind": "wavetable",
            "memory_ids": ["akm_synthetic_a"],
        }
    )
    world["service"].reads.cache.clear()
    alias = sp.sound_alias("sound_wavetable_x")
    response = world["client"].get(f"/api/station/v1/audio/{alias}")
    assert response.status_code == 403 and "not shared" in response.json()["detail"]


def test_khipu_events_are_journaled_before_slow_owner_reads(world):
    svc = world["service"]
    seen_before_owner_reads = []

    def slow_cards(*_args, **_kwargs):
        seen_before_owner_reads.append(svc.journal.count())
        return []

    svc.reads.cards = slow_cards
    svc.projector.tick()
    assert seen_before_owner_reads and seen_before_owner_reads[0] > 20


def test_germ_reads_get_a_longer_timeout_and_authorization_is_never_reused(world):
    from khipu import station_feed

    timeouts = []
    owners = world["owners"]

    def recording(origin, path, **kwargs):
        timeouts.append((path.split("?")[0], kwargs.get("timeout")))
        return owners(origin, path, **kwargs)

    world["service"].reads.request = recording
    share(world, audio={"generated": True})
    alias = sp.sound_alias(owners.library[0]["sound_id"])
    for _ in range(3):
        assert world["client"].get(f"/api/station/v1/audio/{alias}").status_code == 200
    resolves = [t for p, t in timeouts if p.endswith("/authorization")]
    # One fresh owner answer per request (Phase 3): never reused across requests, and
    # admission and resolution read the same answer instead of asking twice.
    assert resolves == [station_feed.GERM_TIMEOUT] * 3
    assert all(t == 6 for p, t in timeouts if p.startswith("/reasoning"))


def test_peaks_read_float_and_integer_wav(tmp_path):
    import numpy as np

    from khipu.station_api import read_wav

    def write(path, code, bits, samples, channels=1):
        data = (samples.astype("<f4") if code == 3 else (samples * 32767).astype("<i2")).tobytes()
        fmt = struct.pack(
            "<HHIIHH",
            code,
            channels,
            16000,
            16000 * channels * bits // 8,
            channels * bits // 8,
            bits,
        )
        path.write_bytes(
            b"RIFF"
            + struct.pack("<I", 36 + len(data))
            + b"WAVE"
            + b"fmt "
            + struct.pack("<I", 16)
            + fmt
            + b"LIST"
            + struct.pack("<I", 4)
            + b"INFO"
            + b"data"
            + struct.pack("<I", len(data))
            + data
        )

    wave_form = np.sin(np.linspace(0, 40, 16000)) * 0.5
    write(tmp_path / "float.wav", 3, 32, wave_form)
    write(tmp_path / "pcm.wav", 1, 16, wave_form)
    for name in ("float.wav", "pcm.wav"):
        channels, rate, data, frames = read_wav(tmp_path / name)
        assert (channels, rate, frames) == (1, 16000, 16000)
        assert abs(float(data.max()) - 0.5) < 0.01 and abs(float(data.min()) + 0.5) < 0.01
    (tmp_path / "bad.wav").write_bytes(b"not a wave file at all")
    with pytest.raises(ValueError):
        read_wav(tmp_path / "bad.wav")


# ── packages ─────────────────────────────────────────────────────────────────


def test_a_package_freezes_timeline_content_and_permitted_audio(world, tmp_path):
    from khipu.station_package import build, verify

    share(world, audio={"generated": True, "input_excerpts": True})
    svc = world["service"]
    svc.projector.tick()
    manifest = build(svc, "swarm:swarm-synthetic", tmp_path / "pkg", include_audio=True)
    assert manifest["contract"] == "telar/station-package/v1" and manifest["audience"] == "local"
    assert verify(tmp_path / "pkg") == manifest
    timeline = json.loads((tmp_path / "pkg" / "timeline.json").read_text())
    content = json.loads((tmp_path / "pkg" / "content.json").read_text())
    audio = json.loads((tmp_path / "pkg" / "audio.json").read_text())
    assert timeline["contract"] == "telar/station-timeline/v1" and "CANARY" not in json.dumps(
        timeline
    )
    shared = [c for c in content["items"] if c["state"] == "shared"]
    assert any(
        c["ref"]["kind"] == "record_summary" and c["text"] == "CANARY record summary"
        for c in shared
    )
    included = [a for a in audio["items"] if a.get("state") == "included"]
    assert {a["role"] for a in included} == {"output", "input"}
    for row in included:
        assert (tmp_path / "pkg" / row["file"]).read_bytes()[:4] == b"RIFF"
        assert row["file"] == f"audio/{row['sha256']}.wav" and row["peaks"]["state"] == "derived"
    assert "/Users/" not in (tmp_path / "pkg" / "manifest.json").read_text()


def test_a_package_follows_the_sharing_settings_and_refuses_what_it_should(world, tmp_path):
    from khipu.station_package import PackageError, build, verify

    share(world, content={"record_summaries": False, "tags": False})
    svc = world["service"]
    world["owners"].withheld.add("akm_synthetic_a")
    build(svc, "swarm:swarm-synthetic", tmp_path / "p1", include_audio=True)
    content = json.loads((tmp_path / "p1" / "content.json").read_text())["items"]
    assert not any(c.get("text") for c in content if c["ref"]["kind"] == "record_summary")
    audio = json.loads((tmp_path / "p1" / "audio.json").read_text())["items"]
    assert not [a for a in audio if a.get("state") == "included"]  # audio switches off by default
    with pytest.raises(PackageError):
        build(svc, "swarm:swarm-synthetic", tmp_path / "p1", include_audio=False)
    with pytest.raises(PackageError):
        build(svc, "loop:nothing", tmp_path / "p2", include_audio=False)
    (tmp_path / "p1" / "timeline.json").write_text("{}")
    with pytest.raises(PackageError):
        verify(tmp_path / "p1")


def test_the_scan_refuses_private_locations():
    from khipu.station_package import scan

    assert scan("read /Users/someone/x.wav on box.tail0000.ts.net") == [
        "a Tailnet hostname",
        "an absolute home path",
    ]
    assert scan("an ordinary summary of rain") == []


def test_packages_are_made_and_listed_through_the_station_section(world):
    client = world["client"]
    share(world)
    made = client.post("/api/owner/station/packages", json={"session": "run:run-synthetic-a"})
    assert made.status_code == 200 and made.json()["name"].startswith("run-run-synthetic-a-")
    listed = client.get("/api/owner/station/packages").json()["packages"]
    assert (
        listed[0]["state"] == "awaiting_verification"
        and listed[0]["session"]["key"] == "run:run-synthetic-a"
    )
    assert (
        client.get("/api/owner/station/packages?verify_files=true").json()["packages"][0]["state"]
        == "verified"
    )
    assert "/Users/" not in json.dumps(listed) and "/private/" not in json.dumps(made.json())
    assert (
        client.post("/api/owner/station/packages", json={"session": "nothing"}).status_code == 400
    )
    assert client.get("/api/owner/station/sessions").json()["counts"]["swarm"] == 1


# ── research samples (Phase R) ───────────────────────────────────────────────


def research_world(world):
    """Oída lists one research sample for akm_synthetic_a, its file in Oída's own folder."""
    import hashlib
    from datetime import UTC, datetime, timedelta

    # A sample lives at most 30 days; date it from now so the fixture never expires on its own.
    retained = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    folder = world["workspace"] / "oida" / "research-samples"
    folder.mkdir(parents=True)
    data = world["owners"].audio[EXCERPT_KEY].read_bytes()
    (folder / "rs_0123456789abcdef01234567.wav").write_bytes(data)
    sample = {
        "contract": "oida/research-sample/v1",
        "id": "rs_0123456789abcdef01234567",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "sample_rate": 8000,
        "channels": 1,
        "source_id": "somafm",
        "station": "CANARY station name",
        "attestation": "CANARY attestation",
        "record_id": "akm_synthetic_a",
        "retained_at": retained.isoformat(),
        "expires_at": (retained + timedelta(days=30)).isoformat(),
        "audience": "local",
        "exportable": False,
    }
    world["owners"].sample_root = folder
    world["owners"].samples.append(sample)
    world["service"].reads.cache.clear()
    return sample, sp.research_alias(sample["id"]), folder / f"{sample['id']}.wav"


def test_a_session_timeline_carries_its_records_inputs_and_research_samples(world):
    share(world, audio={"generated": True, "input_excerpts": True, "research_samples": True})
    sample, alias, _ = research_world(world)
    events = world["service"].session_timeline(
        "swarm:swarm-synthetic", world["service"].settings.read()
    )["events"]
    sounds = [e for e in events if e["kind"] == "sounding.available"]
    research = [e for e in sounds if e["facts"]["sound_kind"] == "research_sample"]
    assert [e["refs"] for e in research] == [{"sound": alias, "records": ["akm_synthetic_a"]}]
    assert research[0]["facts"]["audience"] == "local"
    assert research[0]["order_basis"] == "derived_from_related_receipt"
    library = [e for e in sounds if e["facts"]["sound_kind"] == "recording"]
    assert library and library[0]["refs"]["records"] == ["akm_synthetic_a"]
    text = json.dumps(events)
    assert "CANARY" not in text and sample["id"] not in text


def test_research_audio_is_served_only_when_shared_readable_and_intact(world):
    share(world, audio={"generated": True, "input_excerpts": True})
    sample, alias, path = research_world(world)
    client = world["client"]
    refused = client.get(f"/api/station/v1/audio/{alias}")
    assert refused.status_code == 403 and "Research samples" in refused.json()["detail"]
    svc = world["service"]
    svc.settings.update({"audio": {"research_samples": True}}, svc.settings.read()["revision"])
    served = client.get(f"/api/station/v1/audio/{alias}")
    assert served.status_code == 200 and served.content == path.read_bytes()
    peaks = client.get(f"/api/station/v1/peaks/{alias}").json()
    assert peaks["state"] == "derived"
    world["owners"].withheld.add("akm_synthetic_a")
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 423
    world["owners"].withheld.clear()
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    changed = client.get(f"/api/station/v1/audio/{alias}")
    assert changed.status_code == 409
    path.unlink()
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 404
    world["owners"].samples.clear()
    svc.reads.cache.clear()
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 404


def test_a_package_never_holds_a_research_sample(world, tmp_path):
    from khipu.station_package import build

    share(world, audio={"generated": True, "input_excerpts": True, "research_samples": True})
    _, alias, _ = research_world(world)
    manifest = build(
        world["service"], "swarm:swarm-synthetic", tmp_path / "pkg", include_audio=True
    )
    audio = json.loads((tmp_path / "pkg" / "audio.json").read_text())["items"]
    (row,) = [a for a in audio if a.get("alias") == alias]
    assert row["state"] == "not_included" and "never exported" in row["reason"]
    included = [a for a in audio if a.get("state") == "included"]
    assert {a["role"] for a in included} == {"output", "input"}  # the library excerpt still goes in
    assert not any("rs_" in f["path"] for f in manifest["files"])
    assert any("Research samples" in line for line in manifest["cannot_establish"])


def test_the_live_feed_journals_research_samples(world):
    share(world, audio={"research_samples": True})
    _, alias, _ = research_world(world)
    svc = world["service"]
    svc.projector.tick()
    events = [
        e for page in [svc.journal.read(epoch=None, after=0, limit=500)] for e in page["events"]
    ]
    assert any(e["subject"]["id"] == alias and e["kind"] == "sounding.available" for e in events)


def test_a_research_station_keeps_its_input_only_when_preserving():
    from types import SimpleNamespace

    from khipu.retention import resolve_effective_retention

    radio = SimpleNamespace(kind="radio", ref="somafm", label="SomaFM", seconds=10.0)
    kept = resolve_effective_retention("preserve", radio, source_constraint="research_sample")
    assert kept["status"] == "admitted" and kept["location_class"] == "research_sample"
    assert "local only" in kept["enforcement"]
    temp = resolve_effective_retention("preserve", radio, source_constraint="temp_only")
    assert temp["status"] == "constrained" and temp["effective_mode"] == "temp_buffer"


def test_the_capture_manifest_opts_in_only_named_stations_with_an_attestation():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "generate_capture_manifest",
        Path(__file__).resolve().parent.parent / "scripts" / "generate_capture_manifest.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stations = module.catalogue()[:3]
    research = {"attestation": "operator words", "ttl_seconds": 3600}
    manifest = module.build(
        stations, [], research=research, research_ids=frozenset({stations[1]["id"]})
    )
    retention = [s["retention"] for s in manifest["sources"]]
    assert retention == ["temp_only", "research_sample", "temp_only"]
    assert manifest["sources"][1]["research"] == research
    assert "research" not in manifest["sources"][0]
    with pytest.raises(SystemExit):
        module.build(stations, [], research=research, research_ids=frozenset({"not-a-station"}))


def test_the_capture_manifest_admits_48_khz_broadcasts_and_keeps_an_operators_bound():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "generate_capture_manifest",
        Path(__file__).resolve().parent.parent / "scripts" / "generate_capture_manifest.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stations = module.catalogue()[:3]
    fresh = module.build(stations, [])["sources"]
    assert {(s["sample_rate"], s["channels"]) for s in fresh} == {(48000, 2)}
    # An entry written under the old declared bound is revised; an operator's own bound is kept,
    # and nothing else about either entry changes.
    old, own = (dict(entry) for entry in fresh[:2])
    old.update(sample_rate=44100, consent="granted", consent_ref="kept")
    own.update(sample_rate=22050, channels=1)
    revised = {s["id"]: s for s in module.build(stations, [old, own])["sources"]}
    assert (revised[old["id"]]["sample_rate"], revised[old["id"]]["consent_ref"]) == (48000, "kept")
    assert (revised[own["id"]]["sample_rate"], revised[own["id"]]["channels"]) == (22050, 1)


# Phase A: disclosure must survive neither a warm cache nor a previous successful request.
@pytest.mark.parametrize("warm", [False, True])
def test_station_revokes_audio_peaks_and_titles_without_expiring_index(world, warm):
    share(world, audio={"generated": True}, content={"sound_titles": True})
    owners, svc, client = world["owners"], world["service"], world["client"]
    alias = sp.sound_alias(owners.library[0]["sound_id"])
    svc.reads.library()  # Cache is a locator, never authority.
    if warm:
        assert client.get(f"/api/station/v1/audio/{alias}").status_code == 200
        assert client.get(f"/api/station/v1/peaks/{alias}").status_code == 200
    owners.library = []
    for suffix in (f"audio/{alias}", f"peaks/{alias}", f"audio/{alias}/authorization"):
        assert client.get(f"/api/station/v1/{suffix}").status_code == 404
    item = svc.content({"kind": "sound_title", "id": alias}, svc.settings.read())
    assert item["state"] != "shared" and "text" not in item


def test_station_research_expiry_is_checked_even_before_owner_sweep(world):
    share(world, audio={"research_samples": True})
    sample, alias, path = research_world(world)
    client = world["client"]
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 200
    sample["expires_at"] = "2000-01-01T00:00:00+00:00"
    assert path.is_file()
    for suffix in (f"audio/{alias}", f"peaks/{alias}", f"audio/{alias}/authorization"):
        assert client.get(f"/api/station/v1/{suffix}").status_code == 410
    assert path.is_file()


def test_station_rechecks_byte_limit_on_repeated_requests(world):
    from khipu.station_api import AUDIO_BYTES

    share(world, audio={"generated": True})
    owners, client = world["owners"], world["client"]
    alias = sp.sound_alias(owners.library[0]["sound_id"])
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 200
    with owners.audio[GENERATED_KEY].open("r+b") as stream:
        stream.truncate(AUDIO_BYTES + 1)
    for _ in range(2):
        for suffix in (f"audio/{alias}", f"peaks/{alias}", f"audio/{alias}/authorization"):
            assert client.get(f"/api/station/v1/{suffix}").status_code == 413


def test_station_owner_failure_does_not_authorize_cached_output(world):
    share(world, audio={"generated": True})
    svc, client = world["service"], world["client"]
    alias = sp.sound_alias(world["owners"].library[0]["sound_id"])
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 200

    def unavailable(*args, **kwargs):
        raise HTTPException(503, "Owner unavailable")

    svc.reads.request = unavailable
    assert client.get(f"/api/station/v1/audio/{alias}").status_code == 503


def test_package_verifier_refuses_listed_symlinks(tmp_path):
    from khipu.station_package import PackageError, verify

    destination = tmp_path / "package-no-links"
    import hashlib

    outside = tmp_path / "outside.json"
    outside.write_text("private")
    destination.mkdir()
    (destination / "content.json").symlink_to(outside)
    (destination / "manifest.json").write_text(
        json.dumps(
            {
                "contract": "telar/station-package/v1",
                "files": [
                    {
                        "path": "content.json",
                        "bytes": 7,
                        "sha256": hashlib.sha256(b"private").hexdigest(),
                    }
                ],
            }
        )
    )
    with pytest.raises(PackageError, match="symlink"):
        verify(destination)


def test_audio_role_is_read_from_one_owner_answer_and_a_change_refuses_the_next_request(world):
    """Admission and resolution come from one GERM answer, so they cannot disagree.

    Until Phase 3 each request asked GERM twice and refused when the answers differed;
    a render conditioned on 67 memories then took 4.8-6.0 s per request, past the
    Station's 5 s fetch deadline. A role that changes still refuses the next request.
    """
    share(world, audio={"generated": True, "input_excerpts": False})
    owners = world["owners"]
    alias = sp.sound_alias(owners.library[0]["sound_id"])
    first = world["client"].get(f"/api/station/v1/audio/{alias}")
    assert first.status_code == 200
    owners.library[0]["kind"] = "recording"
    response = world["client"].get(f"/api/station/v1/audio/{alias}")
    assert response.status_code in {403, 409}


def test_history_finalizes_filtered_enriched_view_and_uses_exact_records(world, monkeypatch):
    svc = world["service"]
    share(world)
    svc.projector.tick()
    monkeypatch.setattr(
        svc.reads, "cards", lambda: pytest.fail("history must not use global cards")
    )
    value = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    events = value["events"]
    assert events == sp.ordered(events)
    assert [e["position"] for e in events] == list(range(len(events)))
    assert value["counts"]["events"] == len(events)
    assert any(e["kind"] == "memory.record_retained" for e in events)
    settings = svc.settings.read()
    settings["streams"] = {name: name == "memory" for name in settings["streams"]}
    filtered = svc.session_timeline("swarm:swarm-synthetic", settings)
    assert filtered["counts"]["events"] == len(filtered["events"])
    assert [e["position"] for e in filtered["events"]] == list(range(len(filtered["events"])))
    assert filtered["session_totals"]["events"] > filtered["counts"]["events"]


def test_receipt_paging_advances_through_tied_timestamps(world):
    from khipu.station_feed import read_stores

    path = world["workspace"] / "station/control/control.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE runs SET updated='2026-01-01'")
    first = read_stores(world["workspace"], {}, limit=1)
    second = read_stores(world["workspace"], first["watermarks"], limit=1)
    third = read_stores(world["workspace"], second["watermarks"], limit=1)
    assert first["has_more"]["runs"]
    assert len({p["runs"][0]["id"] for p in (first, second, third)}) == 3
    assert not third["has_more"]["runs"]
    assert not read_stores(world["workspace"], third["watermarks"], limit=1)["runs"]


def test_session_index_has_stable_pages(world):
    share(world)
    client = world["client"]
    rows, cursor = [], None
    while True:
        page = client.get(
            "/api/station/v1/sessions",
            params={"limit": 1, **({"cursor": cursor} if cursor else {})},
        ).json()
        rows.extend(page["sessions"])
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    full = client.get("/api/station/v1/sessions").json()
    assert rows == full["sessions"]
    assert len({r["key"] for r in rows}) == len(rows)
    assert client.get("/api/station/v1/sessions?cursor=bad").status_code == 400


def test_export_uses_the_finalized_history_projection(world, tmp_path):
    from khipu.station_package import build

    share(world)
    svc = world["service"]
    svc.projector.tick()
    expected = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    build(svc, "swarm:swarm-synthetic", tmp_path / "parity", include_audio=False)
    frozen = json.loads((tmp_path / "parity" / "timeline.json").read_text())
    assert frozen == expected
    journal_ids = {e["id"] for e in svc.journal.tail(1000)}
    # Session-native receipts have the same identities in Live and History.
    native = [e for e in expected["events"] if e["family"] not in {"graph", "sounding"}]
    assert {e["id"] for e in native} <= journal_ids


def test_history_distinguishes_owner_denial_from_lookup_failure(world, monkeypatch):
    svc = world["service"]
    share(world)
    monkeypatch.setattr(svc.reads, "read_record", lambda identifier: None)
    denied = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    assert any(b["reason"] == "owner did not disclose this record" for b in denied["boundaries"])

    def unavailable(identifier):
        raise ConnectionError("owner unavailable")

    monkeypatch.setattr(svc.reads, "read_record", unavailable)
    svc.reads.views.clear()
    failed = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    assert any("lookup failed" in b["reason"] for b in failed["boundaries"])


@pytest.mark.parametrize("stage", ["content", "copy", "staged", "settings", "owner_outage"])
def test_package_rechecks_dependencies_before_promotion(world, tmp_path, monkeypatch, stage):
    from khipu import station_package as package

    share(world, audio={"generated": True, "input_excerpts": True})
    svc = world["service"]
    destination = tmp_path / "transaction"
    if stage == "content":
        original = svc.content

        def content(ref, settings):
            result = original(ref, settings)
            if result.get("state") == "shared" and ref.get("kind") == "record_summary":
                world["owners"].withheld.add(ref["id"])
            return result

        monkeypatch.setattr(svc, "content", content)
    elif stage == "copy":
        original = svc.peaks

        def peaks(alias, location):
            result = original(alias, location)
            world["owners"].withheld.add("akm_synthetic_a")
            return result

        monkeypatch.setattr(svc, "peaks", peaks)
    else:
        original = package.verify

        def verify(directory):
            result = original(directory)
            if stage == "settings":
                svc.settings.update(
                    {"content": {"record_summaries": False}}, svc.settings.read()["revision"]
                )
            elif stage == "owner_outage":

                def down(*args, **kwargs):
                    raise ConnectionError("owner unavailable")

                monkeypatch.setattr(svc.reads, "request", down)
            else:
                world["owners"].withheld.add("akm_synthetic_a")
            return result

        monkeypatch.setattr(package, "verify", verify)
    with pytest.raises(package.PackageError):
        package.build(svc, "swarm:swarm-synthetic", destination, include_audio=True)
    assert not destination.exists()
    assert not list(tmp_path.glob(".station-package-*"))


def test_completed_package_remains_a_frozen_copy(world, tmp_path):
    from khipu.station_package import build, verify

    share(world)
    destination = tmp_path / "frozen"
    build(world["service"], "swarm:swarm-synthetic", destination, include_audio=False)
    world["owners"].withheld.add("akm_synthetic_a")
    assert verify(destination)["contract"] == "telar/station-package/v1"


@pytest.mark.parametrize("mutation", ["producer", "duplicate", "missing", "bool_size", "audience"])
def test_package_verifier_rejects_malformed_envelopes(world, tmp_path, mutation):
    from khipu.station_package import PackageError, build, verify

    share(world)
    destination = tmp_path / "malformed"
    build(world["service"], "swarm:swarm-synthetic", destination, include_audio=False)
    path = destination / "manifest.json"
    value = json.loads(path.read_text())
    if mutation == "producer":
        value["producer"] = None
    elif mutation == "duplicate":
        value["files"].append(value["files"][0])
    elif mutation == "missing":
        value["files"] = value["files"][:1]
    elif mutation == "bool_size":
        value["files"][0]["bytes"] = True
    else:
        value["audience"] = "public"
    path.write_text(json.dumps(value))
    with pytest.raises(PackageError):
        verify(destination)


@pytest.mark.parametrize("change", ["audio_permission", "audio_bytes", "routing", "final_settings"])
def test_package_final_validation_covers_audio_routing_and_settings(
    world, tmp_path, monkeypatch, change
):
    from khipu import station_package as package

    share(world, audio={"generated": True, "input_excerpts": True})
    svc = world["service"]
    original = package.verify

    def verify(directory):
        result = original(directory)
        if change == "audio_permission":
            world["owners"].library.clear()
        elif change == "audio_bytes":
            path = world["owners"].audio[GENERATED_KEY]
            data = bytearray(path.read_bytes())
            data[-1] ^= 1
            path.write_bytes(data)
        elif change == "routing":
            timeline = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
            ids = {
                rid
                for event in timeline["events"]
                for rid in (event.get("refs") or {}).get("routing_decisions", [])
            }
            assert ids
            world["owners"].undisclosed.update(ids)
        else:
            content = svc.content

            def late(ref, settings):
                result = content(ref, settings)
                svc.settings.update(
                    {"content": {"record_summaries": False}}, svc.settings.read()["revision"]
                )
                return result

            monkeypatch.setattr(svc, "content", late)
        return result

    monkeypatch.setattr(package, "verify", verify)
    with pytest.raises(package.PackageError):
        package.build(svc, "swarm:swarm-synthetic", tmp_path / "no-export", include_audio=True)
    assert not (tmp_path / "no-export").exists()


@pytest.mark.parametrize(
    "mutation", ["duplicate_content", "withheld_text", "timeline_event", "count"]
)
def test_package_verifier_checks_index_semantics_even_with_matching_digests(
    world, tmp_path, mutation
):
    import hashlib

    from khipu.station_package import PackageError, build, verify

    share(world)
    destination = tmp_path / "bad-index"
    build(world["service"], "swarm:swarm-synthetic", destination, include_audio=False)
    manifest_path = destination / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if mutation == "count":
        manifest["counts"]["events"] += 1
    else:
        name = "timeline.json" if mutation == "timeline_event" else "content.json"
        path = destination / name
        value = json.loads(path.read_text())
        if mutation == "duplicate_content":
            value["items"].append(value["items"][0])
        elif mutation == "withheld_text":
            item = next(item for item in value["items"] if "text" in item)
            item["state"] = "withheld"
        else:
            value["events"][0]["family"] = "invented"
        payload = json.dumps(value).encode()
        path.write_bytes(payload)
        row = next(row for row in manifest["files"] if row["path"] == name)
        row.update(bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest())
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(PackageError):
        verify(destination)


def test_metadata_singleflight_does_not_cache_visibility(world):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    reads = world["service"].reads
    started, release = threading.Event(), threading.Event()
    calls = []

    def load():
        calls.append(1)
        started.set()
        assert release.wait(1)
        return ["metadata"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(reads._cached, "test", 10, load) for _ in range(6)]
        assert started.wait(1)
        time.sleep(0.03)
        release.set()
        assert [job.result() for job in jobs] == [["metadata"]] * 6
    assert len(calls) == 1
    assert any(r["akousma_id"] == "akm_synthetic_a" for r in reads.cards())
    world["owners"].withheld.add("akm_synthetic_a")
    assert not any(r["akousma_id"] == "akm_synthetic_a" for r in reads.cards())


def test_slow_owner_does_not_hold_khipu_projection(world, monkeypatch):
    import threading
    import time

    svc = world["service"]
    share(world)
    entered, release = threading.Event(), threading.Event()
    original = svc.reads.cards

    def slow():
        entered.set()
        assert release.wait(3)
        return original()

    monkeypatch.setattr(svc.reads, "cards", slow)
    svc.projector.start()
    try:
        assert entered.wait(1)
        data = receipts()
        run = data["runs"][2]
        run["steps"].append(
            {"stage": "reasoning", "at": "2026-09-23T10:03:05+00:00", "latency_ms": 42}
        )
        with sqlite3.connect(world["workspace"] / "station/control/control.sqlite3") as db:
            db.execute(
                "UPDATE runs SET updated=?, payload=? WHERE id=?",
                ("2026-09-24", json.dumps(run), run["id"]),
            )
        start = time.monotonic()
        svc.projector.tick(include_owners=False)
        assert time.monotonic() - start < 0.5
        assert any(e.get("facts", {}).get("latency_ms") == 42 for e in svc.journal.tail(1000))
    finally:
        svc.projector.stop()
        release.set()
        svc.projector.thread.join(3)
        svc.projector.owner_thread.join(3)


def test_content_budget_limits_outstanding_work_and_returns_partial(world, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor, wait
    from types import SimpleNamespace

    from khipu import station_content

    svc = world["service"]
    calls, submitted = [], []
    lock = threading.Lock()
    release = threading.Event()
    budget = 0.02
    pool = ThreadPoolExecutor(max_workers=station_content.WORKERS)
    original_submit = pool.submit

    def submit(*args, **kwargs):
        future = original_submit(*args, **kwargs)
        submitted.append(future)
        return future

    # Isolate the worker/slot cohort from other tests and wait for actual
    # completion before exercising the next request. Sleeping for a presumed
    # scheduling interval can leave the first request's slots occupied on CI.
    monkeypatch.setattr(pool, "submit", submit)
    monkeypatch.setattr(station_content, "_pool", pool)
    monkeypatch.setattr(
        station_content, "_slots", threading.BoundedSemaphore(station_content.WORKERS)
    )
    monkeypatch.setattr(station_content, "time", SimpleNamespace(monotonic=lambda: 100.0))

    def slow(ref, settings):
        with lock:
            calls.append(ref)
        assert release.wait(5), "The test did not release its blocked content owner"
        return {"ref": ref, "state": "shared", "text": "test"}

    monkeypatch.setattr(svc, "content", slow)
    refs = [{"kind": "record_summary", "id": str(i)} for i in range(50)]
    try:
        with ThreadPoolExecutor(max_workers=1) as caller:
            response = caller.submit(
                asyncio.run, station_content.resolve(svc, refs, {}, budget=budget)
            )
            try:
                value = response.result(timeout=3)
                assert not release.is_set(), (
                    "The response must return while owners are still blocked"
                )
                assert value["budget_ms"] == budget * 1000
                assert value["partial"] and len(value["items"]) == 50
                assert all(r["state"] == "unavailable" for r in value["items"])
                assert len(calls) <= 8
            finally:
                release.set()
            _, pending = wait(tuple(submitted), timeout=3)
            assert not pending, "The first request must release its real worker slots"
            monkeypatch.setattr(
                svc, "content", lambda ref, settings: {"ref": ref, "state": "shared"}
            )
            assert not asyncio.run(station_content.resolve(svc, refs, {}))["partial"]
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_idle_package_listing_never_hashes_audio(world, monkeypatch):
    from khipu import station_package as package

    share(world)
    svc = world["service"]
    root = svc.root / "packages"
    root.mkdir()
    package.build(svc, "swarm:swarm-synthetic", root / "one", include_audio=False)
    monkeypatch.setattr(
        package, "verify", lambda *_: pytest.fail("idle listing must not verify bytes")
    )
    assert (
        world["client"].get("/api/owner/station/packages").json()["packages"][0]["state"]
        == "awaiting_verification"
    )


def test_journal_snapshot_reset_concurrency_and_redacted_diagnostics(world):
    from concurrent.futures import ThreadPoolExecutor

    journal = world["service"].journal
    events = sp.timeline(
        sp.Receipts(
            **{k: v for k, v in receipts().items() if k in sp.Receipts.__dataclass_fields__}
        ),
        "swarm:swarm-synthetic",
    )["events"]

    def writer():
        for _ in range(15):
            epoch = journal.reset()
            journal.insert(events, expected_epoch=epoch)

    def reader():
        for _ in range(30):
            value = journal.status()
            assert value["events"] in (0, len(events))
            try:
                page = journal.read(epoch=value["epoch"], after=0)
                assert page["epoch"] == value["epoch"]
            except ResetRequired:
                pass

    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(writer), pool.submit(reader), pool.submit(reader)]
        for job in jobs:
            job.result()
    with pytest.raises(sqlite3.Error):
        with journal.db("injected-query-failure") as db:
            db.execute("SELECT CANARY_PRIVATE from nonexistent")
    error = journal.diagnostics[-1]
    assert error["operation"] == "injected-query-failure"
    assert error["sqlite_name"] == "SQLITE_ERROR"
    assert "CANARY" not in json.dumps(error) and "/Users/" not in json.dumps(error)


def test_failed_insert_never_advances_projection_or_visibility_marks(world):
    svc = world["service"]
    journal = svc.journal
    with journal.db("injected-write-failure") as db:
        db.execute(
            "CREATE TRIGGER refuse_events BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'injected'); END"
        )
    with pytest.raises(sqlite3.Error):
        svc.projector.tick()
    assert journal.count() == 0
    assert journal.mark("transport_mode") is None
    assert journal.mark("watermarks") is None
    with journal.db() as db:
        db.execute("DROP TRIGGER refuse_events")
    svc.projector.tick()
    assert journal.mark("transport_mode") == "running"
    world["owners"].withheld.add("akm_synthetic_a")
    events = svc.projector._visibility("observed_live", "2026-09-24T00:00:00Z")
    assert events and journal.mark("visibility", {}).get("akm_synthetic_a") is None
    journal.insert(events)
    assert journal.mark("visibility")["akm_synthetic_a"] == "withheld"


def test_short_content_wait_does_not_cancel_shared_metadata_load(world):
    import time

    reads = world["service"].reads
    calls = []

    def load():
        calls.append(1)
        time.sleep(0.06)
        return ["metadata"]

    reads.deadline.at = time.monotonic() + 0.01
    try:
        with pytest.raises(TimeoutError):
            reads._cached("slow-shared", 10, load)
    finally:
        reads.deadline.at = None
    assert reads._cached("slow-shared", 10, load) == ["metadata"]
    assert len(calls) == 1


def test_owner_budget_caps_timeouts_and_restores_thread_context(world):
    reads = world["service"].reads
    original = reads.request
    timeouts = []

    def request(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        return original(*args, **kwargs)

    reads.request = request
    with reads.budget(0.5):
        assert reads.visibility(["akm_synthetic_a"])["akm_synthetic_a"] == "available"
    assert 0 < timeouts[0] <= 0.5
    assert reads.deadline.at is None


def test_a_fresh_sound_lookup_reuses_the_last_listing_and_authorizes_afresh(monkeypatch):
    """25 September: every expired-cache audio or peaks request re-listed GERM's whole library
    (a permission check of every item) before authorizing the one sound it wanted."""
    from khipu import station_projection as sp
    from khipu.station_feed import OwnerReads

    item = {"sound_id": "snd_1", "key": "k" * 64, "kind": "generated"}
    calls = []

    def call(owner, path, *, data=None, limit=0):
        calls.append(path)
        if path == "/workspace/library":
            return {"items": [item]}
        return {"contract": "germ/audio-authorization/v1", "key": item["key"], "sound_id": "snd_1"}

    reads = OwnerReads({"germ": "http://127.0.0.1:1"})
    monkeypatch.setattr(reads, "call", call)
    alias = sp.sound_alias("snd_1")
    assert reads.sound(alias, fresh=True)["key"] == item["key"]
    assert calls == ["/workspace/library", f"/library/audio/{item['key']}/authorization"]
    reads.cache["library"] = (0.0, [item])  # expired long ago
    calls.clear()
    assert reads.sound(alias, fresh=True)["key"] == item["key"]
    assert calls == [f"/library/audio/{item['key']}/authorization"], "only the one sound is checked"
    calls.clear()
    assert reads.sound(sp.sound_alias("snd_unknown"), fresh=True) is None
    assert calls == ["/workspace/library"], "an alias the last listing lacks reloads it"


def test_between_full_listings_a_tick_reads_only_the_newest_page(world):
    from khipu import station_feed

    svc = world["service"]
    pages = []
    original = svc.reads.cards

    def counted(pages_=20, **kwargs):
        pages.append(kwargs.get("pages", pages_))
        return original(pages=kwargs.get("pages", pages_))

    svc.reads.cards = lambda *a, **k: counted(*a, **k)
    svc.projector.tick()
    assert pages == [20], "the first tick lists every record"
    svc.projector.owner_at = 0
    svc.projector.tick()
    assert pages == [20, station_feed.NEWEST_PAGES], "then only the newest page"
    assert any(e["kind"].startswith("memory.") for e in svc.journal.tail(200))
    svc.projector.owner_at = 0
    svc.projector.listing_at -= station_feed.FULL_LISTING_INTERVAL
    svc.projector.tick()
    assert pages[-1] == 20, "and every record again once the full interval has passed"


def test_a_sessions_records_are_read_whole_once_and_checked_every_time(world):
    """13 November 2026: every reading of a session's timeline read each of its records whole
    from Oída. Oída is still asked for every record's state and digest each time; only a record
    whose digest changed is read again, and one withheld since is not shown."""
    svc, owners = world["service"], world["owners"]
    share(world)
    first = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    read = {b["id"] for b in first["boundaries"] if b["kind"] == "record"}
    kept = [e["subject"]["id"] for e in first["events"] if e["kind"] == "memory.record_retained"]
    assert kept and not set(kept) & read
    whole, asked = owners.whole_reads, owners.digest_requests
    assert svc.session_timeline("swarm:swarm-synthetic", svc.settings.read()) == first
    assert owners.whole_reads == whole and owners.digest_requests > asked

    owners.records[kept[0]]["summary"] = "A different account"
    svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    assert owners.whole_reads == whole + 1, "only the changed record is read again"

    owners.withheld.add(kept[0])
    after = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    assert kept[0] not in [
        e["subject"]["id"] for e in after["events"] if e["kind"] == "memory.record_retained"
    ]
    assert any(
        b["id"] == kept[0] and b["reason"] == "owner did not disclose this record"
        for b in after["boundaries"]
    )

    # An Oída without the route: each record is read whole, as before.
    owners.digests, svc.reads.batch_states = False, None
    svc.reads.views.clear()
    owners.withheld.clear()
    whole = owners.whole_reads
    again = svc.session_timeline("swarm:swarm-synthetic", svc.settings.read())
    assert owners.whole_reads >= whole + len(kept)
    assert {b["id"] for b in again["boundaries"] if b["kind"] == "record"} == read


def test_decisions_are_asked_about_in_batches_oida_answers_in_time():
    """14 November 2026: a hundred decisions of a long session took Oída three to six seconds,
    against six allowed, and those that were late were withheld from the session's khipu."""
    from khipu.disclosure import DISCLOSURE_BATCH, routing_states
    from khipu.station_feed import OwnerReads

    asked = []

    def request(origin, path, data=None, **kwargs):
        ids = json.loads(data)["ids"]
        asked.append(len(ids))
        return {"states": {i: True for i in ids}}

    ids = [f"d{k:03}" for k in range(60)]
    assert all(OwnerReads(ORIGINS, request).routing_disclosed(ids).values())
    assert asked == [25, 25, 10] and DISCLOSURE_BATCH == 25
    asked.clear()
    import khipu.disclosure as disclosure

    original = disclosure.owner_request
    disclosure.owner_request = request
    try:
        assert all(routing_states(ids, ORIGINS).values())
    finally:
        disclosure.owner_request = original
    assert asked == [25, 25, 10]
