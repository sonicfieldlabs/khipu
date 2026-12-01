"""Data-only dataset archive replay; receiving workspaces never execute imports."""

import base64
import copy
import io
import re
import wave
from contextvars import ContextVar
from types import SimpleNamespace

from fastapi import HTTPException

from .dataset_evaluations import VERSION, DatasetEvaluations
from .datasets import Datasets, inspect_audio, scoped_read
from .evaluations import Reference, Review, require
from .identity import same_workspace
from .imports import MAX_BODY, MAX_DECODED, canonical, parse
from .packages import Packages
from .portable import MemoryArtifacts, journal, resources, validate_campaign
from .retrospective import Mapping
from .sources import digest

CONTRACT = "khipu/eval-dataset-package/v1"
KINDS = ("audio_assets", "datasets", "observations", "references", "evaluations", "reviews")


def dataset_resources():
    return {
        n: v
        for n, v in resources().items()
        if not n.endswith(".wav") and n not in {"corpus.json", "references.json"}
    }


class ArchivedDatasets(Datasets):
    def __init__(self, memory, blobs, workspace, reads):
        self.store, self.blobs, self.workspace, self.reads = memory, blobs, workspace, reads
        self.root = None
        self._scope = ContextVar("archived_dataset_read", default=None)

    @scoped_read
    def asset(self, identifier):
        row = self.metadata(identifier)
        body = row["body"]
        self.permitted(body["record_ids"])
        raw = self.blobs.get(body["sha256"], b"")
        require(
            all(body[k] == v for k, v in inspect_audio(raw).items()),
            "Audio metadata or checksum mismatch",
        )
        require(body["contract"] == "khipu/eval-audio/v1", "Unknown audio contract")
        transform = body["transform"]
        if transform["kind"] == "identity":
            require(not body["parents"], "Identity audio cannot have parents")
        else:
            require(
                transform["kind"] == "pcm16_frame_crop_v1" and len(body["parents"]) == 1,
                "Unsupported audio transform",
            )
            parent = self.metadata(body["parents"][0])
            require(
                parent["body"]["transform"]["kind"] == "identity" and not parent["body"]["parents"],
                "Unsupported crop lineage",
            )
            _, original = self.asset(parent["id"])
            require(digest(original) == transform["source_sha256"], "Crop source mismatch")
            output = io.BytesIO()
            with wave.open(io.BytesIO(original)) as source, wave.open(output, "wb") as target:
                require(
                    0 <= transform["start_frame"] < transform["end_frame"] <= source.getnframes(),
                    "Invalid crop frames",
                )
                target.setparams(source.getparams())
                source.setpos(transform["start_frame"])
                target.writeframes(
                    source.readframes(transform["end_frame"] - transform["start_frame"])
                )
            require(output.getvalue() == raw, "Crop bytes do not reproduce")
        return row, raw


class ArchivedObservations:
    def __init__(self, datasets):
        self.datasets = datasets

    def read(self, identifier):
        row = self.datasets.store.read("observations", identifier)
        body = row["body"]
        mapping = Mapping.model_validate(body["mapping"])
        require(
            body["contract"] == "khipu/eval-retrospective-source/v1"
            and body["evidence_class"] == "observational"
            and body["controlled"] is False
            and body["quality_eligible"] is False
            and body["input_equivalence"] == "user_declared_not_verified"
            and body["context_scope"] == "receipt_level_not_verified_response_delivery",
            "Retrospective status cannot be promoted",
        )
        dataset = self.datasets.read(mapping.dataset_id)
        require(
            dataset["sha256"] == body["dataset_sha256"], "Retrospective dataset binding changed"
        )
        audio = self.datasets.input(mapping.dataset_id, mapping.item_id, mapping.clip_id)
        require(
            audio["sha256"] == body["input_sha256"]
            and digest(body["response"]["text"].encode()) == body["response"]["sha256"]
            and body["response"]["path"] == mapping.response_path
            and body["source"]["key"] == mapping.receipt_key
            and body["source"]["sha256"] == mapping.receipt_sha256,
            "Retrospective response or input binding changed",
        )
        require(
            len(body["record_ids"]) <= 5000 and len(body["routing_decision_ids"]) <= 5000,
            "Too many owner dependencies",
        )
        self.datasets.permitted(body["record_ids"])
        ids = body["routing_decision_ids"]
        if ids:
            try:
                with self.datasets.reads.budget(20):
                    proof = self.datasets.reads.routing_disclosed(ids)
                require(
                    all(proof.get(i) is True for i in ids), "Archived owner context is withheld"
                )
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(403, "Archived owner context is unavailable") from None
        return row


def replay_dataset(raw, reads=None, *, include_context=False):
    try:
        return _replay(raw, reads, include_context)
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, StopIteration, OSError, RecursionError, wave.Error):
        raise HTTPException(
            422, "Invalid dataset package: check bytes, identities and supported versions"
        ) from None


def _replay(raw, reads, include_context=False):
    require(len(raw) <= MAX_BODY, "Dataset package exceeds 32 MiB")
    package = parse(raw)
    require(
        set(package) == {"contract", "workspace", "dataset_id", "artifacts", "sha256"},
        "Invalid dataset package envelope",
    )
    require(
        package["contract"] == CONTRACT
        and digest(canonical({k: v for k, v in package.items() if k != "sha256"}))
        == package["sha256"],
        "Dataset package digest mismatch",
    )
    require(len(package["artifacts"]) <= 1000, "Too many dataset package artifacts")
    required_resources = dataset_resources()
    rows, blobs, campaigns, names, size = {}, {}, {}, set(), 0
    for artifact in package["artifacts"]:
        require(set(artifact) == {"name", "sha256", "content_base64"}, "Invalid artifact envelope")
        name = artifact["name"]
        require(name not in names, "Duplicate artifact")
        names.add(name)
        content = base64.b64decode(artifact["content_base64"], validate=True)
        size += len(content)
        require(
            size <= MAX_DECODED and digest(content) == artifact["sha256"],
            "Artifact size or checksum mismatch",
        )
        if name.startswith("resources/"):
            require(
                content == required_resources.get(name.removeprefix("resources/")),
                "Unsupported resource or installed version differs",
            )
        elif re.fullmatch(r"audio/[a-f0-9]{64}\.wav", name):
            require(digest(content) == name[6:-4], "Audio name/hash mismatch")
            blobs[name[6:-4]] = content
        elif re.fullmatch(r"campaigns/[a-f0-9]{32}\.jsonl", name):
            campaigns[name[10:-6]] = journal(content, name[10:-6])
        else:
            match = re.fullmatch(
                r"(audio_assets|datasets|observations|references|evaluations|reviews)/([a-f0-9]{32})\.json",
                name,
            )
            require(match and len(content) <= 2 * 1024 * 1024, "Unsupported artifact path or size")
            kind, identifier = match.groups()
            row = parse(content)
            require(
                set(row) == {"id", "workspace", "created_at", "body", "sha256"}
                and row["id"] == identifier
                and same_workspace(row["workspace"], package["workspace"])
                and digest(canonical({k: v for k, v in row.items() if k != "sha256"}))
                == row["sha256"],
                "Artifact origin/integrity mismatch",
            )
            rows[kind, identifier] = row
    require(
        {"resources/" + n for n in required_resources} <= names,
        "Required recipe/schema/license resources absent",
    )
    memory = MemoryArtifacts(rows)
    datasets = ArchivedDatasets(memory, blobs, package["workspace"], reads)
    dataset = datasets.read(package["dataset_id"])
    require(
        {i for k, i in rows if k == "datasets"} == {dataset["id"]}, "Dataset membership mismatch"
    )
    used_assets = set(dataset["body"]["asset_hashes"])
    for aid in list(used_assets):
        used_assets.update(memory.read("audio_assets", aid)["body"]["parents"])
    require({i for k, i in rows if k == "audio_assets"} == used_assets, "Unselected audio asset")
    require(
        set(blobs) == {memory.read("audio_assets", i)["body"]["sha256"] for i in used_assets},
        "Unselected audio bytes",
    )
    for state, _ in campaigns.values():
        require(
            state["plan"]["configuration"]["suite"] == "dataset-" + dataset["id"]
            and same_workspace(state["plan"]["workspace"], package["workspace"]),
            "Campaign dataset/origin mismatch",
        )
        validate_campaign(state, state["plan"]["workspace"], datasets=datasets)
    from .campaigns import Campaigns

    cs = Campaigns(None, package["workspace"])
    cs.datasets = datasets
    cs.store = SimpleNamespace(root=None, read=lambda cid: copy.deepcopy(campaigns[cid]))
    evaluator = DatasetEvaluations(cs, ArchivedObservations(datasets))
    evaluator.store = memory
    for kind in KINDS[2:]:
        pending = [(i, r) for (k, i), r in rows.items() if k == kind]
        # Parents must be checked first. A dependency cycle never makes progress.
        checked = set()
        while pending:
            ready = [(i, r) for i, r in pending if set(r["body"].get("parents", [])) <= checked]
            require(ready, "Missing or cyclic artifact lineage")
            for identifier, row in ready:
                memory.target = identifier
                b = row["body"]
                if kind == "observations":
                    evaluator.retrospective.read(identifier)
                elif kind == "references":
                    require(
                        b.get("dataset_id") == dataset["id"], "Reference belongs to another dataset"
                    )
                    evaluator.reference_for_dataset(
                        dataset["id"],
                        Reference.model_validate(
                            {
                                **{
                                    k: b[k]
                                    for k in Reference.model_fields
                                    if k != "idempotency_key"
                                },
                                "idempotency_key": "replay",
                            }
                        ),
                    )
                elif kind == "evaluations":
                    require(
                        b.get("dataset_id") == dataset["id"] and b.get("evaluator") == VERSION,
                        "Unsupported dataset evaluation",
                    )
                    evaluator.read(identifier)
                else:
                    require(("evaluations", b["evaluation_id"]) in rows, "Review evaluation absent")
                    evaluator.review(
                        Review.model_validate(
                            {
                                **{k: b[k] for k in Review.model_fields if k != "idempotency_key"},
                                "idempotency_key": "replay",
                            }
                        )
                    )
                checked.add(identifier)
                pending.remove((identifier, row))
    require(
        {i for k, i in rows if k == "observations"}
        == {
            r["body"]["selection"]["observation_id"]
            for (k, _), r in rows.items()
            if k == "evaluations" and "observation_id" in r["body"]["selection"]
        },
        "Unselected retrospective source",
    )
    report = {
        "sha256": package["sha256"],
        "source_workspace": package["workspace"],
        "campaigns": len(campaigns),
        "counts": {k: sum(x == k for x, _ in rows) for k in KINDS},
        "artifacts": len(names),
        "decoded_bytes": size,
        "reproduction": "exact_dataset_bytes_and_recomputed_review_results",
        "inference_rerun": False,
        "quality_eligible": False,
        "origin_assurance": "Checksums prove consistency, not authenticity; retrospective mapping remains user declared",
        "readiness_available": False,
        "comparisons": [],
        "campaign_details": [s for s, _ in campaigns.values()],
        "reviews": [r for (k, _), r in rows.items() if k == "reviews"],
        "dataset": dataset,
    }
    return {
        "package": package,
        "report": report,
        **({"evaluator": evaluator} if include_context else {}),
    }


def assemble_dataset(
    evaluations, dataset_id, origin=None, campaign_ids=(), *, selected_evidence=None
):
    dataset = evaluations.datasets.read(dataset_id)
    rows = {("datasets", dataset_id): dataset}
    campaigns = {}
    for cid in campaign_ids:
        state, _ = evaluations.campaigns.store.read(cid)
        evaluations.campaigns.check_workspace(state)
        require(
            state["plan"]["configuration"]["suite"] == "dataset-" + dataset_id,
            "Export campaign belongs to another dataset",
        )
        campaigns[cid] = evaluations.campaigns.store.path(cid, "events.jsonl").read_bytes()
    for aid in dataset["body"]["asset_hashes"]:
        row, _ = evaluations.datasets.asset(aid)
        rows["audio_assets", aid] = row
        for parent in row["body"]["parents"]:
            rows["audio_assets", parent] = evaluations.datasets.asset(parent)[0]
    if selected_evidence is None:
        for kind in ("references", "evaluations"):
            values, unavailable = evaluations.store.list(kind)
            require(
                not unavailable,
                "Unverifiable evaluator artifacts; restore sources before dataset export",
            )
            for row in values:
                if row["body"].get("dataset_id") == dataset_id:
                    if kind == "evaluations":
                        evaluations.read(row["id"])
                    rows[kind, row["id"]] = row
                    if kind == "evaluations":
                        selection = row["body"]["selection"]
                        if "observation_id" in selection:
                            oid = selection["observation_id"]
                            rows["observations", oid] = evaluations.retrospective.read(oid)
                        else:
                            cid = selection["campaign_id"]
                            campaigns[cid] = evaluations.campaigns.store.path(
                                cid, "events.jsonl"
                            ).read_bytes()
        reviews, unavailable = evaluations.store.list("reviews")
        require(not unavailable, "Unverifiable review artifacts; restore sources before export")
        for row in reviews:
            if ("evaluations", row["body"]["evaluation_id"]) in rows:
                rows["reviews", row["id"]] = row
    else:
        # Study exports bind only the comparison's selected evidence and lineage.
        # Later/unrelated judgments cannot silently expand a private archive.
        pending = [("evaluations", identifier) for identifier in selected_evidence["evaluations"]]
        pending += [("reviews", identifier) for identifier in selected_evidence["reviews"]]
        while pending:
            kind, identifier = pending.pop()
            if (kind, identifier) in rows:
                continue
            require(len(rows) < 1000, "Selected evidence lineage exceeds archive bound")
            row = evaluations.store.read(kind, identifier)
            rows[kind, identifier] = row
            if kind == "evaluations":
                evaluations.read(identifier)
                require(
                    row["body"].get("dataset_id") == dataset_id,
                    "Selected evidence dataset mismatch",
                )
                selection = row["body"]["selection"]
                require(
                    selection.get("campaign_id") in campaigns, "Selected study campaign mismatch"
                )
                if selection.get("reference_id"):
                    pending.append(("references", selection["reference_id"]))
            else:
                pending.extend((kind, parent) for parent in row["body"]["parents"])
                if kind == "reviews":
                    require(
                        row["body"]["evaluation_id"] in selected_evidence["evaluations"],
                        "Selected review mismatch",
                    )
    files = {f"{k}/{i}.json": canonical(row) for (k, i), row in rows.items()}
    files.update({f"campaigns/{i}.jsonl": raw for i, raw in campaigns.items()})
    files.update({"resources/" + n: v for n, v in dataset_resources().items()})
    for (kind, identifier), row in rows.items():
        if kind == "audio_assets":
            files["audio/" + row["body"]["sha256"] + ".wav"] = evaluations.datasets.asset(
                identifier
            )[1]
    require(
        sum(map(len, files.values())) <= MAX_DECODED,
        "Dataset export exceeds 24 MiB decoded limit; prepare a smaller dataset",
    )
    body = {
        "contract": CONTRACT,
        "workspace": origin["workspace"] if origin else evaluations.campaigns.workspace,
        "dataset_id": dataset_id,
        "artifacts": [
            {"name": n, "sha256": digest(v), "content_base64": base64.b64encode(v).decode()}
            for n, v in sorted(files.items())
        ],
    }
    raw = canonical(dict(body, sha256=digest(canonical(body))))
    return raw, replay_dataset(raw, evaluations.datasets.reads)["report"]


class DataPackages(Packages):
    def preview_export(self, selection):
        self.builtin_only(selection)
        return super().preview_export(selection)

    def export(self, request):
        self.builtin_only(request)
        return super().export(request)

    def builtin_only(self, selection):
        for cid in selection.campaign_ids:
            state, _ = self.evaluations.campaigns.store.read(cid)
            require(
                state["plan"]["configuration"]["suite"] == "builtin",
                "Export workspace datasets from the Datasets tab",
            )

    def data_preview(self, dataset_id):
        return assemble_dataset(self.evaluations, dataset_id)[1]

    def data_export(self, dataset_id, expected):
        raw, report = assemble_dataset(self.evaluations, dataset_id)
        require(report["sha256"] == expected, "Dataset export changed; preview again")
        return self.save(raw, "local_export", report)

    def is_data(self, raw):
        try:
            return parse(raw).get("contract") == CONTRACT
        except (ValueError, AttributeError, RecursionError):
            return False

    def preview_import(self, raw):
        if not self.is_data(raw):
            return super().preview_import(raw)
        return dict(
            replay_dataset(raw, self.evaluations.datasets.reads)["report"], expected=digest(raw)
        )

    def import_copy(self, raw, expected):
        if not self.is_data(raw):
            return super().import_copy(raw, expected)
        require(digest(raw) == expected, "Import bytes changed; preview again")
        return self.save(
            raw, "imported_copy", replay_dataset(raw, self.evaluations.datasets.reads)["report"]
        )

    def verified(self, identifier):
        value = self.read(identifier)
        if not self.is_data(value["raw"]):
            return super().verified(identifier)
        result = replay_dataset(value["raw"], self.evaluations.datasets.reads)
        if value["origin"] == "local_export":
            verify_snapshot_sources(self.evaluations, result["package"])
        return value, result


def verify_snapshot_sources(evaluations, package):
    """Validate precisely the retained membership, never discover later curation.

    Replay has already established the dependency closure and safe artifact names.
    Current readers still enforce owner permission and immutable source identity.
    """
    blobs = {}
    for artifact in package["artifacts"]:
        name = artifact["name"]
        kind, filename = name.split("/", 1)
        if kind == "audio":
            continue
        if kind == "resources":
            current = dataset_resources()[filename]
        elif kind == "campaigns":
            identifier = filename.removesuffix(".jsonl")
            state, _ = evaluations.campaigns.store.read(identifier)
            evaluations.campaigns.check_workspace(state)
            current = evaluations.campaigns.store.path(identifier, "events.jsonl").read_bytes()
        else:
            identifier = filename.removesuffix(".json")
            if kind == "audio_assets":
                row, raw = evaluations.datasets.asset(identifier)
                blobs[row["body"]["sha256"]] = raw
            elif kind == "datasets":
                row = evaluations.datasets.read(identifier)
            elif kind == "evaluations":
                row = evaluations.read(identifier)
            elif kind == "observations":
                row = evaluations.retrospective.read(identifier)
            else:
                row = evaluations.store.read(kind, identifier)
            current = canonical(row)
        require(digest(current) == artifact["sha256"], "Dataset export bound source changed")
    for artifact in package["artifacts"]:
        if artifact["name"].startswith("audio/"):
            sha = artifact["name"][6:-4]
            require(
                sha in blobs and digest(blobs[sha]) == artifact["sha256"],
                "Dataset export bound audio changed",
            )
