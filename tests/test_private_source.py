"""Minimal candidate gates and explicit operator-input boundaries."""

import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_private_gate_refuses_runtime_material_and_private_notes(tmp_path):
    gate = runpy.run_path(str(ROOT / "scripts/check_private_source.py"))
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/acceptance-session.md").write_text("private operational note")
    (tmp_path / ".env").write_text("operator configuration")
    problems = gate["check"](tmp_path)
    assert any("private development document" in p for p in problems)
    assert any("environment material" in p for p in problems)


@pytest.mark.parametrize(
    "text",
    [
        'tailnet_origins = ["https://studio.tail0a0a0a.ts.net:5190"]',
        "Open HTTPS://Studio.Tail0A0A0A.TS.NET/monitor on the phone.",
        "served at listening-mac.quiet-river.ts.net",
        "a bare tailnet name: tail0a0a0a.ts.net",
        "a wildcard certificate for *.tail0a0a0a.ts.net",
        "after an ellipsis...studio.tail0a0a0a.ts.net",
        "a machine called example.tail0a0a0a.ts.net",
        "KHIPU_ORIGIN=studio.tail0a0a0a.ts.net_backup",
    ],
)
def test_private_gate_refuses_a_tailnet_name(tmp_path, text):
    gate = runpy.run_path(str(ROOT / "scripts/check_private_source.py"))
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/guide.md").write_text(text)
    assert gate["check"](tmp_path) == ["docs/guide.md: tailnet name"]


def test_private_gate_keeps_placeholders_and_example_names(tmp_path):
    gate = runpy.run_path(str(ROOT / "scripts/check_private_source.py"))
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/guide.md").write_text(
        "Pass an exact HTTPS `*.ts.net` origin, such as "
        "https://<machine>.<tailnet>.ts.net:5190 or https://station-node.example-tailnet.ts.net, "
        "or fixture.example.ts.net, or *.example-tailnet.ts.net; not notes.ts.network.\n"
        'if not host.endswith(".ts.net"):\n'
    )
    assert gate["check"](tmp_path) == []
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_host.py").write_text('HOST = "node.tail0a0a0a.ts.net"\n')
    assert gate["check"](tmp_path) == []


def test_new_radio_consent_requires_operator_input_and_keeps_old_receipts():
    generator = runpy.run_path(str(ROOT / "scripts/generate_capture_manifest.py"))
    station = dict(
        id="synthetic",
        name="Synthetic radio",
        url="https://example.com/radio",
        check_status="unchecked",
    )
    unknown = generator["build"]([station], [])["sources"][0]
    assert unknown["consent"] == "unknown"
    attestation = "Synthetic Operator: fictional test authorization only"
    admitted = generator["build"]([station], [], attestation=attestation)["sources"][0]
    assert admitted["consent"] == "granted" and admitted["consent_ref"] == attestation
    assert generator["build"]([station], [admitted])["sources"][0] == admitted
    with pytest.raises(SystemExit, match="512-character"):
        generator["build"]([station], [], attestation="x" * 513)


@pytest.mark.parametrize(
    "script", ["generate_qualification_matrix.py", "refresh_register_commit.py"]
)
def test_private_receipt_outputs_are_explicit_and_cannot_target_source(script):
    rejected = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / script),
            "--output",
            str(ROOT / "docs/forbidden.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert rejected.returncode == 2 and "outside the repository" in rejected.stderr
    missing = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script)], capture_output=True, text=True
    )
    assert missing.returncode == 2 and "--output" in missing.stderr


def test_pilot_fixture_is_synthetic_without_corpus_or_ground_truth():
    pilot = json.loads((ROOT / "tests/fixtures/eval/pilot-manifests.synthetic.json").read_text())
    assert pilot["synthetic"] and not pilot["runnable"] and len(pilot["excerpts"]) == 24
    assert all(
        e["source_sha256"] is None
        and e["rights_status"] == "unverified"
        and not e["proposed_review_targets"]
        for e in pilot["excerpts"]
    )


def test_source_inventory_never_polls_live_owners(monkeypatch):
    import urllib.request

    inventory = runpy.run_path(str(ROOT / "scripts/generate_inventory.py"))

    def forbidden(*args, **kwargs):
        raise AssertionError("source inventory must not query live owner data")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    built = inventory["build"]()
    assert not built["listening"]["route_presets"]["static_count_available"]
    assert "observation" not in built["listening"]["route_presets"]


def test_private_names_are_matched_by_hash_as_words_and_phrases(tmp_path):
    """The tree's private names are known only by hashes; here an invented name stands in."""
    import hashlib
    import json

    salt = "khipu-private-names-v1"

    def entry(name):
        return {
            "words": len(name.split()),
            "sha256": hashlib.sha256(f"{salt}:{name}".encode()).hexdigest(),
        }

    path = tmp_path / "names.json"
    path.write_text(
        json.dumps({"salt": salt, "names": [entry("zorblat"), entry("quiet harbour station")]})
    )
    gate = runpy.run_path(str(ROOT / "scripts/check_private_source.py"))
    names = gate["PrivateNames"](path)
    assert names.hits("A note on Zorblat's player.") == 1
    assert names.hits("zorblat.example and ZORBLAT") == 2
    assert names.hits("the Quiet  Harbour-Station replays") == 1
    assert names.hits("a quiet harbour, a station") == 0  # a phrase is its words in order
    assert names.hits("zorblatted harbour stations") == 0
    # The repository's own list holds hashes and no readable name.
    stored = json.loads((ROOT / "scripts" / "private_names.json").read_text())
    assert stored["names"] and all(set(n) == {"words", "sha256"} for n in stored["names"])
