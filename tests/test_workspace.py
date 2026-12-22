import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from khipu.adoption import RECEIPT_CONTRACT
from khipu.server import create_app
from khipu.workspace import CONTRACT, WorkspaceRegistry, workspace_migration_plan


@pytest.fixture(autouse=True)
def isolated_station(tmp_path, monkeypatch):
    """Each test app must own its transport lease, even with parallel workers."""
    monkeypatch.setenv("KHIPU_STATION_ROOT", str(tmp_path / "station"))


def registry(tmp_path):
    value = WorkspaceRegistry(tmp_path / "operator", tmp_path / "global-trial")
    value.ensure_defaults()
    return value


def test_defaults_manifest_roundtrip_and_isolation(tmp_path):
    value = registry(tmp_path)
    testing, manual = value.load("testing"), value.load("manual")
    assert testing["contract"] == CONTRACT and testing["kind"] == "testing"
    assert manual["kind"] == "manual" and manual["adoption_receipt"] is None
    assert testing["id"] != manual["id"]
    context = value.publish_active("testing", generation="g1")
    assert context.paths["station_history"] == context.root / "station/history"
    assert context.trial_root == (tmp_path / "global-trial").resolve()


def test_manifest_rejects_traversal_symlink_and_writable_overlap(tmp_path):
    value = registry(tmp_path)
    path = value.workspaces / "manual/workspace.json"
    manifest = json.loads(path.read_text())
    manifest["paths"]["oida"] = "../escape"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="contained"):
        value.load("manual")
    manifest["paths"]["oida"] = "oida"
    external = tmp_path / "outside"
    external.mkdir()
    manifest["external_roots"] = [
        {"role": "old", "path": str(external), "access": "exclusive_write"}
    ]
    path.write_text(json.dumps(manifest))
    testing_path = value.workspaces / "testing/workspace.json"
    testing = json.loads(testing_path.read_text())
    testing["external_roots"] = [
        {"role": "also", "path": str(external / "nested"), "access": "exclusive_write"}
    ]
    testing_path.write_text(json.dumps(testing))
    with pytest.raises(ValueError, match="overlap"):
        value.context("testing")


def test_manifest_rejects_symlinked_workspace_path(tmp_path):
    value = registry(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = value.workspaces / "testing/oida"
    target.rmdir()
    target.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        value.load("testing")


def test_invalid_sibling_manifest_blocks_workspace_startup(tmp_path):
    value = registry(tmp_path)
    path = value.workspaces / "manual/workspace.json"
    path.write_text("{}")
    with pytest.raises(ValueError, match="invalid workspace manifest"):
        value.context("testing")


def test_archive_refuses_active_pending_and_multiprocess_lease(tmp_path):
    value = registry(tmp_path)
    value.publish_active("testing", generation="g1")
    with pytest.raises(RuntimeError, match="active"):
        value.archive("testing")
    value.request_switch("manual")
    with pytest.raises(RuntimeError, match="pending"):
        value.archive("manual")
    value.pending_path.unlink()
    with value.writer_lease("manual"):
        code = (
            "from pathlib import Path; from khipu.workspace import WorkspaceRegistry; "
            f"r=WorkspaceRegistry(Path({str(value.root)!r})); "
            "r.writer_lease('manual').acquire()"
        )
        child = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert child.returncode != 0 and "already write-leased" in child.stderr


def test_transferred_lease_remains_held_by_child(tmp_path):
    value = registry(tmp_path)
    lease = value.writer_lease("testing").acquire()
    assert lease.handle is not None
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        pass_fds=(lease.handle.fileno(),),
    )
    try:
        lease.transfer_to_children()
        with pytest.raises(RuntimeError, match="write-leased"):
            value.writer_lease("testing").acquire()
    finally:
        child.terminate()
        child.wait(timeout=5)
    with value.writer_lease("testing"):
        pass


def test_workspace_api_marks_pending_and_rejects_stale_browser(tmp_path):
    value = registry(tmp_path)
    context = value.publish_active("testing", generation="g1")
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:8765"},
        workspace_registry=value,
        workspace_context=context,
    )
    with TestClient(app) as client:
        response = client.get("/api/owner/workspaces")
        assert response.headers["X-Khipu-Workspace"] == context.id
        assert response.headers["X-Khipu-Generation"] == "g1"
        assert response.headers["X-Centaur-Workspace"] == context.id
        assert response.headers["X-Centaur-Generation"] == "g1"
        listing = response.json()
        assert listing["active_id"] == context.id
        stale = client.post("/api/owner/workspaces/manual/open")
        assert stale.status_code == 409
        assert stale.headers["X-Centaur-Workspace"] == context.id
        assert stale.headers["X-Centaur-Generation"] == "g1"
        accepted = client.post(
            "/api/owner/workspaces/manual/open",
            headers={"X-Centaur-Workspace": context.id, "X-Centaur-Generation": "g1"},
        )
        assert accepted.status_code == 200 and accepted.json()["status"] == "pending_restart"
        runtime = client.get("/runtime.json")
        assert runtime.json()["workspace"]["id"] == context.id
        assert runtime.headers["X-Centaur-Workspace"] == context.id
        assert runtime.headers["X-Centaur-Generation"] == "g1"


def test_workspace_headers_refuse_conflicting_spellings(tmp_path):
    value = registry(tmp_path)
    context = value.publish_active("testing", generation="g1")
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:8765"},
        workspace_registry=value,
        workspace_context=context,
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/owner/workspaces/manual/open",
            headers={
                "X-Khipu-Workspace": context.id,
                "X-Centaur-Workspace": "ws_000000000000000000000000",
                "X-Khipu-Generation": "g1",
                "X-Centaur-Generation": "g1",
            },
        )
    assert response.status_code == 409
    assert "conflicts" in response.json()["detail"]


def test_workspace_migration_plan_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr("khipu.workspace.sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    former = tmp_path / "centaur-listening-central"
    former.mkdir()
    before = sorted(tmp_path.rglob("*"))
    plan = workspace_migration_plan()
    assert plan["dry_run"] is True and plan["writes"] is False
    assert plan["state"] == "legacy_available"
    assert plan["selected_root"] == str(former.resolve())
    assert plan["proposed_operation"] == "copy_verify_then_switch"
    assert sorted(tmp_path.rglob("*")) == before


def test_workspace_open_launches_supervised_restart(tmp_path, monkeypatch):
    value = registry(tmp_path)
    context = value.publish_active("testing", generation="g1")
    config = tmp_path / "stack.toml"
    launcher = tmp_path / "scripts/stack.py"
    config.write_text("operator_root = 'fixture'\n")
    launcher.parent.mkdir()
    launcher.write_text("# fixture launcher\n")
    monkeypatch.setenv("LISTENINGSTACK_CONFIG", str(config))
    monkeypatch.setenv("LISTENINGSTACK_LAUNCHER", str(launcher))
    monkeypatch.delenv("KHIPU_RESTART_WAIT_SECONDS", raising=False)
    calls = []

    class Child:
        pid = 424242

    def fake_popen(*args, **kwargs):
        calls.append((args, kwargs))
        return Child()

    monkeypatch.setattr("khipu.workspace.subprocess.Popen", fake_popen)
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:8765"},
        workspace_registry=value,
        workspace_context=context,
    )
    try:
        with TestClient(app) as client:
            listing = client.get("/api/owner/workspaces").json()
            assert listing["restart_available"] is True
            response = client.post(
                "/api/owner/workspaces/manual/open",
                headers={"X-Centaur-Workspace": context.id, "X-Centaur-Generation": "g1"},
            )
        assert response.status_code == 200
        assert response.json()["status"] == "restart_requested"
        assert response.json()["wait_seconds"] == 90
        assert value.pending()["slug"] == "manual"
        assert calls[0][0][0][-1] == "manual"
        assert (
            json.loads((value.root / "runtime/restart-request.json").read_text())["pid"] == 424242
        )
        (value.root / "runtime/restart-request.json").unlink()
        monkeypatch.setenv("KHIPU_RESTART_WAIT_SECONDS", "245")
        response = client.post(
            "/api/owner/workspaces/testing/restart",
            headers={"X-Centaur-Workspace": context.id, "X-Centaur-Generation": "g1"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "restart_requested"
        assert response.json()["wait_seconds"] == 245
        assert calls[-1][0][0][-1] == "testing"
        (value.root / "runtime/restart-request.json").unlink()
        response = client.post(
            "/api/owner/workspaces/testing/open",
            headers={"X-Centaur-Workspace": context.id, "X-Centaur-Generation": "g1"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "already_active"
        assert len(calls) == 2
    finally:
        (value.root / "runtime/restart-request.json").unlink(missing_ok=True)


def test_read_only_summary_does_not_create_store(tmp_path):
    value = registry(tmp_path)
    before = sorted(str(p.relative_to(value.root)) for p in value.root.rglob("*"))
    summary = value.summary(value.load("testing"))
    after = sorted(str(p.relative_to(value.root)) for p in value.root.rglob("*"))
    assert summary["summary_states"] == {
        "records": "missing",
        "runs": "missing",
        "programs": "missing",
    }
    assert before == after


def test_summary_reports_unsupported_and_corrupt_without_repair(tmp_path):
    value = registry(tmp_path)
    manifest = value.load("testing")
    root = value.workspaces / "testing"
    (root / "akousmata/index.sqlite").write_bytes(b"not a database")
    import sqlite3

    db = sqlite3.connect(root / "station/control/control.sqlite3")
    db.execute("create table unrelated (id integer)")
    db.close()
    before = (root / "akousmata/index.sqlite").read_bytes()
    summary = value.summary(manifest)
    assert summary["summary_states"]["records"] == "corrupt"
    assert summary["summary_states"]["runs"] == "unsupported_schema"
    assert (root / "akousmata/index.sqlite").read_bytes() == before


def test_prepared_generation_is_readable_but_cannot_mutate_before_publication(tmp_path):
    from dataclasses import replace

    from khipu import owner_binding

    value = registry(tmp_path)
    old = value.publish_active("testing", generation="old")
    context = replace(old, generation="prepared")
    app = create_app(
        owner_urls={"oida": "http://127.0.0.1:8765"},
        workspace_registry=value,
        workspace_context=context,
    )
    headers = {"X-Centaur-Workspace": context.id, "X-Centaur-Generation": "prepared"}
    try:
        with TestClient(app) as client:
            assert client.get("/runtime.json").json()["workspace"]["generation"] == "prepared"
            assert not owner_binding.workspace_ready()
            assert (
                client.post("/api/owner/workspaces/manual/open", headers=headers).status_code == 409
            )
            value.publish_active("testing", generation="prepared")
            assert owner_binding.workspace_ready()
            opened = client.post("/api/owner/workspaces/manual/open", headers=headers)
            assert opened.status_code == 200, opened.text
    finally:
        owner_binding.configure({}, None)


def test_archive_is_serialized_with_lifecycle(tmp_path):
    value = registry(tmp_path)
    with value.switch_lease(), pytest.raises(RuntimeError):
        value.archive("manual")
    assert value.load("manual")["archived"] is False


def test_summary_does_not_report_stale_wal_counts(tmp_path):
    import sqlite3

    from khipu.adoption import tree_digest

    value = registry(tmp_path)
    directory = value.workspaces / "testing/akousmata"
    writer = sqlite3.connect(directory / "index.sqlite")
    try:
        writer.execute("pragma journal_mode=wal")
        writer.execute("pragma wal_autocheckpoint=0")
        writer.execute("create table records (id integer)")
        writer.execute("insert into records values (1)")
        writer.commit()
        before = tree_digest(directory)
        summary = value.summary(value.load("testing"))
        assert summary["counts"]["records"] is None
        assert summary["summary_states"]["records"] == "wal_pending"
        assert tree_digest(directory) == before
    finally:
        writer.close()


def test_summary_counts_canonical_akousmata_table(tmp_path):
    import sqlite3

    value = registry(tmp_path)
    path = value.workspaces / "testing/akousmata/index.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("create table akousmata (id text)")
        db.execute("insert into akousmata values ('fixture')")
    db.close()
    summary = value.summary(value.load("testing"))
    assert summary["counts"]["records"] == 1
    assert summary["summary_states"]["records"] == "available"


def test_summary_carries_the_manifest_for_the_inspector_but_no_external_path(tmp_path):
    value = registry(tmp_path)
    manifest = dict(
        value.load("testing"),
        adoption_receipt={
            "contract": RECEIPT_CONTRACT,
            "receipt": "runtime/adoption-20260925T000000Z.json",
            "created_at": "2026-09-25T00:00:00+00:00",
            "source_digests": ["a" * 64],
        },
        eval_preset={"id": "auditumswe-conformance", "sha256": "b" * 64},
        external_roots=[{"path": "/Users/someone/private/archive", "mode": "read"}],
    )
    summary = value.summary(manifest)
    assert summary["created_at"] == manifest["created_at"]
    assert summary["adoption_receipt"]["receipt"] == "runtime/adoption-20260925T000000Z.json"
    assert summary["eval_preset"] == {"id": "auditumswe-conformance", "sha256": "b" * 64}
    assert summary["external_roots"] == 1
    assert "/Users/someone" not in json.dumps(summary)
