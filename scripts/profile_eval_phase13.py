#!/usr/bin/env python3
"""Generated, isolated HTTP IO measurements. No model or owner calls."""
# ruff: noqa: E402 -- Explicitly bind this checkout before fixture imports.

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

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from test_eval_phase11 import matrix
from test_eval_phase12 import reference, services
from test_eval_phase13 import BASE, router

from khipu.benchmark.datasets import FreezeDataset, Upload
from khipu.benchmark.evaluations import Reference
from khipu.benchmark.preparation import Preparation
from khipu.benchmark.rubrics import rubric
from khipu.benchmark.study_packages import StudyPackages


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    with tempfile.TemporaryDirectory(prefix="khipu-phase13-http-profile-") as folder:
        root = Path(folder)
        _, prep, packages, _ = services(root / "archives")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\0" * (48000 * 12 * 4))
        asset = prep.datasets.upload(
            Upload(
                name="Generated stereo 12 seconds",
                source="profile",
                rights="generated_fixture",
                rights_note="software only",
                content_base64=base64.b64encode(buffer.getvalue()).decode(),
            )
        )
        archives = []
        for n in range(21):
            manifest = dict(
                name=f"Generated archive {n}",
                items=[dict(id="item", exercise="sound_matter", asset_ids=[asset["id"]])],
            )
            ds = prep.datasets.freeze(
                FreezeDataset(**manifest, expected=prep.datasets.preview(manifest)["sha256"])
            )
            archives.append(
                packages.data_export(ds["id"], packages.data_preview(ds["id"])["sha256"])
            )
        criterion = next(iter(rubric("sound_matter")["criteria"]))
        for n in range(64):
            request = reference(ds, f"curator-{n}", f"ref-{n}")
            request["assertions"][0].update(id=criterion, criterion=criterion)
            prep.evaluations.reference_for_dataset(ds["id"], Reference(**request))
        client = router(prep)
        original_read, original_stat = Path.read_bytes, Path.stat

        def measure(name, paths, target=client):
            categories, stats = {}, 0

            def read(path):
                raw = original_read(path)
                category = (
                    "archive_payload"
                    if "/benchmark/packages/" in str(path)
                    else "audio_dependency"
                    if path.suffix == ".wav"
                    else "artifact_metadata"
                    if "/benchmark/evaluation/" in str(path)
                    else "journal_dependency"
                    if path.suffix == ".jsonl"
                    else "policy_or_resource"
                )
                bucket = categories.setdefault(category, dict(calls=0, bytes=0))
                bucket["calls"] += 1
                bucket["bytes"] += len(raw)
                return raw

            def stat(path, *a, **kw):
                nonlocal stats
                stats += 1
                return original_stat(path, *a, **kw)

            started = time.perf_counter()
            with patch.object(Path, "read_bytes", read), patch.object(Path, "stat", stat):
                responses = [target.get(BASE + path) for path in paths]
                assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
            results[name] = dict(
                categories=categories,
                path_stat_calls=stats,
                response_bytes=sum(len(r.content) for r in responses),
                elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            return responses[-1].json()

        for state in ("absent", "rebuilt", "stale", "corrupt"):
            if state == "rebuilt":
                packages.rebuild()
            if state == "stale":
                packages.file(archives[-1]["id"]).write_text("{}")
            if state == "corrupt":
                packages.path("index.sqlite3").write_text("broken index")
            first = measure(f"archives_{state}_page1", ["/packages"])
            measure(
                f"archives_{state}_page2", [f"/packages?offset=20&cohort={first['page']['cohort']}"]
            )
            measure(f"manage_{state}_poll", ["/capacity", "/packages"])
        measure("legacy_full_reference_selector", ["/reference-annotations"])
        measure(
            "filtered_reference_first_page",
            [f"/collections/references?dataset_id={ds['id']}&item_id=item&independent=true"],
        )
        s, row, _, _, _, e, _ = matrix(root / "study")
        study_client = router(Preparation(e, StudyPackages(e, s)))
        measure("study_detail", [f"/studies/{row['id']}"], study_client)
        measure("study_evidence", [f"/studies/{row['id']}/evidence"], study_client)
        report = dict(
            contract="khipu/eval-http-profile/v1",
            results=results,
            fixture=dict(
                archives=21, unique_wav_bytes=len(buffer.getvalue()), references=64, study_arms=2
            ),
            scope="Complete HTTP responses; logical Python reads including repeated dependencies, not physical IO or production throughput. Directory-entry stat operations are not included in Path.stat counts. Generated PCM and conformance only; no model/provider/owner calls.",
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
