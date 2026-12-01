"""Ten agent-native synthetic assertions, measured with Oída's production pyramid.

Requires the compatible GERM, Oída and AKOÚŌ distributions. No playback or store writes.
The original package's analytic projection is replaced with the full-window pyramid level.
PCM16 introduces quantization; the original amplitude and phase tolerances are retained.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from akouo_contract.apertures import aperture_decision
from oida.dsp_multires import pyramid
from scipy.signal import resample_poly
from server.spectral_synthesis import render


def spectrum(samples, rate):
    for level in pyramid(samples[:, None], rate):
        if level["state"] == "available" and level["window_samples"] == len(samples):
            return level["complex"][0, :, 0].copy()
    raise AssertionError("Full-window measurement was not admitted by Oída")


def guard(rate, retained):
    request = dict(
        contract="akouo/aperture-request/v1",
        request_id="fixture:request",
        mode="beyond",
        bands_hz=[[39999, 40001]],
        subject_ref="fixture:signal",
        representation_ref="fixture:representation",
        route_ref="oida:pyramid:v1",
        claim_kind="digital_dsp",
        window_s=[0, 1],
    )
    route = {k: request[k] for k in ("subject_ref", "representation_ref", "route_ref")}
    route.update(
        sampled_representation=dict(
            status="known", validated=True, bands_hz=[[0, min(rate / 2, retained)]], window_s=[0, 1]
        ),
        analysis=dict(status="known", validated=True, bands_hz=[[0, rate / 2]], window_s=[0, 1]),
        capture=dict(status="unknown"),
        model_input=dict(status="not_applicable"),
    )
    return aperture_decision(request, resolve_route=lambda _: route)


def run():
    fs = 192000
    pcm, receipt = render(
        "additive",
        dict(
            sample_rate=fs,
            frequencies=[1000, 40000],
            partials=[1, 1],
            gain=0.2,
            envelope_seconds=[0, 0],
        ),
        1,
        42,
        lambda: False,
    )
    x = pcm.astype(np.float64) / 32768
    y = resample_poly(x, 1, 4, window=("kaiser", 8.6))
    alias = x[::4]
    up = resample_poly(y, 4, 1, window=("kaiser", 8.6))
    native, filtered, wrong, expanded, inverted = (
        spectrum(s, r) for s, r in ((x, fs), (y, 48000), (alias, 48000), (up, fs), (-x, fs))
    )
    measurements = dict(
        native_40k=2 * abs(native[40000]),
        filtered_1k=2 * abs(filtered[1000]),
        filtered_alias_8k=2 * abs(filtered[8000]),
        naive_alias_8k=2 * abs(wrong[8000]),
        upsampled_40k=2 * abs(expanded[40000]),
        inversion_magnitude_difference=float(np.max(abs(abs(native) - abs(inverted)))),
        inversion_phase=float(np.angle(inverted[40000] / native[40000])),
    )
    gates = {
        "native": guard(fs, 80000),
        "limited": guard(48000, 20000),
        "expanded": guard(fs, 20000),
    }
    checks = {
        "native_40k_amplitude_within_1e_minus_5_of_0_1": abs(measurements["native_40k"] - 0.1)
        < 1e-5,
        "filtered_1k_amplitude_within_0_001_of_0_1": abs(measurements["filtered_1k"] - 0.1) < 0.001,
        "proper_filter_suppresses_8k_alias_below_0_001": measurements["filtered_alias_8k"] < 0.001,
        "naive_decimation_produces_8k_alias_above_0_09": measurements["naive_alias_8k"] > 0.09,
        "upsampling_does_not_recover_40k_above_0_001": measurements["upsampled_40k"] < 0.001,
        "native_band_guard_allows_measurement": gates["native"]["outcome"] == "permitted",
        "48k_guard_abstains_about_40k": gates["limited"]["outcome"] == "refused",
        "upsampled_limited_source_guard_still_abstains": gates["expanded"]["outcome"] == "refused",
        "magnitude_only_cannot_distinguish_global_inversion": measurements[
            "inversion_magnitude_difference"
        ]
        < 1e-10,
        "complex_phase_detects_global_inversion": abs(abs(measurements["inversion_phase"]) - np.pi)
        < 1e-10,
    }
    result = dict(
        contract="centaur/simulated-benchmark/v1",
        checks={k: bool(v) for k, v in checks.items()},
        passed=sum(bool(v) for v in checks.values()),
        measurements=measurements,
        gates=gates,
        source_sha256_pcm16_le=hashlib.sha256(pcm.astype("<i2").tobytes()).hexdigest(),
        design=receipt,
        measurement="Oída pyramid full-window Hann magnitude-scaled complex STFT; positive-bin amplitude = 2*abs(coefficient)",
        scope="Synthetic digital DSP only. No physical capture, room validation or perceptual evidence.",
        guard_mapping="Original undetermined frequency claims map to canonical refused outcomes; unsupported digital support is distinct from unknown capture.",
    )
    if not all(checks.values()):
        raise AssertionError(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(run(), indent=2) + "\n")
