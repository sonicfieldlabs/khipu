"""Previewed batch preparation and explicit provisioning from data-only archives."""

import base64
import copy
import fcntl
import logging

from pydantic import Field

from .data_packages import ArchivedDatasets, replay_dataset
from .datasets import Crop, FreezeDataset, Upload
from .evaluations import Reference, Strict, require
from .identity import workspace_id
from .imports import canonical
from .sources import digest

LOGGER = logging.getLogger(__name__)

AUDIO_WIRE_LIMIT = 33 * 1024 * 1024
AUDIO_ENCODED_LIMIT = 32 * 1024 * 1024 + 16


class AudioBatch(Strict):
    files: list[Upload] = Field(min_length=1, max_length=8)
    expected: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class ReferenceBatch(Strict):
    dataset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    references: list[Reference] = Field(min_length=1, max_length=32)
    expected: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Provision(Strict):
    package_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    name: str = Field(min_length=1, max_length=160)
    rights_attestation: bool
    expected: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class StagedStore:
    def __init__(self, target):
        self.target, self.rows = target, {}
        self.workspace = target.workspace

    def read(self, kind, identifier):
        return (
            copy.deepcopy(self.rows[kind, identifier])
            if (kind, identifier) in self.rows
            else self.target.read(kind, identifier)
        )

    def save(self, kind, body, key):
        identifier = digest(canonical([workspace_id(self.workspace), kind, key]))[:32]
        if (kind, identifier) in self.rows:
            prior = self.rows[kind, identifier]
            require(prior["body"] == body, "Duplicate batch key has different content")
            return prior
        if self.target.path(kind, identifier).exists():
            prior = self.target.read(kind, identifier)
            require(prior["body"] == body, "Idempotency key already has different content")
        else:
            prior = dict(id=identifier, workspace=self.workspace, created_at="preview", body=body)
            prior["sha256"] = digest(canonical(prior))
        self.rows[kind, identifier] = prior
        return prior


class StagedDatasets(ArchivedDatasets):
    def __init__(self, target):
        super().__init__(StagedStore(target.store), {}, target.workspace, target.reads)
        self.target = target

    def publish(self, raw, body):
        # Preview lives entirely in memory; only the eventual owner save writes an intent.
        self.save_blob(raw)
        return self.store.save("audio_assets", body, digest(canonical(body)))

    def save_blob(self, raw):
        self.blobs[digest(raw)] = raw

    def asset(self, identifier):
        if ("audio_assets", identifier) not in self.store.rows:
            row, raw = self.target.asset(identifier)
            self.blobs[row["body"]["sha256"]] = raw
            self.store.rows["audio_assets", identifier] = row
        return super().asset(identifier)


def preview(body):
    return dict(plan=body, sha256=digest(canonical(body)))


class Preparation:
    def __init__(self, evaluations, packages):
        self.evaluations, self.datasets, self.packages = evaluations, evaluations.datasets, packages

    def quota(self, staged):
        counts = {}
        for (kind, identifier), row in staged.store.rows.items():
            require(
                len(canonical(row)) + 64 <= 2 * 1024 * 1024, "Batch exceeds artifact size capacity"
            )
            if not self.datasets.store.path(kind, identifier).exists():
                counts[kind] = counts.get(kind, 0) + 1
        intents = {
            digest(
                canonical(
                    [
                        workspace_id(self.datasets.workspace),
                        "audio_publications",
                        digest(canonical(row["body"])),
                    ]
                )
            )[:32]
            for (kind, _), row in staged.store.rows.items()
            if kind == "audio_assets"
        }
        new_intents = sum(
            not self.datasets.store.path("audio_publications", identifier).exists()
            for identifier in intents
        )
        if new_intents:
            counts["audio_publications"] = new_intents
        for kind, extra in counts.items():
            require(
                sum(1 for _ in self.datasets.store.path(kind).glob("*.json")) + extra <= 2000,
                "Batch exceeds artifact capacity; use another workspace",
            )
        paths = self.datasets.store.path("audio_assets")
        existing = sum(p.stat().st_size for p in paths.glob("*.wav") if not p.is_symlink())
        extra = sum(
            len(raw)
            for sha, raw in staged.blobs.items()
            if not self.datasets.blob_path(sha).exists()
        )
        require(existing + extra <= 256 * 1024 * 1024, "Batch exceeds workspace audio capacity")
        return dict(new_audio_bytes=extra, new_artifacts=counts)

    def audio_preview(self, request):
        stage = StagedDatasets(self.datasets)
        require(
            sum(len(f.content_base64) for f in request.files) <= AUDIO_ENCODED_LIMIT,
            "Batch exceeds encoded limit",
        )
        rows = [stage.upload(f) for f in request.files]
        require(
            sum(len(base64.b64decode(f.content_base64, validate=True)) for f in request.files)
            <= 24 * 1024 * 1024,
            "Batch exceeds 24 MiB decoded limit",
        )
        return preview(
            dict(
                workspace=self.datasets.workspace,
                assets=[dict(id=r["id"], body=r["body"]) for r in rows],
                **self.quota(stage),
            )
        )

    def audio_save(self, request):
        p = self.audio_preview(request)
        require(request.expected == p["sha256"], "Audio batch changed; preview again")
        return self.commit_sequence(
            request.files,
            self.datasets.upload,
            lambda i: self.datasets.asset(p["plan"]["assets"][i]["id"])[0],
        )

    def reference_preview(self, request):
        dataset = self.datasets.read(request.dataset_id)
        writer = copy.copy(self.evaluations)
        writer.store = StagedStore(self.datasets.store)
        for request_row in request.references:
            for parent in request_row.parents:
                self.evaluations.store.read("references", parent)
        rows = [writer.reference_for_dataset(request.dataset_id, r) for r in request.references]
        new = sum(not self.datasets.store.path("references", r["id"]).exists() for r in rows)
        require(
            sum(1 for _ in self.datasets.store.path("references").glob("*.json")) + new <= 2000,
            "Reference batch exceeds artifact capacity",
        )
        require(len({r["id"] for r in rows}) == len(rows), "Duplicate reference batch keys")
        return preview(
            dict(
                workspace=self.datasets.workspace,
                dataset_id=dataset["id"],
                dataset_sha256=dataset["sha256"],
                references=[dict(id=r["id"], body=r["body"]) for r in rows],
            )
        )

    def reference_save(self, request):
        p = self.reference_preview(request)
        require(request.expected == p["sha256"], "Reference batch changed; preview again")
        return self.commit_sequence(
            request.references,
            lambda r: self.evaluations.reference_for_dataset(request.dataset_id, r),
            lambda i: self.evaluations.store.read("references", p["plan"]["references"][i]["id"]),
        )

    @staticmethod
    def commit_sequence(values, save, retained):
        # Every row was validated before this loop. Individual writes are atomic
        # and idempotent; a quota/I/O failure can leave an explicitly reported prefix.
        rows = []
        for index, value in enumerate(values):
            try:
                rows.append(save(value))
            except Exception:
                try:
                    rows.append(retained(index))
                except Exception as exc:
                    LOGGER.debug("benchmark: a retained row is unread (%s)", type(exc).__name__)
                return dict(
                    status="complete" if len(rows) == len(values) else "partial",
                    rows=rows,
                    remaining=len(values) - len(rows),
                    note="Some rows were retained. Preview the same batch again to resume idempotently; no rollback or deletion was attempted.",
                )
        return dict(status="complete", rows=rows, remaining=0)

    def source(self, identifier):
        value, verified = self.packages.verified(identifier)
        package = verified["package"]
        if self.packages.is_study(value["raw"]):
            nested = next(a for a in package["artifacts"] if a["name"] == "dataset.json")
            raw = base64.b64decode(nested["content_base64"], validate=True)
        else:
            require(self.packages.is_data(value["raw"]), "Provision a dataset or study archive")
            raw = value["raw"]
        decoded = replay_dataset(raw, self.datasets.reads, include_context=True)
        source = decoded["evaluator"].datasets
        dataset = source.read(decoded["package"]["dataset_id"])
        return source, dataset, value

    def provision_plan(self, request):
        require(
            request.rights_attestation,
            "Confirm permission to copy this audio into the current workspace",
        )
        source, dataset, archive = self.source(request.package_id)
        stage = StagedDatasets(self.datasets)
        mapping, operations = {}, []
        members = list(dataset["body"]["asset_hashes"])
        parents = [p for i in members for p in source.asset(i)[0]["body"]["parents"]]
        for identifier in dict.fromkeys(parents + members):
            row, raw = source.asset(identifier)
            b = row["body"]
            require(
                not b["record_ids"],
                "Owner-linked audio must be provisioned through its original owner; archive copying cannot strip permission bindings",
            )
            if b["parents"]:
                v = Crop(
                    asset_id=mapping[b["parents"][0]],
                    start_frame=b["transform"]["start_frame"],
                    end_frame=b["transform"]["end_frame"],
                )
                made = stage.crop(v)
                operations.append(("crop", v))
            else:
                v = Upload(
                    **{k: b[k] for k in ("name", "source", "rights", "rights_note", "record_ids")},
                    content_base64=base64.b64encode(raw).decode(),
                )
                made = stage.upload(v)
                operations.append(("upload", v))
            require(made["body"]["sha256"] == b["sha256"], "Provisioned audio differs")
            mapping[identifier] = made["id"]
        manifest = dict(
            name=request.name,
            description=dataset["body"]["description"],
            items=[
                {**i, "asset_ids": [mapping[a] for a in i["asset_ids"]]}
                for i in dataset["body"]["items"]
            ],
        )
        checked = stage.preview(manifest)["plan"]
        body = dict(
            contract="khipu/eval-provision/v1",
            target_workspace=self.datasets.workspace,
            source_package_id=request.package_id,
            source_workspace=dataset["workspace"],
            source_dataset_id=dataset["id"],
            source_dataset_sha256=dataset["sha256"],
            asset_mapping=mapping,
            manifest=manifest,
            recipe_sha256=checked["recipe_sha256"],
            rights_attestation=True,
            copied_judgments=False,
            execution_started=False,
        )
        # Capacity is advisory, excluded from the review digest so a successful
        # idempotent retry is not invalidated merely by its own completed uploads.
        dataset_preview = stage.preview(manifest)
        staged_dataset = stage.freeze(FreezeDataset(**manifest, expected=dataset_preview["sha256"]))
        stage.store.save(
            "provisions",
            {
                **body,
                "dataset_id": staged_dataset["id"],
                "dataset_sha256": staged_dataset["sha256"],
            },
            preview(body)["sha256"],
        )
        capacity = self.quota(stage)
        return preview(body) | {"capacity": capacity}, operations

    def provision_preview(self, request):
        return self.provision_plan(request)[0]

    def provision(self, request):
        require(request.expected is not None, "Preview provisioning first")
        parent = self.datasets.store.path("provisions")
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lockpath = parent / "provision.lock"
        require(not lockpath.is_symlink(), "Provision lock cannot alias another path")
        with lockpath.open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p, operations = self.provision_plan(request)
            require(request.expected == p["sha256"], "Provision changed; preview again")
            completed = []
            dataset = receipt = None
            steps = [
                dict(kind="audio_assets", id=identifier)
                for identifier in p["plan"]["asset_mapping"].values()
            ]
            receipt_id = digest(
                canonical([workspace_id(self.datasets.workspace), "provisions", p["sha256"]])
            )[:32]
            try:
                for method, value in operations:
                    made = getattr(self.datasets, method)(value)
                    completed.append(dict(kind="audio_assets", id=made["id"]))
                manifest = p["plan"]["manifest"]
                dataset = self.datasets.freeze(
                    FreezeDataset(**manifest, expected=self.datasets.preview(manifest)["sha256"])
                )
                receipt = self.datasets.store.save(
                    "provisions",
                    {**p["plan"], "dataset_id": dataset["id"], "dataset_sha256": dataset["sha256"]},
                    p["sha256"],
                )
            except Exception:
                # An exception can occur after an atomic write. Re-read exact IDs
                # so retained progress is truthful even when the response was lost.
                completed = []
                for step in steps:
                    try:
                        self.datasets.asset(step["id"])
                        completed.append(step)
                    except Exception as exc:
                        LOGGER.debug(
                            "benchmark: a prepared asset is unread (%s)", type(exc).__name__
                        )
                if len(completed) == len(steps):
                    try:
                        frozen = self.datasets.preview(p["plan"]["manifest"])
                        identifier = digest(
                            canonical(
                                [
                                    workspace_id(self.datasets.workspace),
                                    "datasets",
                                    frozen["sha256"],
                                ]
                            )
                        )[:32]
                        dataset = self.datasets.read(identifier)
                    except Exception:
                        dataset = None
                try:
                    receipt = self.datasets.store.read("provisions", receipt_id)
                except Exception:
                    receipt = None
                if dataset is None or receipt is None:
                    return dict(
                        status="partial",
                        dataset=dataset,
                        receipt=receipt,
                        completed=completed,
                        remaining=len(steps)
                        - len(completed)
                        + int(dataset is None)
                        + int(receipt is None),
                        expected=p["sha256"],
                        execution_started=False,
                        note="Retained steps were rechecked. Preview the same request to resume; no rollback was attempted.",
                    )
        return dict(status="complete", dataset=dataset, receipt=receipt, execution_started=False)
