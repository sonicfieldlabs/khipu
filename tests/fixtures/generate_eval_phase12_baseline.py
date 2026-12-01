import gzip
import json
import tempfile
from pathlib import Path

from test_eval_evaluations import evaluation, review, selected
from test_eval_phase11 import choice, matrix, save_comparison

from khipu.benchmark.data_packages import assemble_dataset
from khipu.benchmark.evaluations import Choice, Reference
from khipu.benchmark.sources import digest
from khipu.benchmark.study_packages import assemble_study

with tempfile.TemporaryDirectory(prefix="khipu-phase13-baseline-") as root:
    s, row, c, d, ds, e, _ = matrix(Path(root))
    request = choice(s, row)
    ref = None
    for arm, cid in s.runs(row["id"])["body"]["campaigns"].items():
        sel = selected(c, cid, "sound_matter")
        plan = e.preview(sel)["plan"]
        if ref is None:
            ref = e.reference_for_dataset(
                ds["id"],
                Reference(
                    item_id="item",
                    author="generated-curator",
                    idempotency_key="baseline-ref",
                    assertions=[
                        dict(
                            id=k,
                            criterion=k,
                            clip_id=plan["spec"]["clip_id"],
                            text="Generated software assertion; no listening claim",
                            basis="synthetic_generator",
                            source="Phase 13 baseline generator",
                        )
                        for k in plan["task"]["rubric"]["criteria"]
                    ],
                ),
            )
        sel.reference_id = ref["id"]
        ev = evaluation(e, sel, key=arm)
        reviews = [
            review(e, ev["id"], reviewer=n, value=4 if arm == "a" else 2)
            for n in ["generated-judge-a", "generated-judge-b"]
        ]
        request.choices.append(
            Choice(evaluation_id=ev["id"], review_ids=[r["id"] for r in reviews])
        )
    cmp = save_comparison(s, request)
    manifest = dict(
        baseline_commit="52a1d8e",
        scope="Generated PCM and fixture grades only; no real listening",
        files={},
    )
    for name, raw in [
        ("dataset", assemble_dataset(e, ds["id"])[0]),
        ("study", assemble_study(s, cmp["id"])[0]),
    ]:
        dest = Path("tests/fixtures") / f"eval-phase12-{name}.json.gz"
        assert not dest.exists()
        dest.write_bytes(gzip.compress(raw, mtime=0))
        manifest["files"][dest.name] = dict(
            raw_sha256=digest(raw), gzip_sha256=digest(dest.read_bytes())
        )
    manifest["comparison"] = cmp
    Path("tests/fixtures/eval-phase12-baseline.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
