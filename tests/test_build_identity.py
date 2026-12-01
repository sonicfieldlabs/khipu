import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from khipu.build_identity import aggregate, capture, input_manifest, seal, verify_assets
from khipu.server import create_app


@pytest.fixture
def candidate(tmp_path):
    paths = ["web", "package-lock.json", "vite.artifact.config.ts", "scripts"]
    (tmp_path / "build-inputs.json").write_text(
        json.dumps(
            {
                "contract": "khipu/build-inputs/v1",
                "paths": [*paths, "build-inputs.json"],
                "exclude_names": ["__pycache__"],
                "exclude_suffixes": [".pyc"],
            }
        )
    )
    for name in ("web/app.js", "package-lock.json", "vite.artifact.config.ts", "scripts/build.mjs"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("initial")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=tmp_path,
        check=True,
    )
    for name in ("dist", "dist-artifact"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "index.html").write_text("built")
    return tmp_path


@pytest.mark.parametrize(
    "name", ["package-lock.json", "vite.artifact.config.ts", "scripts/build.mjs"]
)
def test_lock_config_and_script_edits_invalidate_inputs(candidate, name):
    before = capture(candidate)
    (candidate / name).write_text("changed")
    assert aggregate(input_manifest(candidate)) != before["inputs_sha256"]
    with pytest.raises(ValueError, match="changed during build"):
        seal(candidate, before, ["dist", "dist-artifact"])
    assert verify_assets(candidate / "dist")["status"] == "unrecorded"


@pytest.mark.parametrize("reader", ["dist", "dist-artifact"])
def test_both_readers_detect_changed_added_and_removed_output_bytes(candidate, reader):
    seal(candidate, capture(candidate), ["dist", "dist-artifact"])
    root = candidate / reader
    assert verify_assets(root)["status"] == "verified"
    (root / "index.html").write_text("tampered")
    assert verify_assets(root)["status"] == "mismatch"
    (root / "index.html").write_text("built")
    (root / "extra.js").write_text("extra")
    assert verify_assets(root)["status"] == "mismatch"
    (root / "extra.js").unlink()
    (root / "index.html").unlink()
    assert verify_assets(root)["status"] == "mismatch"


def test_receipt_is_sealed_and_does_not_leak_checkout_paths(candidate):
    seal(candidate, capture(candidate), ["dist", "dist-artifact"])
    assert str(candidate) not in (candidate / "dist/build-info.json").read_text()
    info = candidate / "dist/build-info.json"
    value = json.loads(info.read_text())
    value["commit"] = "forged"
    info.write_text(json.dumps(value))
    assert verify_assets(candidate / "dist")["status"] == "mismatch"


def test_source_archive_never_borrows_parent_checkout_identity(candidate):
    import shutil

    archive = candidate / "source-archive"
    archive.mkdir()
    for name in ["web", "scripts", "dist", "dist-artifact"]:
        shutil.copytree(candidate / name, archive / name)
    for name in ["build-inputs.json", "package-lock.json", "vite.artifact.config.ts"]:
        shutil.copy2(candidate / name, archive / name)
    before = capture(archive)
    assert before["commit"] is None and before["dirty"] is True
    seal(archive, before, ["dist", "dist-artifact"])
    for reader in ["dist", "dist-artifact"]:
        status = verify_assets(archive / reader)
        assert status["status"] == "verified"
        assert status["commit"] is None and status["dirty"] is True


def test_served_status_checks_actual_static_root_again_after_tampering(candidate):
    seal(candidate, capture(candidate), ["dist", "dist-artifact"])
    with TestClient(create_app(static_dir=candidate / "dist-artifact")) as client:
        first = client.get("/build-status.json")
        assert first.json()["status"] == "verified"
        assert first.json()["reader"] == "dist-artifact"
        assert first.headers["cache-control"] == "no-store"
        identity = client.get("/runtime.json").json()["identity"]
        (candidate / "dist-artifact/index.html").write_text("changed")
        assert client.get("/build-status.json").json()["status"] == "mismatch"
        runtime = client.get("/runtime.json").json()
        assert runtime["identity"] == identity
        assert runtime["served_artifact"]["status"] == "mismatch"


def test_private_env_and_symlink_inputs_are_refused(candidate, monkeypatch):
    monkeypatch.setenv("VITE_SECRET", "private")
    with pytest.raises(ValueError, match="overrides"):
        input_manifest(candidate)
    monkeypatch.delenv("VITE_SECRET")
    (candidate / "web/.env.local").write_text("private")
    with pytest.raises(ValueError, match="overrides"):
        input_manifest(candidate)
    (candidate / "web/.env.local").unlink()
    (candidate / "web/link.js").symlink_to(candidate / "package-lock.json")
    with pytest.raises(ValueError, match="symlinks"):
        input_manifest(candidate)


def test_concurrent_source_edit_while_sealing_removes_both_manifests(candidate, monkeypatch):
    from khipu import build_identity

    before = capture(candidate)
    original = build_identity.input_manifest
    calls = 0

    def edit_after_first_check(root):
        nonlocal calls
        calls += 1
        if calls == 2:
            (root / "package-lock.json").write_text("concurrent edit")
        return original(root)

    monkeypatch.setattr(build_identity, "input_manifest", edit_after_first_check)
    with pytest.raises(ValueError, match="changed while sealing"):
        seal(candidate, before, ["dist", "dist-artifact"])
    for reader in ("dist", "dist-artifact"):
        assert verify_assets(candidate / reader)["status"] == "unrecorded"


def test_generated_output_and_declared_auxiliary_exclusions_do_not_enter_inputs(candidate):
    declaration_path = candidate / "build-inputs.json"
    declaration = json.loads(declaration_path.read_text())
    declaration["exclude_names"].extend(["dist", "node_modules"])
    declaration["exclude_paths"] = ["web/auxiliary.ignore"]
    declaration_path.write_text(json.dumps(declaration))
    before = input_manifest(candidate)
    for name in ("web/dist/index.html", "web/node_modules/module.js", "web/auxiliary.ignore"):
        path = candidate / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("incidental local bytes")
    assert input_manifest(candidate) == before
