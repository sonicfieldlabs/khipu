"""Study containers carry a replayable dataset archive and frozen matrix evidence."""

import base64
import copy
import re

from fastapi import HTTPException

from .data_packages import DataPackages, assemble_dataset, replay_dataset
from .evaluations import require
from .identity import same_workspace
from .imports import MAX_BODY, canonical, parse
from .sources import digest
from .studies import Matrix, Studies

CONTRACT = "khipu/eval-study-package/v1"


def replay_study(raw, reads=None):
    try:
        require(len(raw) <= MAX_BODY, "Study package exceeds 32 MiB")
        package = parse(raw)
        require(
            set(package)
            == {"contract", "workspace", "study_id", "comparison_id", "artifacts", "sha256"}
            and package["contract"] == CONTRACT,
            "Unknown study package envelope",
        )
        require(
            digest(canonical({k: v for k, v in package.items() if k != "sha256"}))
            == package["sha256"],
            "Study package integrity mismatch",
        )
        require(len(package["artifacts"]) == 4, "Study archive needs exactly four source artifacts")
        files = {}
        for entry in package["artifacts"]:
            require(
                set(entry) == {"name", "sha256", "content_base64"} and entry["name"] not in files,
                "Invalid or duplicate study artifact",
            )
            value = base64.b64decode(entry["content_base64"], validate=True)
            require(digest(value) == entry["sha256"], "Study artifact checksum mismatch")
            files[entry["name"]] = value
        require(
            set(files) == {"dataset.json", "study.json", "run.json", "comparison.json"},
            "Unexpected study artifact path",
        )
        nested = replay_dataset(files["dataset.json"], reads, include_context=True)
        evaluator = nested["evaluator"]
        require(
            same_workspace(nested["package"]["workspace"], package["workspace"]),
            "Study archive origin mismatch",
        )
        rows = {}
        for name, kind in (
            ("study", "studies"),
            ("run", "study_runs"),
            ("comparison", "study_comparisons"),
        ):
            row = parse(files[name + ".json"])
            require(
                set(row) == {"id", "workspace", "created_at", "body", "sha256"}
                and isinstance(row["id"], str)
                and re.fullmatch(r"[a-f0-9]{32}", row["id"])
                and same_workspace(row["workspace"], package["workspace"])
                and digest(canonical({k: v for k, v in row.items() if k != "sha256"}))
                == row["sha256"],
                "Study artifact identity or checksum mismatch",
            )
            rows[kind, row["id"]] = row
        require(
            ("studies", package["study_id"]) in rows
            and ("study_comparisons", package["comparison_id"]) in rows,
            "Selected study identities absent",
        )
        evaluator.store.rows.update(rows)
        studies = Studies(evaluator)
        study = studies.read(package["study_id"])
        config = Matrix.model_validate(study["body"]["configuration"])
        require(config.dataset_id == nested["package"]["dataset_id"], "Study dataset mismatch")
        # Reconstruct the preview using each archived qualification, not a probe.
        plans = iter(study["body"]["arms"])
        original = studies.campaigns.preview

        def preview(configuration):
            arm = next(plans)
            require(
                configuration.model_dump() == arm["configuration"],
                "Study arm configuration changed",
            )

            class RecordedExecutor:
                deployment = "khipu-conformance-v1"

                def qualification(self, probe=False):
                    return copy.deepcopy(arm["plan"]["qualification"])

            studies.campaigns.executor = RecordedExecutor()
            studies.campaigns.runtime_identity = arm["plan"]["runtime_identity"]
            studies.campaigns.workspace = arm["plan"]["workspace"]
            return original(configuration)

        studies.campaigns.preview = preview
        require(studies.preview(config)["plan"] == study["body"], "Study matrix does not reproduce")
        result = studies.comparison(package["comparison_id"])
        report = {
            **nested["report"],
            "sha256": package["sha256"],
            "readiness_available": False,
            "study": study,
            "study_comparison": result,
            "comparisons": [],
            "counts": {**nested["report"]["counts"], "studies": 1, "study_comparisons": 1},
            "reproduction": "dataset_bytes_matrix_and_recomputed_study_estimates",
            "quality_eligible": False,
        }
        return dict(package=package, report=report)
    except HTTPException:
        raise
    except (
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        StopIteration,
        OSError,
        RecursionError,
    ):
        raise HTTPException(
            422, "Study package cannot reproduce with its bound sources and policy"
        ) from None


def assemble_study(studies, identifier, origin=None):
    result = studies.comparison(identifier)
    study = studies.read(result["body"]["configuration"]["study_id"])
    run = studies.runs(study["id"])
    raw, _ = assemble_dataset(
        studies.evaluations,
        study["body"]["configuration"]["dataset_id"],
        origin=origin,
        campaign_ids=run["body"]["campaigns"].values(),
        selected_evidence={
            "evaluations": [b["evaluation_id"] for b in result["body"]["evaluation_bindings"]],
            "reviews": [r for b in result["body"]["evaluation_bindings"] for r in b["reviews"]],
        },
    )
    files = dict(
        dataset=raw, study=canonical(study), run=canonical(run), comparison=canonical(result)
    )
    body = dict(
        contract=CONTRACT,
        workspace=origin["workspace"] if origin else studies.campaigns.workspace,
        study_id=study["id"],
        comparison_id=identifier,
        artifacts=[
            dict(name=k + ".json", sha256=digest(v), content_base64=base64.b64encode(v).decode())
            for k, v in sorted(files.items())
        ],
    )
    document = canonical(dict(body, sha256=digest(canonical(body))))
    return document, replay_study(document, studies.datasets.reads)["report"]


class StudyPackages(DataPackages):
    def __init__(self, evaluations, studies):
        super().__init__(evaluations)
        self.studies = studies

    def is_study(self, raw):
        try:
            return parse(raw).get("contract") == CONTRACT
        except (ValueError, AttributeError, RecursionError):
            return False

    def study_export(self, identifier, expected=None):
        raw, report = assemble_study(self.studies, identifier)
        if expected is None:
            return report
        require(report["sha256"] == expected, "Study export changed; preview again")
        return self.save(raw, "local_export", report)

    def preview_import(self, raw):
        if not self.is_study(raw):
            return super().preview_import(raw)
        return dict(
            replay_study(raw, self.evaluations.datasets.reads)["report"], expected=digest(raw)
        )

    def import_copy(self, raw, expected):
        if not self.is_study(raw):
            return super().import_copy(raw, expected)
        require(digest(raw) == expected, "Study import changed; preview again")
        return self.save(
            raw, "imported_copy", replay_study(raw, self.evaluations.datasets.reads)["report"]
        )

    def verified(self, identifier):
        value = self.read(identifier)
        if not self.is_study(value["raw"]):
            return super().verified(identifier)
        result = replay_study(value["raw"], self.evaluations.datasets.reads)
        if value["origin"] == "local_export":
            current, _ = assemble_study(
                self.studies, result["package"]["comparison_id"], origin=result["package"]
            )
            require(current == value["raw"], "Study export sources changed")
        return value, result
