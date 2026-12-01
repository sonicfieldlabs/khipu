#!/usr/bin/env python3
"""Isolated four-exercise sandbox regression. No model, provider or human score."""

import argparse
import json
import tempfile
from pathlib import Path

from khipu.benchmark.campaigns import Campaigns, Freeze
from khipu.benchmark.evaluations import Comparison, Evaluations
from khipu.benchmark.packages import Packages
from khipu.benchmark.portable import ExportRequest, ExportSelection
from khipu.operations import now


def verify():
    with tempfile.TemporaryDirectory(prefix="khipu-eval-reproduction-") as temporary:
        root = Path(temporary)
        c = Campaigns(root / "source", {"id": "regression-source", "generation": "isolated"})
        ids = []
        for seed in (0, 7):
            config = {"conditions": ["native", "guided", "instrumented"], "seed": seed}
            p = c.preview(config)
            if not p["runnable"]:
                raise RuntimeError("Local conformance sandbox is not qualified")
            made = c.freeze(
                Freeze(
                    configuration=config, expected=p["sha256"], idempotency_key=f"regression-{seed}"
                )
            )
            ids.append(made["id"])
            c.start(made["id"])
            for worker in c.workers():
                worker.join(60)
                if worker.is_alive():
                    raise RuntimeError("Conformance worker did not settle")
            assert c.detail(made["id"])["status"] == "complete"
        e = Evaluations(c)
        comparison = e.compare(
            Comparison(
                campaign_a=ids[0],
                campaign_b=ids[1],
                condition="native",
                idempotency_key="regression",
            )
        )
        p = Packages(e)
        selection = ExportSelection(comparison_ids=[comparison["id"]])
        preview = p.preview_export(selection)
        saved = p.export(ExportRequest(**selection.model_dump(), expected=preview["sha256"]))
        raw = p.download(saved["id"])
        dest = Packages(
            Evaluations(
                Campaigns(
                    root / "destination", {"id": "regression-import", "generation": "isolated"}
                )
            )
        )
        imported = dest.import_copy(raw, dest.preview_import(raw)["expected"])
        assert dest.download(imported["id"]) == raw
        report = dest.detail(imported["id"])
        assert report["comparisons"][0]["body"] == comparison["body"]
        index = dest.rebuild()
        dest.path("index.sqlite3").unlink()
        assert dest.rebuild() == index
        assert not (root / "destination/benchmark/campaigns").exists()
        outputs = []
        for cid in ids:
            state, _ = c.store.read(cid)
            outputs.append(
                {
                    (
                        t["spec"]["item_id"],
                        t["spec"]["clip_id"],
                        t["spec"]["variant"],
                        t["spec"]["condition"],
                    ): [s["text_sha256"] for s in t["passes"]]
                    for t in state["trials"].values()
                }
            )
        assert outputs[0] == outputs[1]
        return {
            "contract": "khipu/eval-reproduction-check/v1",
            "checked_at": now(),
            "runtime_identity": c.runtime_identity,
            "exercises": 4,
            "campaigns": 2,
            "trials_per_campaign": len(outputs[0]),
            "sealed_passes_per_campaign": sum(len(v) for v in outputs[0].values()),
            "physical_model_calls": 0,
            "provider_spending_usd": 0,
            "package_sha256": preview["sha256"],
            "file_sha256": saved["id"],
            "byte_roundtrip": True,
            "statistics_recomputed": True,
            "scores": "unassessable; regression does not invent human judgments",
            "index_rebuild_sha256": index["sha256"],
            "execution_imported": False,
            "synthetic_text_identical_across_order_seeds": True,
            "neural_variability": "not_measured_no_qualified_live_deployment",
            "quality_eligible": False,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = verify()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
