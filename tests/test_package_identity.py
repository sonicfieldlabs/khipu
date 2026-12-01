import hashlib
import importlib.util
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from khipu import package_identity


@pytest.fixture
def installed(tmp_path, monkeypatch):
    file = tmp_path / "example" / "code.py"
    file.parent.mkdir()
    file.write_bytes(b"reviewed bytes")
    manifest = tmp_path / "payloads.json"
    manifest.write_text(
        json.dumps(
            {
                "contract": "khipu/package-payloads/v1",
                "packages": [
                    {
                        "distribution": "example",
                        "version": "1.0",
                        "wheel_sha256": "a" * 64,
                        "files": {"example/code.py": hashlib.sha256(file.read_bytes()).hexdigest()},
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(package_identity, "manifest_path", lambda: manifest)
    dist = SimpleNamespace(version="1.0", locate_file=lambda name: tmp_path / name)
    monkeypatch.setattr(package_identity, "distribution", lambda name: dist)
    return file, manifest, dist


def test_same_version_payload_substitution_is_detected(installed):
    file, _, _ = installed
    assert package_identity.snapshot()["status"] == "verified"
    file.write_bytes(b"substituted same-version code")
    result = package_identity.snapshot()
    assert result["status"] == "unverified"
    assert result["packages"][0]["status"] == "mismatch"
    assert result["packages"][0]["mismatched_files"] == 1
    assert str(file.parent) not in json.dumps(result)


def test_missing_payload_and_wrong_version_do_not_verify(installed):
    file, _, dist = installed
    dist.version = "2.0"
    assert package_identity.snapshot()["packages"][0]["status"] == "mismatch"
    dist.version = "1.0"
    file.unlink()
    assert package_identity.snapshot()["packages"][0]["mismatched_files"] == 1


def test_absent_distribution_or_manifest_do_not_verify(installed, monkeypatch):
    _, manifest, _ = installed

    def missing(name):
        raise package_identity.PackageNotFoundError(name)

    monkeypatch.setattr(package_identity, "distribution", missing)
    assert package_identity.snapshot()["packages"][0]["status"] == "unavailable"
    manifest.write_text("{}")
    assert package_identity.snapshot() == {"status": "unavailable", "packages": []}


def test_cohort_check_rejects_same_version_wheel_replacement(tmp_path):
    root = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        "check_local_packages", root / "scripts/check_local_packages.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shutil.copytree(root / "vendor", tmp_path / "vendor")
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(root / name, tmp_path / name)
    payload, _ = module.generated(tmp_path)
    assert len(payload["packages"]) == 3
    manifest = json.loads((tmp_path / "vendor/compatibility.json").read_text())
    wheel = tmp_path / manifest["packages"][0]["wheel"]
    wheel.write_bytes(wheel.read_bytes() + b"same version substituted bytes")
    with pytest.raises(ValueError, match="Wheel hash mismatch"):
        module.generated(tmp_path)
