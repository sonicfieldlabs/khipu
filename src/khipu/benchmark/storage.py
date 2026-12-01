"""Report-first Eval audio reconciliation. No source or orphan deletion."""

import fcntl
import io
import os
import wave
from contextlib import contextmanager

from pydantic import Field

from .evaluations import Strict, require
from .imports import canonical
from .sources import digest


class RepairPublications(Strict):
    publication_ids: list[str] = Field(min_length=1, max_length=20)
    expected: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def publication_lock(datasets):
    root = datasets.store.path("audio_publications")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / "publication.lock"
    require(not path.is_symlink(), "Publication lock cannot be a symlink")
    with path.open("ab") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def publish(datasets, raw, body):
    with publication_lock(datasets):
        return publish_locked(datasets, raw, body)


def publish_locked(datasets, raw, body):
    datasets.permitted(body["record_ids"])
    # Immutable intent is durable before any WAV can consume quota. Retries use
    # the same key; completed intents remain provenance, never cleanup targets.
    datasets.store.save(
        "audio_publications",
        {"contract": "khipu/audio-publication/v1", "metadata": body},
        digest(canonical(body)),
    )
    datasets.save_blob(raw)
    datasets.permitted(body["record_ids"])
    return datasets.store.save("audio_assets", body, digest(canonical(body)))


def report(datasets):
    assets, failures = datasets.store.scan("audio_assets")
    intents, intent_failures = datasets.store.scan("audio_publications")
    record_ids = sorted(
        {identifier for row in assets for identifier in row["body"]["record_ids"]}
        | {identifier for row in intents for identifier in row["body"]["metadata"]["record_ids"]}
    )
    require(len(record_ids) <= 2000, "Storage report exceeds source authority bound")
    datasets.permitted(record_ids)
    references = {}
    for row in assets:
        sha = row["body"].get("sha256")
        references.setdefault(sha, []).append(row["id"])
    root = datasets.store.path("audio_assets")
    paths = sorted(root.glob("*.wav")) if root.exists() else []
    require(len(paths) <= 10000, "Audio directory exceeds report bound")
    blobs = []
    for path in paths:
        require(not path.is_symlink(), "Audio report refuses aliased files")
        blobs.append(
            {
                "sha256": path.stem,
                "bytes": path.stat().st_size,
                "asset_ids": references.get(path.stem, []),
                "state": "referenced"
                if path.stem in references
                else "unreferenced_candidate"
                if not failures
                else "reachability_unknown",
                "cleanup_eligible": False,
            }
        )
    states = []
    for row in intents:
        body = row["body"]["metadata"]
        matched = [a for a in assets if a["body"] == body]
        path = datasets.blob_path(body["sha256"])
        states.append(
            {
                "id": row["id"],
                "intent_sha256": row["sha256"],
                "blob_sha256": body["sha256"],
                "state": "complete"
                if matched
                else "metadata_pending"
                if path.is_file()
                else "bytes_pending",
                "asset_ids": [a["id"] for a in matched],
            }
        )
    used = sum(b["bytes"] for b in blobs)
    plan = {
        "workspace": datasets.workspace,
        "blobs": blobs,
        "publications": states,
        "unverified_artifacts": len(failures) + len(intent_failures),
        "audio_quota": {
            "bytes": used,
            "limit_bytes": 256 * 1024 * 1024,
            "warning_bytes": 204 * 1024 * 1024,
            "state": "warning" if used >= 204 * 1024 * 1024 else "within_limit",
        },
        "policy": "Retain originals, referenced/shared blobs, publication intents and unknown orphans. Repair metadata only after an exact preview. No audio deletion.",
        "audio_integrity": "not_checked",
        "cross_store_atomic": False,
    }
    datasets.permitted(record_ids)
    return {"contract": "khipu/storage-report/v1", "plan": plan, "sha256": digest(canonical(plan))}


def validated_pending(datasets, identifiers):
    from .datasets import Upload, inspect_audio

    require(len(set(identifiers)) == len(identifiers), "Duplicate publication selection")
    rows = []
    for identifier in sorted(identifiers):
        intent = datasets.store.read("audio_publications", identifier)
        body = intent["body"]["metadata"]
        raw = datasets.blob(body["sha256"])
        require(
            all(body.get(k) == v for k, v in inspect_audio(raw).items()),
            "Publication audio differs from intent",
        )
        Upload.model_validate(
            {
                **{k: body[k] for k in ("name", "source", "rights", "rights_note", "record_ids")},
                "content_base64": "",
            }
        )
        datasets.permitted(body["record_ids"])
        if body["parents"]:
            require(
                len(body["parents"]) == 1 and body["transform"]["kind"] == "pcm16_frame_crop_v1",
                "Unsupported publication lineage",
            )
            parent, original = datasets.asset(body["parents"][0])
            transform = body["transform"]
            require(
                not parent["body"]["parents"] and digest(original) == transform["source_sha256"],
                "Publication original changed",
            )
            start, end = transform["start_frame"], transform["end_frame"]
            require(0 <= start < end <= parent["body"]["frames"], "Invalid publication crop")
            output = io.BytesIO()
            with wave.open(io.BytesIO(original)) as source, wave.open(output, "wb") as target:
                target.setparams(source.getparams())
                source.setpos(start)
                target.writeframes(source.readframes(end - start))
            require(output.getvalue() == raw, "Publication crop changed")
        else:
            require(body["transform"] == {"kind": "identity"}, "Invalid original publication")
        rows.append((intent, body, raw))
    return rows


def preview_repair(datasets, request):
    rows = validated_pending(datasets, request.publication_ids)
    plan = {
        "workspace": datasets.workspace,
        "publications": [
            {"id": r[0]["id"], "sha256": r[0]["sha256"], "blob_sha256": digest(r[2])} for r in rows
        ],
        "action": "publish_missing_metadata",
        "sources_deleted": False,
    }
    return {"plan": plan, "sha256": digest(canonical(plan))}


def repair(datasets, request):
    require(request.expected is not None, "Preview publication repair first")
    with publication_lock(datasets):
        preview = preview_repair(datasets, request)
        require(
            preview["sha256"] == request.expected, "Publication selection changed; preview again"
        )
        rows = validated_pending(datasets, request.publication_ids)
        # Every input passes before any metadata publication. Each publication
        # remains individually atomic/idempotent; a multi-item repair can be retried.
        saved = [publish_locked(datasets, raw, body) for _, body, raw in rows]
    return {
        "status": "reconciled",
        "asset_ids": [row["id"] for row in saved],
        "sources_deleted": False,
        "atomic_across_items": False,
        **preview,
    }
