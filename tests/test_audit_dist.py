"""scripts/audit_dist.py refuses a build that carries private or fixture strings."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "audit_dist.py"
spec = importlib.util.spec_from_file_location("audit_dist", SCRIPT)
audit_dist = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit_dist)


def test_a_clean_build_passes_and_each_private_string_is_refused(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index.js").write_text('fetch("/api/station/v1/hello")')
    (tmp_path / "pulse.wav").write_bytes(b"RIFF" + bytes(32))
    assert audit_dist.main([str(tmp_path)]) == 0
    for text, why in [
        ("/Users/someone/audio.wav", "an absolute home path"),
        ("box.example-tailnet.ts.net", "a Tailnet hostname"),
        ("100.64.1.2", "a private address"),
        ("Bearer abcdefghijklmnopqrstuvwxyz", "a bearer token"),
        ("CANARY record summary", "a fixture canary"),
    ]:
        (tmp_path / "leak.js").write_text(text)
        count, found = audit_dist.audit([tmp_path])
        assert count == 3 and found == [f"{tmp_path / 'leak.js'}: {why}"], text
    assert audit_dist.main([str(tmp_path / "missing")]) == 2
