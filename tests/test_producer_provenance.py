import importlib.util
import zipfile
from pathlib import Path

import pytest

from khipu.producer_provenance import MANIFEST, PREFIXES, verify_installed

script = Path(__file__).parents[1] / "scripts/seal_wheel_producer.py"
spec = importlib.util.spec_from_file_location("seal_wheel", script)
sealer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sealer)


def test_packaged_producer_verifies_without_git_and_refuses_payload_changes(tmp_path):
    wheel = tmp_path / "fixture.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name in (
            "khipu/source.py",
            "khipu/static/app.js",
            "telar/__init__.py",
            PREFIXES[-1] + "__init__.py",
        ):
            archive.writestr(name, b"original")
        archive.writestr("fixture.dist-info/RECORD", b"")
    sealer.seal(wheel, commit="a" * 40, version="0.6.0", tag="v0.6.0", source_sha256="b" * 64)
    install = tmp_path / "installed"
    install.mkdir()
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(install)
    assert verify_installed(install)["commit"] == "a" * 40
    (install / "khipu/source.py").write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        verify_installed(install)


def test_manifest_version_and_extra_payload_cannot_be_silently_accepted(tmp_path):
    import json

    (tmp_path / "khipu").mkdir()
    (tmp_path / MANIFEST).write_text(
        json.dumps({"contract": "khipu/producer-provenance/v1", "tree_dirty": True})
    )
    with pytest.raises(ValueError, match="clean committed"):
        verify_installed(tmp_path)
