"""Tests for S02: Retention and re-listening lifecycle.

Verifies:
- Three explicit operator retention modes: preserve, temp_buffer, do_not_preserve
- Buffer TTL formula: max(60.0, 2.0 * duration)
- Effective retention contract: centaur/effective-retention/v1
- Retention cleanup receipt: centaur/retention-receipt/v1
- Radio and Mac input constraints (temp_only & system_output)
- Re-listening guard against expired buffer or non-preserved audio
- External file protection (never deleted during cleanup)
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import options
from test_situated import fixture

from khipu.control import RunOptions, Start
from khipu.listening import Selection
from khipu.retention import (
    calculate_buffer_ttl,
    resolve_effective_retention,
)


def test_buffer_ttl_formula():
    """Buffer TTL is max(60.0, 2.0 * listened_seconds)."""
    assert calculate_buffer_ttl(10.0) == 60.0
    assert calculate_buffer_ttl(25.0) == 60.0
    assert calculate_buffer_ttl(30.0) == 60.0
    assert calculate_buffer_ttl(45.0) == 90.0
    assert calculate_buffer_ttl(60.0) == 120.0
    assert calculate_buffer_ttl(None) == 60.0


def test_resolve_effective_retention_preserve():
    source = Selection(kind="file", ref="/audio/tone.wav", label="Tone", seconds=15.0)
    effective = resolve_effective_retention("preserve", source)
    assert effective["contract"] == "centaur/effective-retention/v1"
    assert effective["requested_mode"] == "preserve"
    assert effective["effective_mode"] == "preserve"
    assert effective["status"] == "admitted"
    assert effective["location_class"] == "library"
    assert effective["source_audio_persists"] is True
    assert effective["relistening_supported"] is True
    assert effective["external_original"] is True
    assert effective["ttl_seconds"] is None
    assert effective["available_until"] is None


def test_resolve_effective_retention_temp_buffer():
    source = Selection(kind="microphone", ref="a" * 32, label="Mic", seconds=40.0)
    effective = resolve_effective_retention("temp_buffer", source)
    assert effective["contract"] == "centaur/effective-retention/v1"
    assert effective["requested_mode"] == "temp_buffer"
    assert effective["effective_mode"] == "temp_buffer"
    assert effective["status"] == "admitted"
    assert effective["location_class"] == "temp_buffer"
    assert effective["source_audio_persists"] is True
    assert effective["relistening_supported"] is True
    assert effective["external_original"] is False
    assert effective["ttl_seconds"] == 80.0
    assert effective["available_until"] is not None
    # Ensure available_until is future
    avail = datetime.fromisoformat(effective["available_until"])
    assert avail > datetime.now(UTC)


def test_resolve_effective_retention_do_not_preserve():
    source = Selection(kind="file", ref="/audio/tone.wav", label="Tone", seconds=10.0)
    effective = resolve_effective_retention("do_not_preserve", source)
    assert effective["contract"] == "centaur/effective-retention/v1"
    assert effective["requested_mode"] == "do_not_preserve"
    assert effective["effective_mode"] == "do_not_preserve"
    assert effective["status"] == "admitted"
    assert effective["location_class"] == "ephemeral"
    assert effective["source_audio_persists"] is False
    assert effective["relistening_supported"] is False
    assert effective["ttl_seconds"] is None
    assert effective["available_until"] is None


def test_source_constraints_radio_temp_only():
    source = Selection(kind="radio", ref="somafm", label="SomaFM", seconds=10.0)
    # Requested preserve on temp_only radio gets constrained to temp_buffer
    effective = resolve_effective_retention("preserve", source, source_constraint="temp_only")
    assert effective["status"] == "constrained"
    assert effective["effective_mode"] == "temp_buffer"
    assert "temporary capture only" in effective["reason"]

    # Requested temp_buffer is admitted cleanly
    admitted = resolve_effective_retention("temp_buffer", source, source_constraint="temp_only")
    assert admitted["status"] == "admitted"
    assert admitted["effective_mode"] == "temp_buffer"

    # Requested do_not_preserve is admitted cleanly
    dnp = resolve_effective_retention("do_not_preserve", source, source_constraint="temp_only")
    assert dnp["status"] == "admitted"
    assert dnp["effective_mode"] == "do_not_preserve"


def test_source_constraints_system_output():
    source = Selection(kind="microphone", ref="b" * 32, label="SysOut", seconds=10.0)
    effective = resolve_effective_retention("preserve", source, source_constraint="system_output")
    assert effective["status"] == "constrained"
    assert effective["effective_mode"] == "temp_buffer"
    assert "System output permits temporary audio only" in effective["reason"]


def test_run_options_retention_synchronization():
    sel = Selection(kind="file", ref="/a.wav", label="A")
    # preserve sets memory=record_audio and retain_library_audio=True
    opt_p = RunOptions(source=sel, retention_mode="preserve")
    assert opt_p.memory == "record_audio"
    assert opt_p.source.retain_library_audio is True

    # temp_buffer sets memory=record_audio but retain_library_audio=False (no durable copy)
    opt_t = RunOptions(source=sel, retention_mode="temp_buffer")
    assert opt_t.memory == "record_audio"
    assert opt_t.source.retain_library_audio is False

    # do_not_preserve sets memory=record and retain_library_audio=False
    opt_d = RunOptions(source=sel, retention_mode="do_not_preserve")
    assert opt_d.memory == "record"
    assert opt_d.source.retain_library_audio is False

    # Legacy memory=record sets retention_mode=do_not_preserve
    opt_legacy_r = RunOptions(source=sel, memory="record")
    assert opt_legacy_r.retention_mode == "do_not_preserve"
    assert opt_legacy_r.source.retain_library_audio is False

    # Legacy memory=record_audio sets retention_mode=preserve
    opt_legacy_ra = RunOptions(source=sel, memory="record_audio")
    assert opt_legacy_ra.retention_mode == "preserve"
    assert opt_legacy_ra.source.retain_library_audio is True


def test_relistening_guard_refuses_expired_buffer(tmp_path):
    runner, source, calls, heard = fixture(tmp_path, ["relisten", "stop"])
    expired_retention = {
        "contract": "centaur/effective-retention/v1",
        "effective_mode": "temp_buffer",
        "available_until": (datetime.now(UTC) - timedelta(seconds=10)).isoformat(),
    }
    chain = runner.follow("akm_1", source, retention=expired_retention)
    assert chain["status"] == "failed"
    assert "Temporary audio buffer expired" in chain["error"]
    assert "no fresh live capture was substituted" in chain["error"]


def test_relistening_guard_refuses_do_not_preserve(tmp_path):
    runner, source, calls, heard = fixture(tmp_path, ["relisten", "stop"])
    dnp_retention = {
        "contract": "centaur/effective-retention/v1",
        "effective_mode": "do_not_preserve",
    }
    chain = runner.follow("akm_1", source, retention=dnp_retention)
    assert chain["status"] == "failed"
    assert "not preserved under do_not_preserve policy" in chain["error"]
    assert "no fresh live capture was substituted" in chain["error"]


def test_relistening_succeeds_with_active_buffer(tmp_path):
    runner, source, calls, heard = fixture(tmp_path, ["relisten", "stop"])
    active_retention = {
        "contract": "centaur/effective-retention/v1",
        "effective_mode": "temp_buffer",
        "available_until": (datetime.now(UTC) + timedelta(seconds=120)).isoformat(),
    }
    chain = runner.follow("akm_1", source, retention=active_retention)
    assert chain["status"] == "complete"
    assert chain["record_ids"] == ["akm_1", "akm_2"]
    assert len(chain["moves"]) >= 1
    assert heard[0][0].kind == "library"


def test_retention_receipt_emission(service):
    s, calls, seen, _ = service
    opt = options(retention_mode="preserve")
    s.start(Start(request_id="receipt-test", options=opt))
    s.thread.join(5)
    run = s.get("receipt-test")
    assert run["status"] == "complete"
    receipt = run["results"]["retention_receipt"]
    assert receipt["contract"] == "centaur/retention-receipt/v1"
    assert receipt["status"] == "retained"
    assert receipt["requested_mode"] == "preserve"
    assert receipt["effective_mode"] == "preserve"
