"""Phase 1 & 2 security, reliability, and supervisor regression tests for Khipu."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from khipu import arrivals, relay, relay_receiver
from khipu.workspace import WorkspaceRegistry


def test_relay_receiver_rejects_traversal_sha_and_bad_entries_before_disk_probe(tmp_path):
    rec = relay_receiver.Receiver(tmp_path, "/sessions")
    base = {
        "contract": "khipu/relay/v1",
        "session": "ses_" + "a" * 24,
        "idempotency_key": "k" * 20,
        "part": {"index": 0},
    }
    for bad_files in (
        [{"path": "ok.json", "sha256": "../../etc/passwd"}],
        [{"path": "../escape.json", "sha256": "a" * 64}],
        [{"path": "receipt.json", "sha256": "a" * 64}],
        [{"path": "a\\b.json", "sha256": "a" * 64}],
        ["not-a-dict"],
    ):
        with pytest.raises(ValueError):
            rec.received({**base, "manifest": {"files": bad_files}}, authorized=True)


def test_relay_keychain_token_maps_missing_security_binary_to_424(monkeypatch):
    def boom(*_a, **_kw):
        raise FileNotFoundError("security")

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(relay.RelayError) as exc:
        relay.keychain_token("khipu-test")
    assert exc.value.status == 424


def test_relay_handoffs_all_orders_and_limits_in_sql(tmp_path):
    h = relay.Handoffs(tmp_path)
    for i in range(5):
        h.put({"session": f"ses_{i:024x}", "part": 0, "closed_at": f"2026-12-0{i + 1}T00:00:00Z"})
    top = h.all(limit=2)
    assert [item["closed_at"] for item in top] == [
        "2026-12-05T00:00:00Z",
        "2026-12-04T00:00:00Z",
    ]


def test_arrivals_in_flight_reservation_caps_concurrent_staging_and_releases(tmp_path):
    store = arrivals.ArrivalStore(tmp_path, limit=100)
    ceiling = max(store.limit * 2, arrivals.MAX_BYTES * 2)
    r1 = store.begin("key_one_" + "a" * 16, arrivals.Declared())
    try:
        r1.write(b"x" * 70)
        assert store.in_flight_bytes == 70
        with pytest.raises(arrivals.ArrivalError) as exc:
            store.reserve_bytes(ceiling)
        assert exc.value.status == 507
    finally:
        r1.abort()
    assert store.in_flight_bytes == 0


def test_stack_supervisor_keeps_jev_offline_and_includes_external_roots(tmp_path):
    import json

    stack_path = Path(__file__).resolve().parents[1] / "scripts" / "stack.py"
    spec = importlib.util.spec_from_file_location("khipu_stack_mod", stack_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    op_root = tmp_path / "op"
    trial_root = tmp_path / "trial"
    ext_pool = tmp_path / "my_pool"
    ext_pool.mkdir()
    reg = WorkspaceRegistry(op_root, trial_root)
    reg.ensure_defaults()
    slug = reg.list()[0]["slug"]
    ws_json = op_root / "workspaces" / slug / "workspace.json"
    manifest = json.loads(ws_json.read_text(encoding="utf-8"))
    manifest["external_roots"] = [
        {"role": "audio_pool", "path": str(ext_pool), "access": "read_only"}
    ]
    ws_json.write_text(json.dumps(manifest), encoding="utf-8")

    cfg = {
        "operator_root": str(op_root),
        "trial_root": str(trial_root),
        "khipu_checkout": str(Path(__file__).resolve().parents[1]),
        "oida_checkout": str(tmp_path),
        "germ_checkout": str(tmp_path),
        "akousmata_checkout": str(tmp_path),
        "python": sys.executable,
        "jev_python": sys.executable,
        "jev_checkpoint": str(tmp_path),
        "ports": {"khipu": 5288, "oida": 8865, "germ": 5278, "akousmata": 8866, "jev": 5196},
        "profiles": {"oida": "stub", "germ": "mock"},
        "runtime": {"allow_model_downloads": True},
    }
    sup = mod.Supervisor(cfg)
    jev_env = sup.environment(slug, "gen_1", owner="jev")
    assert jev_env["HF_HUB_OFFLINE"] == "1"
    roots = sup.jev_roots(slug)
    assert str(ext_pool.resolve()) in roots
