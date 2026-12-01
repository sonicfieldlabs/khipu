import json
import sqlite3
from pathlib import Path

import pytest

from khipu import adoption as adoption_module
from khipu.adoption import adopt, tree_digest
from khipu.workspace import WorkspaceRegistry


def make_source(path, count=140):
    path.mkdir()
    db = sqlite3.connect(path / "index.sqlite")
    db.execute("create table records (id text primary key, payload text)")
    db.executemany(
        "insert into records values (?, ?)",
        [
            (f"akm_{i}", json.dumps({"id": f"akm_{i}", "location": f"file:///old/{i}.wav"}))
            for i in range(count)
        ],
    )
    db.commit()
    db.close()
    (path / "forgetting.jsonl").write_text('{"kind":"forgetting_receipt"}\n')
    (path / "spectral.json").write_text('{"kind":"spectral","uri":"file:///old/a.wav"}')
    (path / "conflict.json").write_text('{"kind":"authority_conflict"}')


def test_dry_run_is_bounded_and_source_preserving(tmp_path):
    source = tmp_path / "source"
    make_source(source)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": adoption_module.INVENTORY_CONTRACT,
                "sources": [
                    {
                        "role": "akousmata",
                        "path": str(source),
                        "admit": True,
                        "authority": "akousmata",
                    }
                ],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    before = tree_digest(source)
    report = adopt(registry, "testing", inventory, apply=False)
    assert report["mode"] == "dry_run" and report["sources"][0]["files"] == 4
    assert report["sources"][0]["file_uri_references"] == 1
    assert tree_digest(source) == before


def test_apply_uses_consistent_copy_and_preserves_authority(tmp_path):
    source = tmp_path / "source"
    make_source(source)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": "centaur/adoption-inventory/v1",
                "sources": [
                    {
                        "role": "akousmata",
                        "path": str(source),
                        "admit": True,
                        "authority": "akousmata",
                    }
                ],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    before = tree_digest(source)
    receipt = adopt(registry, "testing", inventory, apply=True)
    target = registry.workspaces / "testing/akousmata"
    assert receipt["mode"] == "apply" and (target / "index.sqlite").exists()
    assert (target / "forgetting.jsonl").exists()
    assert (target / "spectral.json").exists()
    assert (target / "conflict.json").exists()
    assert (
        sqlite3.connect(target / "index.sqlite")
        .execute("select count(*) from records")
        .fetchone()[0]
        == 140
    )
    assert tree_digest(source) == before
    assert (
        json.loads((target.parent / "workspace.json").read_text())["adoption_receipt"]["contract"]
        == "centaur/adoption-receipt/v1"
    )
    with pytest.raises(RuntimeError, match="already has"):
        adopt(registry, "testing", inventory, apply=True)


def test_apply_includes_committed_wal_without_touching_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    database = source / "index.sqlite"
    writer = sqlite3.connect(database)
    writer.execute("pragma journal_mode=wal")
    writer.execute("pragma wal_autocheckpoint=0")
    writer.execute("create table records (id integer primary key)")
    writer.executemany("insert into records values (?)", [(i,) for i in range(140)])
    writer.commit()
    assert Path(f"{database}-wal").stat().st_size > 0
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": "centaur/adoption-inventory/v1",
                "sources": [
                    {
                        "role": "akousmata",
                        "path": str(source),
                        "admit": True,
                        "authority": "akousmata",
                    }
                ],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    before = tree_digest(source)
    try:
        adopt(registry, "testing", inventory, apply=True)
        target = registry.workspaces / "testing/akousmata/index.sqlite"
        assert not Path(f"{target}-wal").exists()
        with sqlite3.connect(target) as adopted:
            assert adopted.execute("select count(*) from records").fetchone()[0] == 140
        assert tree_digest(source) == before
    finally:
        writer.close()


def test_inventory_refuses_symlinks_and_overlapping_sources(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    nested = source / "nested"
    nested.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (source / "linked").symlink_to(outside, target_is_directory=True)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": "centaur/adoption-inventory/v1",
                "sources": [{"role": "akousmata", "path": str(source), "admit": True}],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    with pytest.raises(ValueError, match="symlink"):
        adopt(registry, "testing", inventory, apply=False)
    (source / "linked").unlink()
    inventory.write_text(
        json.dumps(
            {
                "contract": "centaur/adoption-inventory/v1",
                "sources": [
                    {"role": "akousmata", "path": str(source), "admit": True},
                    {"role": "oida", "path": str(nested), "admit": True},
                ],
            }
        )
    )
    with pytest.raises(ValueError, match="overlapping"):
        adopt(registry, "testing", inventory, apply=False)


def test_apply_refuses_lifecycle_contention(tmp_path):
    source = tmp_path / "source"
    make_source(source)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": "centaur/adoption-inventory/v1",
                "sources": [
                    {
                        "role": "akousmata",
                        "path": str(source),
                        "admit": True,
                        "authority": "akousmata",
                    }
                ],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    with registry.switch_lease(), pytest.raises(RuntimeError):
        adopt(registry, "testing", inventory, apply=True)
    assert not (registry.workspaces / "testing/akousmata/index.sqlite").exists()


def test_publish_failure_restores_empty_workspace_and_preserves_source(tmp_path, monkeypatch):
    source = tmp_path / "source"
    make_source(source)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "contract": adoption_module.INVENTORY_CONTRACT,
                "sources": [
                    {
                        "role": "akousmata",
                        "path": str(source),
                        "admit": True,
                        "authority": "akousmata",
                    }
                ],
            }
        )
    )
    registry = WorkspaceRegistry(tmp_path / "operator")
    registry.ensure_defaults()
    workspace = registry.workspaces / "testing"
    original_manifest = (workspace / "workspace.json").read_bytes()
    source_before = tree_digest(source)
    real_replace = adoption_module.os.replace

    def interrupted_publish(source_path, destination_path):
        if Path(source_path).name.startswith(".adoption-testing-"):
            raise OSError("simulated interrupted publication")
        return real_replace(source_path, destination_path)

    monkeypatch.setattr(adoption_module.os, "replace", interrupted_publish)
    with pytest.raises(OSError, match="simulated interrupted publication"):
        adopt(registry, "testing", inventory, apply=True)

    assert (workspace / "workspace.json").read_bytes() == original_manifest
    assert tree_digest(source) == source_before
    assert not (registry.workspaces / ".adoption-backup-testing").exists()
    assert not (workspace / "akousmata/index.sqlite").exists()
