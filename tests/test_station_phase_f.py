import importlib.util
import struct
from pathlib import Path

import pytest

from khipu.station_api import StationService, read_wav


def generator():
    spec = importlib.util.spec_from_file_location(
        "manifest_generator", Path(__file__).parents[1] / "scripts/generate_capture_manifest.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_preserves_policy_and_changes_only_selected_source():
    g = generator()
    stations = [
        dict(id=x, name=x, url="https://example.com/" + x, check_status="unchecked")
        for x in ("a", "b")
    ]
    policy = {"attestation": "Original dated operator attestation", "ttl_seconds": 600}
    first = g.build(stations, [], research=policy, research_ids=frozenset({"a"}))
    first["sources"][0]["consent_ref"] = "Operator custom consent"
    first["sources"].append({"id": "local", "adapter": "file"})
    assert g.build(stations, first["sources"]) == first
    changed = g.build(
        stations,
        first["sources"],
        research={**policy, "ttl_seconds": 120},
        research_ids=frozenset({"b"}),
    )
    assert changed["sources"][0] == first["sources"][0]
    assert changed["sources"][2] == first["sources"][2]
    removed = g.build(stations, changed["sources"], remove_research_ids=frozenset({"a"}))
    assert removed["sources"][0]["retention"] == "temp_only"
    assert "research" not in removed["sources"][0]
    assert removed["sources"][1] == changed["sources"][1]
    stations[0]["checked_at"] = "2026-09-24T00:00:00Z"
    probed = g.build(stations, first["sources"], update_probe=True)
    for key in ("consent", "consent_ref", "retention", "research"):
        assert probed["sources"][0][key] == first["sources"][0][key]


def wav(path, fmt, data):
    body = (
        b"WAVEfmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


@pytest.mark.parametrize("code,bits", [(1, 8), (1, 16), (1, 24), (1, 32), (3, 32), (3, 64)])
def test_wav_formats_and_silence(tmp_path, code, bits):
    path = tmp_path / "silence.wav"
    width = bits // 8
    data = bytes([128] * 20) if bits == 8 else bytes(width * 20)
    wav(path, struct.pack("<HHIIHH", code, 1, 10, 10 * width, width, bits), data)
    channels, rate, samples, frames = read_wav(path)
    assert (channels, rate, frames) == (1, 10, 20)
    assert not samples.any()


@pytest.mark.parametrize(
    "fmt",
    [
        b"short",
        struct.pack("<HHIIHH", 1, 1, 10, 0, 0, 0),
        struct.pack("<HHIIHH", 1, 0, 10, 20, 2, 16),
        struct.pack("<HHIIHH", 1, 1, 10, 99, 2, 16),
    ],
)
def test_malformed_waveform_is_controlled(tmp_path, fmt):
    path = tmp_path / "bad.wav"
    wav(path, fmt, b"00")
    service = object.__new__(StationService)
    service.peak_cache = {}
    assert service.peaks("snd_test", path)["state"] == "unavailable"


def test_long_waveform_reports_exact_prefix(tmp_path):
    path = tmp_path / "long.wav"
    wav(path, struct.pack("<HHIIHH", 1, 1, 10, 20, 2, 16), bytes(20 * 1000))
    service = object.__new__(StationService)
    service.peak_cache = {}
    peaks = service.peaks("snd_test", path)
    assert peaks["duration_seconds"] == 1000
    assert peaks["analyzed_end_seconds"] == 900
    assert peaks["partial"] is True
    assert all(pair == [0, 0] for pair in peaks["bins"])


def test_extensible_and_truncated_waveforms(tmp_path):
    path = tmp_path / "extended.wav"
    fmt = (
        struct.pack("<HHIIHHHHI", 0xFFFE, 1, 10, 20, 2, 16, 22, 16, 0)
        + struct.pack("<I", 1)
        + bytes.fromhex("00001000800000aa00389b71")
    )
    wav(path, fmt, bytes(40))
    assert read_wav(path)[3] == 20
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match="truncated"):
        read_wav(path)
    wav(path, fmt[:26], bytes(40))
    with pytest.raises(ValueError, match="extensible"):
        read_wav(path)


def test_stereo_peaks_preserve_both_channel_extrema(tmp_path):
    path = tmp_path / "stereo.wav"
    wav(path, struct.pack("<HHIIHH", 1, 2, 10, 40, 4, 16), struct.pack("<hh", 16384, -8192) * 100)
    service = object.__new__(StationService)
    service.peak_cache = {}
    peaks = service.peaks("snd_test", path)
    assert peaks["bins"][0] == [-0.25, 0.5]
    assert peaks["analyzed_end_seconds"] == 10
    assert peaks["partial"] is False


def test_manifest_cli_preserves_existing_radio_and_dry_run_writes_nothing(
    tmp_path, monkeypatch, capsys
):
    import json
    import sys

    g = generator()
    stations = [dict(id="a", name="A", url="https://example.com/a", check_status="unchecked")]
    policy = {"attestation": "Dated original attestation", "ttl_seconds": 600}
    manifest = g.build(stations, [], research=policy, research_ids=frozenset({"a"}))
    target = tmp_path / "capture-sources.json"
    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    before = target.read_bytes()
    monkeypatch.setattr(g, "catalogue", lambda: stations)
    monkeypatch.setattr(sys, "argv", ["generator", "--workspace-oida", str(tmp_path)])
    assert g.main() == 0
    assert target.read_bytes() == before
    assert "No semantic changes" in capsys.readouterr().err
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "generator",
            "--workspace-oida",
            str(tmp_path),
            "--remove-research-sample",
            "a",
            "--dry-run",
        ],
    )
    assert g.main() == 0
    assert target.read_bytes() == before
    assert json.loads(capsys.readouterr().out)["sources"][0]["retention"] == "temp_only"
