#!/usr/bin/env python3
"""Compare bounded collection reads with generated temporary metadata/audio only."""

import argparse
import base64
import io
import json
import sys
import tempfile
import time
import wave
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from khipu.benchmark.campaigns import Campaigns
from khipu.benchmark.collections import Collections
from khipu.benchmark.dataset_evaluations import DatasetEvaluations
from khipu.benchmark.datasets import FreezeDataset, Upload
from khipu.benchmark.studies import Studies
from khipu.benchmark.study_packages import StudyPackages


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="khipu-eval-collection-profile-") as folder:
        c = Campaigns(Path(folder), {"id": "generated-profile", "generation": "one"})
        d = c.datasets
        e = DatasetEvaluations(c)
        s = Studies(e)
        collections = Collections(e, s, StudyPackages(e, s))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\0\0" * 96000)
        rows = [
            d.upload(
                Upload(
                    name=f"Generated metadata {n}",
                    source="capacity fixture",
                    rights="generated_fixture",
                    rights_note="software measurement only",
                    content_base64=base64.b64encode(buffer.getvalue()).decode(),
                )
            )
            for n in range(128)
        ]
        for n in range(64):
            request = dict(
                name=f"Generated dataset {n}",
                items=[dict(id="item", exercise="sound_matter", asset_ids=[rows[n]["id"]])],
            )
            d.freeze(FreezeDataset(**request, expected=d.preview(request)["sha256"]))
        results = {}
        original = Path.read_bytes
        for name, read in (
            ("legacy_full_dataset_list", d.listing),
            (
                "first_pages",
                lambda: (collections.page("audio_assets"), collections.page("datasets")),
            ),
            ("capacity_metadata", collections.capacity),
        ):
            count, total = 0, 0

            def measured(path):
                nonlocal count, total
                value = original(path)
                count += 1
                total += len(value)
                return value

            started = time.perf_counter()
            with patch.object(Path, "read_bytes", measured):
                read()
            results[name] = dict(
                read_calls=count,
                logical_bytes_read=total,
                elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
            )
        report = dict(
            contract="khipu/eval-collection-profile/v1",
            fixture=dict(
                audio_metadata=128, datasets=64, unique_wav_blobs=1, frames=96000, sample_rate=8000
            ),
            results=results,
            scope="Generated fixture; logical Python reads including repeated bytes, not physical disk IO or production throughput; no owner calls or execution",
        )
        assert (
            results["first_pages"]["logical_bytes_read"]
            < results["legacy_full_dataset_list"]["logical_bytes_read"]
        )
        assert results["capacity_metadata"]["logical_bytes_read"] == 0
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
