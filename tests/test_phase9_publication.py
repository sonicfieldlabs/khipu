"""Phase 9: real SQLite owner grants and file transactions, entirely in fixtures."""

import importlib.util
import json
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from akousmata_app import publication

from khipu import audio_release, media_packaging, store_snapshot, trace_export
from khipu.disclosure_policy import DisclosureError
from khipu.export_safety import digest, promote_new_directory

spec = importlib.util.spec_from_file_location(
    "phase9_case", Path(__file__).resolve().parents[1] / "scripts/export_publication_case.py"
)
CASE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CASE)


def owner(root):
    conn = sqlite3.connect(root / "index.sqlite")
    conn.row_factory = sqlite3.Row

    def get(identifier):
        row = conn.execute(
            "SELECT record FROM akousmata WHERE akousma_id=?", (identifier,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    return SimpleNamespace(conn=conn, get=get)


@pytest.fixture
def case(tmp_path):
    root = tmp_path / "akousmata"
    root.mkdir()
    audio = tmp_path / "audio"
    audio.mkdir()
    # Packaging is a byte-integrity test, not an audio decoder/model test.
    (audio / "fixture.wav").write_bytes(b"RIFF-byte-integrity-fixture")
    sha = media_packaging.sha256_of(audio / "fixture.wav")
    record = {
        "akousma_id": "record-1",
        "created_at": "2026-01-01T00:00:00Z",
        "schema_version": "1.0",
        "summary": "approved summary",
        "subject": "PRIVATE-SUBJECT",
        "provenance": {"consent_status": "owned"},
        "audio": {"asset_id": "asset-1", "content_hash": "sha256:" + sha},
        "listening": {
            "oida.listen": {
                "payload": {
                    "title": "PRIVATE-TITLE",
                    "summary": "PRIVATE-NATIVE",
                    "claim_summary": {
                        "inferred": [
                            {
                                "statement": "PRIVATE-CLAIM",
                                "basis": "PRIVATE-BASIS",
                                "source": "PRIVATE-SOURCE",
                            }
                        ]
                    },
                }
            }
        },
        "auditum": {"actions": [{"note": "PRIVATE-ACTION"}]},
        "lineage": {"parent_akousma_ids": ["PRIVATE-PARENT"]},
    }
    own = owner(root)
    own.conn.execute(
        "CREATE TABLE akousmata (akousma_id TEXT PRIMARY KEY, created_at TEXT, record TEXT)"
    )
    own.conn.execute(
        "INSERT INTO akousmata VALUES (?,?,?)",
        (record["akousma_id"], record["created_at"], json.dumps(record)),
    )
    own.conn.commit()
    publication.grant(own, record["akousma_id"], ["summary"])
    own.conn.close()
    station = tmp_path / "station"
    grant = dict(
        asset_id="asset-1",
        record_id="record-1",
        audience="local",
        authorized_by="fixture operator",
        basis="fixture only",
        content_sha256=sha,
        record_sha256=digest(record),
        expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )
    audio_release.record_release(station, **grant)
    return SimpleNamespace(
        root=root,
        record=record,
        audio=audio,
        station=station,
        grant=grant,
        out=tmp_path / "release",
    )


def export(case, **kwargs):
    return CASE.export_transaction(
        root=case.root,
        case_id="fixture",
        out=case.out,
        station_root=case.station,
        audio_roots=(case.audio,),
        **kwargs,
    )


def approve(case, tmp_path, *, include_media=False, workspace=None, reviewer_group=None):
    preview = export(
        case,
        audience="editorial",
        dry_run=True,
        prepare_decision=True,
        include_media=include_media,
        workspace=workspace,
        reviewer_group=reviewer_group,
    )
    decision = preview["bundle"]["disclosure"]["approval_proposal"]
    decision.update(
        state="approved",
        authorized_by="fixture operator",
        reviewer="fixture reviewer",
        decision_id="test-decision",
        basis="fixture only",
        authorized_at=datetime.now(UTC).isoformat(),
        expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
    )
    path = tmp_path / "decision.json"
    path.write_text(json.dumps(decision))
    return path


def private_grant(case):
    from akousmata_app import editorial_grants

    own = owner(case.root)
    try:
        publication.revoke(own, "record-1")
        return editorial_grants.grant(
            own,
            "record-1",
            reviewer_group="board",
            expected_record_sha256=digest(case.record),
            authorized_by="fixture owner",
            basis="private board fixture",
            expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
        )
    finally:
        own.conn.close()


def test_editorial_audio_needs_private_group_not_public_grant(case):
    audio_release.record_release(case.station, **(case.grant | {"audience": "editorial"}))
    with pytest.raises(DisclosureError, match="reviewer group"):
        export(case, audience="editorial", include_media=True, dry_run=True, prepare_decision=True)
    for group in ("board", "different-board"):
        with pytest.raises(DisclosureError, match="private metadata grant is not current"):
            export(
                case,
                audience="editorial",
                reviewer_group=group,
                include_media=True,
                dry_run=True,
                prepare_decision=True,
            )


def test_private_metadata_withdrawal_refuses_even_records_only_previews(case):
    from akousmata_app import editorial_grants

    private_grant(case)
    own = owner(case.root)
    try:
        editorial_grants.revoke(
            own,
            "record-1",
            reviewer_group="board",
            authorized_by="fixture owner",
            basis="withdrawal",
        )
    finally:
        own.conn.close()
    with pytest.raises(DisclosureError, match="private metadata grant is not current"):
        export(
            case, audience="editorial", reviewer_group="board", dry_run=True, prepare_decision=True
        )


def test_private_audio_requires_matching_group_and_does_not_publish_record(case, tmp_path):
    private_grant(case)
    audio_release.record_release(case.station, **(case.grant | {"audience": "editorial"}))
    decision = approve(case, tmp_path, include_media=True, reviewer_group="board")
    with pytest.raises(DisclosureError):
        export(
            case,
            audience="editorial",
            include_media=True,
            reviewer_group="different-board",
            disclosure_decision=decision,
        )
    bundle = export(
        case,
        audience="editorial",
        include_media=True,
        reviewer_group="board",
        disclosure_decision=decision,
    )
    assert bundle["assets"][0]["media_included"]
    assert bundle["selection"]["reviewer_group"] == "board"
    own = owner(case.root)
    try:
        assert publication.public_record(own, "record-1") is None
    finally:
        own.conn.close()


def test_private_withdrawal_during_staging_refuses_export(case, tmp_path, monkeypatch):
    from akousmata_app import editorial_grants

    private_grant(case)
    audio_release.record_release(case.station, **(case.grant | {"audience": "editorial"}))
    decision = approve(case, tmp_path, include_media=True, reviewer_group="board")
    copy_media = CASE.copy_media

    def withdraw(*args, **kwargs):
        copy_media(*args, **kwargs)
        own = owner(case.root)
        try:
            editorial_grants.revoke(
                own,
                "record-1",
                reviewer_group="board",
                authorized_by="fixture owner",
                basis="withdrawn during staging",
            )
        finally:
            own.conn.close()

    monkeypatch.setattr(CASE, "copy_media", withdraw)
    with pytest.raises(DisclosureError, match="owner grant changed"):
        export(
            case,
            audience="editorial",
            include_media=True,
            reviewer_group="board",
            disclosure_decision=decision,
        )
    assert not case.out.exists()


def test_public_owner_projection_has_zero_nested_or_unapproved_leakage(case):
    bundle = export(case, audience="public")
    assert bundle["records"][0]["summary"] == "approved summary"
    assert "PRIVATE" not in json.dumps(bundle)
    assert "audio_releases" not in json.dumps(bundle)
    assert "selection" not in bundle and "trace" not in bundle
    assert not (case.out / "media").exists()


@pytest.mark.parametrize("state", ["revoked", "stale", "unpublished", "unknown"])
def test_public_denials_do_not_expose_even_record_identity(case, state):
    own = owner(case.root)
    if state == "revoked":
        publication.revoke(own, "record-1")
    elif state == "unpublished":
        own.conn.execute("DELETE FROM akousmata_public_grants")
    else:
        record = case.record | (
            {"summary": "changed"}
            if state == "stale"
            else {"provenance": {"consent_status": "unknown"}}
        )
        own.conn.execute("UPDATE akousmata SET record=?", (json.dumps(record),))
    own.conn.commit()
    own.conn.close()
    bundle = export(case, audience="public")
    assert bundle["records"] == []
    text = json.dumps(bundle)
    assert "record-1" not in text and "PRIVATE" not in text


def test_public_unavailable_owner_fails_closed(case, monkeypatch):
    def unavailable(*_):
        raise RuntimeError("fixture offline")

    monkeypatch.setattr(publication, "public_record", unavailable)
    with pytest.raises(DisclosureError, match="unavailable"):
        export(case, audience="public")
    assert not case.out.exists()


def test_editorial_requires_exact_approved_content(case, tmp_path):
    with pytest.raises(DisclosureError, match="explicit disclosure decision"):
        export(case, audience="editorial")
    decision = approve(case, tmp_path)
    bundle = export(case, audience="editorial", disclosure_decision=decision)
    assert bundle["claims"][0]["statement"] == "PRIVATE-CLAIM"
    assert bundle["disclosure"]["decision"]["scope"]["records"] == {"record-1": digest(case.record)}


def test_changed_record_cannot_reuse_editorial_approval(case, tmp_path):
    decision = approve(case, tmp_path)
    own = owner(case.root)
    own.conn.execute(
        "UPDATE akousmata SET record=?", (json.dumps(case.record | {"summary": "changed"}),)
    )
    own.conn.commit()
    own.conn.close()
    with pytest.raises(DisclosureError, match="exact content"):
        export(case, audience="editorial", disclosure_decision=decision)
    assert not case.out.exists()


def test_new_scheduler_trace_cannot_reuse_prior_editorial_approval(case, tmp_path):
    control = tmp_path / "workspace/station/control"
    control.mkdir(parents=True)
    with sqlite3.connect(control / "control.sqlite3") as db:
        db.execute("CREATE TABLE runs (payload TEXT)")
        db.execute(
            "INSERT INTO runs VALUES (?)",
            (
                json.dumps(
                    {"id": "run-1", "status": "complete", "results": {"record_id": "record-1"}}
                ),
            ),
        )
    with sqlite3.connect(control / "programs.sqlite3") as db:
        db.execute("CREATE TABLE programs (payload TEXT)")
        db.execute("CREATE TABLE swarms (payload TEXT)")
        db.execute(
            "INSERT INTO programs VALUES (?)",
            (json.dumps({"id": "program-1", "run_ids": ["run-1"], "events": []}),),
        )
    workspace = control.parents[1]
    decision = approve(case, tmp_path, workspace=workspace)
    with sqlite3.connect(control / "programs.sqlite3") as db:
        db.execute(
            "UPDATE programs SET payload=?",
            (
                json.dumps(
                    {
                        "id": "program-1",
                        "run_ids": ["run-1"],
                        "events": [{"type": "run", "run_id": "run-1", "cycle": 1, "step": 1}],
                    }
                ),
            ),
        )
    with pytest.raises(DisclosureError, match="exact content"):
        export(case, audience="editorial", disclosure_decision=decision, workspace=workspace)
    assert not case.out.exists()


def test_dry_run_resolves_media_but_leaves_no_output(case):
    preview = export(case, include_media=True, require_media=True, dry_run=True)
    assert preview["preview_only"] and not preview["published"]
    assert preview["bundle"]["assets"][0]["media_included"]
    assert not case.out.exists()
    assert not list(case.out.parent.glob(".centaur-export-*"))


def test_media_commit_manifest_paths_hashes_and_unrelated_authorizations(case):
    audio_release.record_release(
        case.station, **(case.grant | {"asset_id": "PRIVATE-OTHER", "record_id": "PRIVATE-OTHER"})
    )
    bundle = export(case, include_media=True, require_media=True)
    entry = bundle["media_manifest"]["entries"][0]
    assert entry["path"] == bundle["assets"][0]["media_path"]
    assert media_packaging.sha256_of(case.out / entry["path"]) == entry["sha256"]
    assert (case.out / entry["path"]).stat().st_size == entry["size_bytes"]
    assert "PRIVATE-OTHER" not in json.dumps(bundle)
    files = json.loads((case.out / "export-files.json").read_text())["files"]
    assert {f["path"] for f in files} == {"publication-case-fixture.json", entry["path"]}
    for item in files:
        assert media_packaging.sha256_of(case.out / item["path"]) == item["sha256"]
        assert (case.out / item["path"]).stat().st_size == item["size_bytes"]


@pytest.mark.parametrize(
    "change", ["owner-revoke", "audio-revoke", "record-update", "copy-failure"]
)
def test_failure_after_real_copy_leaves_no_publication(case, monkeypatch, change):
    real = CASE.copy_media
    copied = []

    def intervene(bundle, records, roots, staging):
        real(bundle, records, roots, staging)
        copied.extend((staging / "media").iterdir())
        assert copied and copied[0].is_file()
        if change == "copy-failure":
            raise OSError("injected failure after first successful copy")
        if change == "audio-revoke":
            audio_release.record_release(case.station, **case.grant, revoked=True)
        else:
            own = owner(case.root)
            if change == "owner-revoke":
                publication.revoke(own, "record-1")
            else:
                own.conn.execute(
                    "UPDATE akousmata SET record=?",
                    (json.dumps(case.record | {"summary": "changed"}),),
                )
                own.conn.commit()
            own.conn.close()

    monkeypatch.setattr(CASE, "copy_media", intervene)
    with pytest.raises((DisclosureError, OSError)):
        export(case, include_media=True)
    assert copied
    assert not case.out.exists()
    assert not list(case.out.parent.glob(".centaur-export-*"))
    assert all(not p.exists() for p in copied)


def test_editorial_revocation_during_staging_aborts(case, tmp_path, monkeypatch):
    decision = approve(case, tmp_path)

    def revoke(*_):
        value = json.loads(decision.read_text())
        value["state"] = "revoked"
        decision.write_text(json.dumps(value))

    monkeypatch.setattr(CASE, "copy_media", revoke)
    with pytest.raises(DisclosureError):
        export(case, audience="editorial", disclosure_decision=decision)
    assert not case.out.exists()


def test_editorial_trace_and_media_survive_reextraction_with_exact_approval(case, tmp_path):
    private_grant(case)
    audio_release.record_release(case.station, **(case.grant | {"audience": "editorial"}))
    control = case.station / "control"
    control.mkdir()
    run = {
        "id": "run-1",
        "status": "complete",
        "steps": [],
        "results": {
            "record_id": "record-1",
            "listening_operation_id": "op-not-materialized",
            "generation_review": {"parent_record_id": "PRIVATE-PARENT", "record_id": "record-1"},
        },
    }
    with sqlite3.connect(control / "control.sqlite3") as conn:
        conn.execute("CREATE TABLE runs (payload TEXT)")
        conn.execute("INSERT INTO runs VALUES (?)", (json.dumps(run),))
    decision = approve(
        case, tmp_path, include_media=True, workspace=tmp_path, reviewer_group="board"
    )
    bundle = export(
        case,
        audience="editorial",
        include_media=True,
        require_media=True,
        disclosure_decision=decision,
        workspace=tmp_path,
        reviewer_group="board",
    )
    assert bundle["assets"][0]["media_included"]
    assert bundle["trace"]["lineage_attestations"]["count"] == 1
    checks = bundle["trace"]["completeness"]["reference_checks"]
    assert {r["identity"] for r in checks["unresolved_edge_endpoints"]} == {
        "PRIVATE-PARENT",
        "op-not-materialized",
    }
    assert bundle["trace"]["completeness"]["status"] == "partial"


@pytest.mark.parametrize(
    "field,value",
    [("state", "unapproved"), ("audience", "public"), ("expires_at", "2000-01-01T00:00:00Z")],
)
def test_editorial_decision_negative_states(case, tmp_path, field, value):
    path = approve(case, tmp_path)
    decision = json.loads(path.read_text())
    decision[field] = value
    path.write_text(json.dumps(decision))
    with pytest.raises(DisclosureError):
        export(case, audience="editorial", disclosure_decision=path)
    assert not case.out.exists()


@pytest.mark.parametrize(
    "field,value",
    [("record_id", "other"), ("content_sha256", "c" * 64), ("record_sha256", "d" * 64)],
)
def test_audio_requires_exact_binding(case, field, value):
    releases = audio_release.AudioReleases.load(case.station)
    binding = {k: case.grant[k] for k in ("record_id", "content_sha256", "record_sha256")}
    assert not releases.permits("asset-1", "local", **(binding | {field: value}))[0]


def test_duplicate_revision_and_legacy_and_expiry_fail_closed(case):
    release = audio_release.AudioReleases.load(case.station).releases[0]
    with pytest.raises(audio_release.AudioReleaseError, match="duplicate"):
        audio_release.AudioReleases([release, replace(release, revoked=True)])
    binding = {k: case.grant[k] for k in ("record_id", "content_sha256", "record_sha256")}
    legacy = replace(
        release, revision=None, content_sha256=None, record_sha256=None, expires_at=None
    )
    assert not audio_release.AudioReleases([legacy]).permits("asset-1", "local", **binding)[0]
    expired = replace(
        release, authorized_at="2000-01-01T00:00:00Z", expires_at="2001-01-01T00:00:00Z"
    )
    assert not audio_release.AudioReleases([expired]).permits("asset-1", "local", **binding)[0]
    revoked = replace(release, revision=2, revoked=True)
    assert not audio_release.AudioReleases([revoked, release]).permits(
        "asset-1", "local", **binding
    )[0]


def test_no_case_path_traversal_or_destination_overwrite(case):
    with pytest.raises(ValueError, match="safe identifier"):
        CASE.export_transaction(root=case.root, case_id="../../escape", out=case.out)
    case.out.mkdir()
    (case.out / "keep").write_text("original")
    with pytest.raises(FileExistsError):
        export(case)
    assert (case.out / "keep").read_text() == "original"


def test_atomic_promotion_does_not_replace_even_empty_destination(tmp_path):
    staging, target = tmp_path / "stage", tmp_path / "target"
    staging.mkdir()
    target.mkdir()
    with pytest.raises(FileExistsError):
        promote_new_directory(staging, target)
    assert staging.is_dir() and target.is_dir()


def test_symlink_sources_and_outputs_cannot_escape(case, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "link.wav").symlink_to(case.audio / "fixture.wav")
    assert media_packaging.MediaResolver((elsewhere,)).resolve(case.grant["content_sha256"]) is None
    linked = tmp_path / "linked-root"
    linked.symlink_to(case.audio)
    with pytest.raises(media_packaging.MediaError, match="symlink"):
        media_packaging.MediaResolver((linked,)).resolve(case.grant["content_sha256"])
    case.out.symlink_to(elsewhere)
    with pytest.raises(FileExistsError):
        export(case, include_media=True)
    assert len(list(elsewhere.iterdir())) == 1


def test_missing_root_and_scan_budgets_are_distinct_from_absent_asset(case, monkeypatch):
    with pytest.raises(media_packaging.MediaError, match="root missing"):
        media_packaging.MediaResolver((case.audio / "missing",)).resolve(
            case.grant["content_sha256"]
        )
    monkeypatch.setattr(media_packaging, "MAX_INDEXED_FILES", 0)
    with pytest.raises(media_packaging.MediaError, match="budget"):
        export(case, include_media=True)
    assert not case.out.exists()


def test_cli_dry_run_with_output_and_required_media_writes_nothing(case):
    result = subprocess.run(
        [
            sys.executable,
            str(Path(CASE.__file__)),
            "--store",
            str(case.root),
            "--case",
            "fixture",
            "--out",
            str(case.out),
            "--dry-run",
            "--include-media",
            "--require-media",
            "--audio-root",
            str(case.audio),
            "--station-root",
            str(case.station),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["preview_only"]
    assert not case.out.exists()


def test_export_missing_trace_stores_is_explicitly_partial(case, tmp_path):
    bundle = export(case, workspace=tmp_path)
    assert bundle["trace"]["completeness"]["status"] == "partial"
    assert set(bundle["trace"]["completeness"]["unavailable_stores"]) == {
        "runs",
        "programs",
        "situated",
        "oida",
    }


def test_public_never_builds_a_native_trace(case, tmp_path, monkeypatch):
    def forbidden(*_):
        raise AssertionError("public projection must not inspect native trace content")

    monkeypatch.setattr(CASE, "_trace", forbidden)
    bundle = export(case, audience="public", workspace=tmp_path)
    assert "trace" not in bundle and "PRIVATE" not in json.dumps(bundle)


def test_lookup_byte_and_asset_limits_are_applied_before_full_hash(case, monkeypatch):
    monkeypatch.setattr(media_packaging, "MAX_ASSET_BYTES", 1)
    assert (
        media_packaging.MediaResolver((case.audio,)).resolve(case.grant["content_sha256"]) is None
    )
    monkeypatch.setattr(media_packaging, "MAX_ASSET_BYTES", 1024)
    monkeypatch.setattr(media_packaging, "MAX_SCAN_BYTES", 1)
    with pytest.raises(media_packaging.MediaError, match="byte/time budget"):
        media_packaging.MediaResolver((case.audio,)).resolve(case.grant["content_sha256"])


def test_audio_revocation_is_record_scoped_and_writer_is_serialized(case):
    second = case.grant | {"record_id": "record-2"}
    audio_release.record_release(case.station, **second)
    audio_release.record_release(case.station, **case.grant, revoked=True)
    releases = audio_release.AudioReleases.load(case.station)
    binding = {k: second[k] for k in ("record_id", "content_sha256", "record_sha256")}
    assert releases.permits("asset-1", "local", **binding)[0]
    assert len(releases.releases) == 3
    with audio_release.release_lock(case.station):
        with pytest.raises(audio_release.AudioReleaseError, match="busy"):
            audio_release.record_release(case.station, **second)


def test_audio_atomic_write_failure_keeps_original_history(case, monkeypatch):
    path = case.station / audio_release.AudioReleases.FILENAME
    before = path.read_bytes()

    def fail(*_):
        raise OSError("injected atomic write failure")

    monkeypatch.setattr(audio_release.os, "replace", fail)
    with pytest.raises(OSError):
        audio_release.record_release(case.station, **case.grant, revoked=True)
    assert path.read_bytes() == before
    assert not list(case.station.glob(".audio-release-*"))


def test_legacy_decisions_are_preserved_when_a_new_bound_decision_is_added(case):
    path = case.station / audio_release.AudioReleases.FILENAME
    legacy = {
        "contract": "centaur/audio-release/v1",
        "asset_id": "legacy-asset",
        "record_id": "legacy-record",
        "audience": "editorial",
        "authorized_by": "historic operator",
        "authorized_at": "2026-01-01T00:00:00Z",
        "basis": "historical attestation",
        "source_terms": "original terms",
        "revoked": False,
        "original_note": "preserve me",
    }
    path.write_text(json.dumps({"contract": "centaur/audio-release/v1", "releases": [legacy]}))
    audio_release.record_release(case.station, **case.grant)
    assert json.loads(path.read_text())["releases"][0] == legacy


@pytest.mark.parametrize(
    "field,value",
    [
        ("revoked", "false"),
        ("revision", True),
        ("authorized_at", "yesterday"),
        ("content_sha256", "abc"),
    ],
)
def test_malformed_audio_decisions_refuse(case, field, value):
    raw = audio_release.AudioReleases.load(case.station).releases[0].as_dict()
    raw[field] = value
    with pytest.raises(audio_release.AudioReleaseError):
        audio_release.AudioRelease.from_dict(raw)


def test_staged_file_corruption_is_caught_before_promotion(case, monkeypatch):
    real = CASE.copy_media

    def corrupt(bundle, records, roots, staging):
        real(bundle, records, roots, staging)
        next((staging / "media").iterdir()).write_bytes(b"corrupted")

    monkeypatch.setattr(CASE, "copy_media", corrupt)
    with pytest.raises(DisclosureError, match="staged file"):
        export(case, include_media=True)
    assert not case.out.exists()


def test_same_basename_snapshots_stay_distinct(tmp_path):
    paths = []
    for name, count in (("a", 1), ("b", 2)):
        root = tmp_path / name
        root.mkdir()
        path = root / "index.sqlite"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE records (value)")
            conn.executemany("INSERT INTO records VALUES (?)", [(i,) for i in range(count)])
        paths.append(path)
    with store_snapshot.SnapshotSet() as snapshots:
        a, b = (snapshots.add(str(i), p) for i, p in enumerate(paths))
        assert a.path != b.path
        for snap, expected in ((a, 1), (b, 2)):
            conn = snap.connect()
            assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == expected
            conn.close()
        assert not snapshots.receipt()["atomic_across_stores"]


def test_busy_snapshot_obeys_deadline_and_cleans_partial_file(tmp_path):
    source = tmp_path / "busy.sqlite"
    writer = sqlite3.connect(source)
    writer.execute("CREATE TABLE records(value)")
    writer.commit()
    writer.execute("BEGIN EXCLUSIVE")
    started = time.monotonic()
    try:
        with pytest.raises(store_snapshot.SnapshotError, match="deadline"):
            store_snapshot.take_snapshot(source, tmp_path / "stage", timeout=0.1)
    finally:
        writer.rollback()
        writer.close()
    assert time.monotonic() - started < 1.0
    assert not list((tmp_path / "stage").iterdir())


def test_interrupted_backup_cleans_owned_snapshot(case, tmp_path, monkeypatch):
    real_connect = sqlite3.connect

    class Interrupted(sqlite3.Connection):
        def backup(self, *args, **kwargs):
            raise KeyboardInterrupt("fixture interrupted copy")

    def connect(*args, **kwargs):
        return real_connect(*args, **kwargs, factory=Interrupted)

    monkeypatch.setattr(store_snapshot.sqlite3, "connect", connect)
    with pytest.raises(KeyboardInterrupt):
        store_snapshot.take_snapshot(case.root / "index.sqlite", tmp_path / "stage")
    assert not list((tmp_path / "stage").iterdir())


def test_export_enforces_join_window_before_output(case, monkeypatch):
    monkeypatch.setattr(store_snapshot.SnapshotSet, "spread_seconds", property(lambda _: 61.0))
    with pytest.raises(store_snapshot.SnapshotError, match="join window"):
        export(case, include_media=True)
    assert not case.out.exists()


@pytest.mark.parametrize("payload", ["not-json", "[]", "null"])
def test_malformed_trace_rows_are_not_silently_discarded(payload):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE runs(payload)")
    conn.execute("INSERT INTO runs VALUES (?)", (payload,))
    try:
        with pytest.raises(ValueError, match="Malformed trace receipt"):
            trace_export.TraceSources({"runs": conn}).rows("runs", "runs")
    finally:
        conn.close()
