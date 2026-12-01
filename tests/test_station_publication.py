"""Editorial publications of a session (`telar/station-publication/v1`) and editorial histories.

The world is the Station feed's: constructed receipts and fake owners. Its Akousmata index is
written here, with grants recorded through Akousmata's own editorial-grant functions and audio
releases through Khipu's, exactly as an operator would record them.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_station_feed import (
    EXCERPT_KEY,
    GENERATED_KEY,
    LOOPBACK,
    ORIGINS,
    Owners,
    receipts,
    research_world,
    write_workspace,
)

from khipu import station_publication as pub
from khipu.audio_release import record_release
from khipu.station_api import StationService, build_router
from khipu.station_feed import OwnerReads

GROUP = "editorial-board"
SESSION = "swarm:swarm-synthetic"
PRODUCER = {
    "system": "Khipu",
    "version": "0.4.0",
    "commit": "a" * 40,
    "tree_dirty": False,
    "exporter": "station_publication.py",
    "exporter_contract": pub.CONTRACT,
}
FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The Station feed tests' world: constructed receipts, fake owners, one Station service."""
    workspace = tmp_path / "workspace"
    write_workspace(workspace, receipts())
    owners = Owners(tmp_path)
    monkeypatch.setenv("GERM_OUTPUT_DIR", str(tmp_path / "germ-audio"))
    service = StationService(
        workspace / "station" / "feed", workspace, ORIGINS, OwnerReads(ORIGINS, owners)
    )
    app = FastAPI()
    app.include_router(build_router(ORIGINS, service_factory=lambda: service))
    client = TestClient(app, client=LOOPBACK)
    return dict(service=service, owners=owners, client=client, workspace=workspace, app=app)


class Writable:
    """Akousmata's grant functions write through ``conn`` and re-read through ``get``."""

    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path, isolation_level=None)

    def get(self, identifier):
        row = self.conn.execute(
            "SELECT record FROM akousmata WHERE akousma_id=?", (identifier,)
        ).fetchone()
        return json.loads(row[0]) if row else None


def distinct_render(world):
    """The fake owners write the same bytes for both sounds; a render must differ from its source."""
    import wave

    with wave.open(str(world["owners"].audio[GENERATED_KEY]), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x10\x00" * 4000)


def index(world) -> Writable:
    """The workspace's Akousmata index: the fixture records, owned, the excerpt's with its audio."""
    distinct_render(world)
    path = world["workspace"] / "akousmata" / "index.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE IF NOT EXISTS akousmata (akousma_id TEXT PRIMARY KEY, content_hash TEXT, record TEXT)"
    )
    excerpt = hashlib.sha256(world["owners"].audio[EXCERPT_KEY].read_bytes()).hexdigest()
    for record in world["owners"].records.values():
        value = {**record, "provenance": {"consent_status": "owned"}}
        if record["akousma_id"] == "akm_synthetic_a":
            value["audio"] = {"asset_id": "seg_synthetic_a", "content_hash": f"sha256:{excerpt}"}
        db.execute(
            "INSERT OR REPLACE INTO akousmata VALUES (?,?,?)",
            (
                value["akousma_id"],
                (value.get("audio") or {}).get("content_hash"),
                json.dumps(value),
            ),
        )
    db.commit()
    db.close()
    return Writable(path)


def grant_all(store: Writable, records):
    from akousmata_app import editorial_grants
    from akousmata_app.publication import _digest

    for rid in records:
        editorial_grants.grant(
            store,
            rid,
            reviewer_group=GROUP,
            expected_record_sha256=_digest(store.get(rid)),
            authorized_by="Synthetic Operator",
            basis="Submitted for editorial review",
            expires_at=FUTURE,
        )


def release_all(world, review):
    for sound in review["sounds_needing_release"]:
        record_release(
            world["workspace"] / "station",
            asset_id=sound["asset_id"],
            record_id=sound["record_id"],
            audience="editorial",
            authorized_by="Synthetic Operator",
            basis="Own material, for editorial review",
            content_sha256=sound["content_sha256"],
            record_sha256=sound["record_sha256"],
            expires_at=FUTURE,
        )


def approve(proposal, **changes):
    now = datetime.now(UTC)
    return {
        **proposal,
        "state": "approved",
        "decision_id": "decision-1",
        "authorized_by": "Synthetic Operator",
        "reviewer": "An editorial board",
        "basis": "Editorial review of a submission",
        "authorized_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(days=7)).isoformat(),
        **changes,
    }


def ready(world):
    """Grants and releases recorded for everything the session names; returns an approved decision."""
    store = index(world)
    svc = world["service"]
    svc.projector.tick()
    first = pub.prepare(svc, SESSION, reviewer_group=GROUP)
    grant_all(store, [r["record_id"] for r in first["review"]["records_without_grant"]])
    second = pub.prepare(svc, SESSION, reviewer_group=GROUP)
    release_all(world, second["review"])
    return approve(pub.prepare(svc, SESSION, reviewer_group=GROUP))


def build(world, tmp_path, decision, name="pub"):
    return pub.build(
        world["service"],
        SESSION,
        tmp_path / name,
        decision=decision,
        reviewer_group=GROUP,
        include_audio=True,
        producer_value=PRODUCER,
    )


def test_prepare_states_what_lacks_authority_and_writes_nothing(world, tmp_path):
    index(world)
    svc = world["service"]
    svc.projector.tick()
    proposal = pub.prepare(svc, SESSION, reviewer_group=GROUP)
    assert proposal["contract"] == pub.DECISION_CONTRACT
    assert proposal["state"] == "unapproved" and proposal["scope"]["session"] == SESSION
    review = proposal["review"]
    assert {r["record_id"] for r in review["records_without_grant"]} >= {"akm_synthetic_a"}
    assert review["sounds_included"] == 0
    kinds = {s["kind"] for s in review["sounds_needing_release"]}
    assert "germ_output" in kinds
    # GERM's sound ids embed a prompt slug; only its opaque key may name a release subject.
    assert "CANARY" not in json.dumps(proposal)
    assert not (svc.root / "publications").exists()


def test_a_publication_carries_granted_text_and_released_audio_under_its_decision(world, tmp_path):
    decision = ready(world)
    manifest = build(world, tmp_path, decision)
    assert manifest["contract"] == pub.CONTRACT and manifest["audience"] == "editorial"
    assert manifest["decision"]["scope"] == decision["scope"]
    assert pub.verify_publication(tmp_path / "pub") == manifest
    content = json.loads((tmp_path / "pub" / "content.json").read_text())
    assert content["audience"] == "editorial"
    assert any(
        c["state"] == "shared" and c.get("text") == "CANARY record summary"
        for c in content["items"]
    )
    audio = json.loads((tmp_path / "pub" / "audio.json").read_text())["items"]
    included = [a for a in audio if a["state"] == "included"]
    assert {a["role"] for a in included} == {"output", "input"}
    for row in included:
        data = (tmp_path / "pub" / row["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == row["sha256"] and data[:4] == b"RIFF"
    everything = "".join(p.read_text() for p in (tmp_path / "pub").glob("*.json"))
    assert "sound_library_CANARY" not in everything and "/Users/" not in everything
    assert {a["subject_kind"] for a in manifest["authority"]["audio"]} == {"record", "germ_output"}


def test_ungranted_record_text_is_not_shared_and_its_audio_does_not_travel(world, tmp_path):
    store = index(world)
    svc = world["service"]
    svc.projector.tick()
    first = pub.prepare(svc, SESSION, reviewer_group=GROUP)
    others = [r["record_id"] for r in first["review"]["records_without_grant"]]
    grant_all(store, [r for r in others if r != "akm_synthetic_a"])
    release_all(world, pub.prepare(svc, SESSION, reviewer_group=GROUP)["review"])
    manifest = build(world, tmp_path, approve(pub.prepare(svc, SESSION, reviewer_group=GROUP)))
    content = json.loads((tmp_path / "pub" / "content.json").read_text())["items"]
    for item in content:
        if item["ref"] == {"kind": "record_summary", "id": "akm_synthetic_a"}:
            assert item["state"] == "not_shared" and "text" not in item
    audio = json.loads((tmp_path / "pub" / "audio.json").read_text())["items"]
    assert {a["role"] for a in audio if a["state"] == "included"} == {"output"}
    assert manifest["counts"]["audio_included"] == 1


@pytest.mark.parametrize(
    "change",
    ["unapproved", "other scope", "expired", "no reviewer", "revoked grant", "changed record"],
)
def test_the_decision_must_approve_this_exact_projection(world, tmp_path, change):
    decision = ready(world)
    if change == "unapproved":
        decision["state"] = "unapproved"
    elif change == "other scope":
        decision["scope"] = {**decision["scope"], "content_sha256": "0" * 64}
    elif change == "expired":
        decision["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    elif change == "no reviewer":
        decision["reviewer"] = " "
    elif change == "revoked grant":
        from akousmata_app import editorial_grants

        editorial_grants.revoke(
            Writable(world["workspace"] / "akousmata" / "index.sqlite"),
            "akm_synthetic_a",
            reviewer_group=GROUP,
            authorized_by="Synthetic Operator",
            basis="withdrawn",
        )
    else:
        world["owners"].records["akm_synthetic_a"]["summary"] = "CANARY changed summary"
    with pytest.raises(pub.PublicationError):
        build(world, tmp_path, decision)
    assert not (tmp_path / "pub").exists()


def test_a_release_revoked_during_the_build_prevents_promotion(world, tmp_path, monkeypatch):
    decision = ready(world)
    staged = pub.verify_publication

    def revoke_then_verify(directory):
        from khipu.audio_release import AudioReleases

        manifest = staged(directory)
        root = world["workspace"] / "station"
        for row in manifest["authority"]["audio"]:
            prior = AudioReleases.load(root).find(row["asset_id"], "editorial", row["record_id"])
            record_release(
                root,
                asset_id=row["asset_id"],
                record_id=row["record_id"],
                audience="editorial",
                authorized_by="Synthetic Operator",
                basis="withdrawn",
                content_sha256=prior.content_sha256,
                record_sha256=prior.record_sha256,
                expires_at=prior.expires_at,
                revoked=True,
            )
        return manifest

    monkeypatch.setattr(pub, "verify_publication", revoke_then_verify)
    with pytest.raises(pub.PublicationError, match="changed during the build"):
        build(world, tmp_path, decision)
    assert not (tmp_path / "pub").exists()


def test_research_samples_are_never_published(world, tmp_path):
    research_world(world)
    decision = ready(world)
    build(world, tmp_path, decision)
    audio = json.loads((tmp_path / "pub" / "audio.json").read_text())["items"]
    research = [a for a in audio if "research" in str(a.get("reason"))]
    assert research and all(a["state"] == "not_included" for a in research)


def test_a_dirty_or_uncommitted_khipu_cannot_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(pub, "REPO", tmp_path)
    with pytest.raises(pub.PublicationError, match="committed Khipu"):
        pub.producer("0.4.0")


def test_the_verifier_refuses_tampering_and_missing_authority(world, tmp_path):
    decision = ready(world)
    build(world, tmp_path, decision)
    manifest_path = tmp_path / "pub" / "manifest.json"
    original = manifest_path.read_text()
    for mutate in (
        lambda m: m.pop("decision"),
        lambda m: m["producer"].update(tree_dirty=True),
        lambda m: m.update(audience="local"),
        lambda m: m["authority"].update(audio=[]),
        lambda m: m["authority"].update(records=[]),
    ):
        value = json.loads(original)
        mutate(value)
        manifest_path.write_text(json.dumps(value))
        with pytest.raises(pub.PublicationError):
            pub.verify_publication(tmp_path / "pub")
    manifest_path.write_text(original)
    (tmp_path / "pub" / "content.json").write_text("{}")
    with pytest.raises(pub.PublicationError):
        pub.verify_publication(tmp_path / "pub")


def test_publications_are_prepared_written_and_listed_through_the_station_section(
    world, monkeypatch
):
    decision = ready(world)
    monkeypatch.setattr(pub, "producer", lambda *args, **kwargs: PRODUCER)
    client = world["client"]
    body = {"session": SESSION, "reviewer_group": GROUP}
    prepared = client.post("/api/owner/station/publications/prepare", json=body)
    assert prepared.status_code == 200 and prepared.json()["scope"] == decision["scope"]
    refused = client.post("/api/owner/station/publications", json={**body, "decision": {}})
    assert refused.status_code == 409
    made = client.post("/api/owner/station/publications", json={**body, "decision": decision})
    assert made.status_code == 200, made.text
    listed = client.get("/api/owner/station/publications").json()["publications"]
    assert listed[0]["state"] == "verified" and listed[0]["session"]["key"] == SESSION
    assert client.post("/api/owner/station/publications/prepare", json={}).status_code == 400
    assert (
        client.post(
            "/api/owner/station/publications/prepare", json={**body, "include_audio": "yes"}
        ).status_code
        == 400
    )


# ── editorial histories ──────────────────────────────────────────────────────


def history_module():
    path = Path(__file__).resolve().parent.parent / "scripts" / "export_history.py"
    spec = importlib.util.spec_from_file_location("export_history", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def history(module):
    return {
        "contract": module.CONTRACT,
        "exported_at": datetime.now(UTC).isoformat(),
        "producer": dict(PRODUCER, exporter="export_history.py"),
        "workspace": "testing",
        "extraction": {"stores": {}},
        "disclosure": {"audience": "local", "publication_authorized": False},
        "data_dictionary": {},
        "counts": {"runs": 1},
        "sections": {"runs": [{"id": "run-1", "status": "complete"}]},
    }


def test_an_editorial_history_needs_an_approved_decision_for_exactly_its_content(tmp_path):
    module = history_module()
    bundle = history(module)
    decision = tmp_path / "decision.json"
    decision.write_text(json.dumps(approve(module.editorial_proposal(bundle))))
    authorized = module.make_editorial(json.loads(json.dumps(bundle)), decision)
    assert authorized["disclosure"]["audience"] == "editorial"
    assert authorized["disclosure"]["publication_authorized"] is True
    assert authorized["disclosure"]["decision"]["scope"] == module.editorial_scope(bundle)
    changed = json.loads(json.dumps(bundle))
    changed["sections"]["runs"][0]["status"] = "failed"
    with pytest.raises(module.DisclosureError):
        module.make_editorial(changed, decision)
    dirty = json.loads(json.dumps(bundle))
    dirty["producer"]["tree_dirty"] = True
    with pytest.raises(module.DisclosureError):
        module.make_editorial(dirty, decision)
