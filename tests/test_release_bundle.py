import hashlib
import importlib.util
import subprocess
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/build_khipu_release.py"
SPEC = importlib.util.spec_from_file_location("build_khipu_release", SCRIPT)
release = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(release)


def test_embedded_frontend_manifest_matches_source_tree(tmp_path):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<title>Khipu</title>")
    (frontend / "assets").mkdir()
    (frontend / "assets/app.js").write_text("console.log('khipu')")
    wheel = tmp_path / "khipu.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in frontend.rglob("*"):
            if path.is_file():
                archive.write(path, "khipu/static/" + path.relative_to(frontend).as_posix())

    assert release._embedded_tree(wheel, "khipu/static/") == release._tree_manifest(frontend)


def test_aggregate_changes_when_a_byte_changes(tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    item = root / "item"
    item.write_bytes(b"one")
    before = release._aggregate(release._tree_manifest(root))
    item.write_bytes(b"two")
    entries = release._tree_manifest(root)
    after = release._aggregate(entries)
    assert before != after
    assert entries["item"]["sha256"] == hashlib.sha256(b"two").hexdigest()
    assert after == release._aggregate(entries)


def test_archive_discovery_uses_project_metadata_and_rejects_missing_or_ambiguous(tmp_path):
    wheel = tmp_path / "sonicfield_khipu-0.6.0-py3-none-any.whl"
    sdist = tmp_path / "sonicfield_khipu-0.6.0.tar.gz"
    (tmp_path / "sonicfield_telar-0.6.0-py3-none-any.whl").touch()
    with pytest.raises(SystemExit, match="expected exactly one sonicfield_khipu"):
        release.discover_archives(tmp_path, "sonicfield-khipu", "0.6.0")
    wheel.touch()
    sdist.touch()
    assert release.discover_archives(tmp_path, "Sonicfield.Khipu", "0.6.0") == (wheel, sdist)
    (tmp_path / "sonicfield_khipu-0.6.0-py312-none-any.whl").touch()
    with pytest.raises(SystemExit, match="found 2"):
        release.discover_archives(tmp_path, "sonicfield-khipu", "0.6.0")


def test_release_output_must_be_new_and_external(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    monkeypatch.setattr(release, "ROOT", root)
    for target in (root, root / "dist", tmp_path):
        with pytest.raises(SystemExit):
            release.validate_output(target)
    release.validate_output(tmp_path / "new-release")


def test_isolated_source_check_detects_edits_and_new_files(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    item = tmp_path / "source.py"
    item.write_text("original\n")
    git("add", "source.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    commit = git("rev-parse", "HEAD")
    source = release._source_manifest(tmp_path)
    release.assert_source(tmp_path, commit, source)
    item.write_text("changed\n")
    with pytest.raises(SystemExit, match="source changed"):
        release.assert_source(tmp_path, commit, source)
    item.write_text("original\n")
    (tmp_path / "untracked.py").write_text("extra")
    with pytest.raises(SystemExit, match="source changed"):
        release.assert_source(tmp_path, commit, source)


def test_release_subprocess_cannot_inherit_an_operator_virtualenv(monkeypatch, tmp_path):
    monkeypatch.setenv("VIRTUAL_ENV", "/operator/environment")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "/operator/other-environment")
    monkeypatch.setenv("PYTHONPATH", "/operator/imports")
    seen = []

    def run(command, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout="ok")

    monkeypatch.setattr(release.subprocess, "run", run)
    assert release._run("uv", "--version", cwd=tmp_path, capture=True) == "ok"
    assert seen[0]["cwd"] == tmp_path
    assert not {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"} & seen[0]["env"].keys()
