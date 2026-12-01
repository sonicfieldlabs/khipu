"""Workspace-owned immutable audio inputs and recipe-bound corpus revisions."""

import base64
import io
import os
import re
import tempfile
import wave
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from . import catalog
from .evaluation_store import EvaluationStore
from .evaluations import Strict, require
from .imports import canonical
from .sources import digest

MAX_AUDIO = 8 * 1024 * 1024
EXERCISES = Literal["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]


class Upload(Strict):
    name: str = Field(min_length=1, max_length=160)
    content_base64: str = Field(max_length=MAX_AUDIO * 4 // 3 + 4)
    source: str = Field(min_length=1, max_length=2000)
    rights: Literal["owned", "licensed", "permission", "generated_fixture"]
    rights_note: str = Field(min_length=1, max_length=2000)
    record_ids: list[str] = Field(default_factory=list, max_length=20)


class Crop(Strict):
    asset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)


class Item(Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    exercise: EXERCISES
    asset_ids: list[str] = Field(min_length=1, max_length=3)
    roles: list[Literal["authentic", "constructed", "near_foil"]] = Field(default_factory=list)
    label: Literal["target", "foil", "undetermined"] = "undetermined"
    label_source: str = Field(default="", max_length=2000)
    split: Literal["pilot", "development", "held_out"] = "pilot"


class Manifest(Strict):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    items: list[Item] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique(self):
        if len({i.id for i in self.items}) != len(self.items):
            raise ValueError("Duplicate item IDs")
        return self


class FreezeDataset(Manifest):
    expected: str = Field(pattern=r"^[a-f0-9]{64}$")


def inspect_audio(raw):
    require(0 < len(raw) <= MAX_AUDIO, "Audio exceeds the 8 MiB input bound")
    try:
        with wave.open(io.BytesIO(raw)) as wav:
            rate, channels, width, frames = (
                wav.getframerate(),
                wav.getnchannels(),
                wav.getsampwidth(),
                wav.getnframes(),
            )
            require(
                width == 2
                and channels in (1, 2)
                and 8000 <= rate <= 192000
                and wav.getcomptype() == "NONE",
                "Use PCM16 mono/stereo WAV, 8–192 kHz; no automatic conversion",
            )
            require(0 < frames <= rate * 120, "Audio must contain at most 120 seconds")
            require(
                len(wav.readframes(frames)) == frames * width * channels, "Truncated WAV frames"
            )
        return dict(
            sha256=digest(raw),
            bytes=len(raw),
            sample_rate=rate,
            channels=channels,
            frames=frames,
            duration_seconds=frames / rate,
            sample_format="PCM16",
            media_type="audio/wav",
        )
    except (wave.Error, EOFError, ValueError):
        raise HTTPException(422, "Unsupported or damaged audio; use PCM16 WAV") from None


def scoped_read(method):
    @wraps(method)
    def read(self, *args, **kwargs):
        with self.read_scope():
            return method(self, *args, **kwargs)

    return read


class Datasets:
    def __init__(self, root, workspace=None, reads=None):
        self.store = EvaluationStore(root, workspace)
        self.root, self.workspace, self.reads = self.store.root, workspace, reads
        self._scope = ContextVar("dataset_read", default=None)

    @contextmanager
    def read_scope(self):
        """One synchronous read operation, never an inter-request permission cache."""
        if self._scope.get() is not None:
            yield
            return
        state = dict(blobs={}, stamps={}, metadata={}, records={}, recipes=None, bytes=0)
        token = self._scope.set(state)
        try:
            yield
            if state["recipes"] is not None:
                require(
                    catalog.exercises()["sha256"] == state["recipes"]["sha256"],
                    "Dataset recipes changed during read",
                )
            # Recheck immutable bindings, file identity and current grants at the final boundary.
            for identifier, sha in state["records"].items():
                row = self.store.read("audio_assets", identifier)
                require(row["sha256"] == sha, "Audio metadata changed during read")
                self.permitted(row["body"]["record_ids"])
            for path, stamp in state["stamps"].items():
                require(self.blob_stamp(path) == stamp, "Audio source changed during read")
        finally:
            self._scope.reset(token)

    @staticmethod
    def blob_stamp(path):
        require(not path.is_symlink() and path.is_file(), "Audio source missing or changed")
        info = path.stat()
        require(0 < info.st_size <= MAX_AUDIO, "Audio source missing or changed")
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def source_stamp(self, path):
        stamp = self.blob_stamp(path)
        state = self._scope.get()
        previous = state["stamps"].setdefault(path, stamp)
        require(previous == stamp, "Audio source changed during read")
        return stamp

    def metadata(self, identifier):
        row = self.store.read("audio_assets", identifier)
        self.permitted(row["body"]["record_ids"])
        state = self._scope.get()
        if state is not None:
            previous = state["records"].setdefault(identifier, row["sha256"])
            require(previous == row["sha256"], "Audio metadata changed during read")
        return row

    def blob(self, sha):
        path = self.blob_path(sha)
        stamp = self.blob_stamp(path)
        state = self._scope.get()
        if state is not None:
            previous = state["stamps"].setdefault(path, stamp)
            require(previous == stamp, "Audio source changed during read")
        cached = state["blobs"].get(path) if state else None
        if cached:
            require(cached[0] == stamp, "Audio source changed during read")
            return cached[1]
        raw = path.read_bytes()
        require(len(raw) <= MAX_AUDIO and digest(raw) == sha, "Audio source missing or changed")
        require(self.blob_stamp(path) == stamp, "Audio source changed during read")
        # Cap operation-local retained bytes; the workspace itself is capped at 256 MiB.
        if state is not None and state["bytes"] + len(raw) <= 32 * 1024 * 1024:
            state["blobs"][path] = (stamp, raw)
            state["bytes"] += len(raw)
        return raw

    @scoped_read
    def asset_summary(self, identifier):
        row = self.metadata(identifier)
        body = row["body"]
        path = self.blob_path(body["sha256"])
        self.source_stamp(path)
        for parent in body["parents"]:
            origin = self.metadata(parent)
            require(
                origin["body"]["transform"]["kind"] == "identity", "Unsupported transform lineage"
            )
            path = self.blob_path(origin["body"]["sha256"])
            self.source_stamp(path)
        return row | {
            "validation": {
                "metadata": "verified",
                "source_access": "checked",
                "audio_bytes": "not_checked",
            }
        }

    @scoped_read
    def summary(self, identifier):
        row = self.store.read("datasets", identifier)
        body = row["body"]
        request = {k: body[k] for k in Manifest.model_fields}
        require(
            self.preview(request, metadata_only=True)["plan"] == body, "Dataset metadata changed"
        )
        return row | {
            "validation": {
                "metadata": "verified",
                "source_access": "checked",
                "audio_bytes": "not_checked",
            }
        }

    def permitted(self, record_ids):
        if not record_ids:
            return
        try:
            with self.reads.budget(20):
                states = self.reads.visibility(record_ids)
            require(
                all(states.get(i) == "available" for i in record_ids),
                "Linked owner audio evidence is withheld or unavailable",
            )
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(403, "Linked owner audio evidence is unavailable") from None

    def blob_path(self, sha):
        require(bool(re.fullmatch(r"[a-f0-9]{64}", sha)), "Invalid audio identity")
        parent = self.store.path("audio_assets")
        path = parent / (sha + ".wav")
        require(not path.is_symlink(), "Audio paths cannot alias another source")
        return path

    def save_blob(self, raw):
        path = self.blob_path(digest(raw))
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Serialize quota checks and writes with the artifact writer's existing lock.
        import fcntl

        lock = path.parent / "audio.lock"
        require(not lock.is_symlink(), "Audio lock cannot be a symlink")
        with lock.open("ab") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            if path.exists():
                require(
                    path.stat().st_size == len(raw) and path.read_bytes() == raw,
                    "Retained audio integrity mismatch",
                )
                return
            require(
                sum(p.stat().st_size for p in path.parent.glob("*.wav")) + len(raw)
                <= 256 * 1024 * 1024,
                "Workspace audio capacity reached (256 MiB)",
            )
            fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
            try:
                with os.fdopen(fd, "wb") as target:
                    target.write(raw)
                    target.flush()
                    os.fsync(target.fileno())
                os.replace(temporary, path)
                from .storage import sync_directory

                sync_directory(path.parent)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def publish(self, raw, body):
        from .storage import publish

        return publish(self, raw, body)

    def upload(self, request):
        require(
            bool(request.name.strip() and request.source.strip() and request.rights_note.strip()),
            "Audio name, source and rights note are required",
        )
        require(
            len(set(request.record_ids)) == len(request.record_ids)
            and all(0 < len(r) <= 200 for r in request.record_ids),
            "Invalid owner record binding",
        )
        try:
            raw = base64.b64decode(request.content_base64, validate=True)
        except ValueError:
            raise HTTPException(422, "Invalid audio encoding") from None
        body = {
            **request.model_dump(exclude={"content_base64"}),
            **inspect_audio(raw),
            "contract": "khipu/eval-audio/v1",
            "transform": {"kind": "identity"},
            "parents": [],
        }
        self.permitted(body["record_ids"])
        return self.publish(raw, body)

    @scoped_read
    def asset(self, identifier):
        row = self.metadata(identifier)
        body = row["body"]
        raw = self.blob(body["sha256"])
        for parent in body["parents"]:
            origin = self.metadata(parent)
            require(
                origin["body"]["transform"]["kind"] == "identity", "Unsupported transform lineage"
            )
            require(
                digest(self.blob(origin["body"]["sha256"])) == body["transform"]["source_sha256"],
                "Original audio source missing or changed",
            )
        state = self._scope.get()
        measured = state["metadata"].get(body["sha256"])
        if measured is None:
            measured = inspect_audio(raw)
            state["metadata"][body["sha256"]] = measured
        require(all(body[k] == v for k, v in measured.items()), "Audio metadata changed")
        return row, raw

    def crop(self, value):
        row, raw = self.asset(value.asset_id)
        body = row["body"]
        require(
            not body["parents"], "Crop the original upload; chained transforms are not supported"
        )
        require(
            value.start_frame < value.end_frame <= body["frames"],
            "Crop must be a nonempty exact frame interval",
        )
        out = io.BytesIO()
        with wave.open(io.BytesIO(raw)) as source, wave.open(out, "wb") as target:
            target.setparams(source.getparams())
            source.setpos(value.start_frame)
            target.writeframes(source.readframes(value.end_frame - value.start_frame))
        result = out.getvalue()
        metadata = {
            **body,
            **inspect_audio(result),
            "parents": [row["id"]],
            "transform": {
                "kind": "pcm16_frame_crop_v1",
                "start_frame": value.start_frame,
                "end_frame": value.end_frame,
                "source_sha256": body["sha256"],
            },
        }
        return self.publish(result, metadata)

    @scoped_read
    def preview(self, value, *, metadata_only=False):
        request = Manifest.model_validate(
            value.model_dump() if isinstance(value, Manifest) else value
        )
        require(bool(request.name.strip()), "Dataset name required")
        state = self._scope.get()
        if state["recipes"] is None:
            state["recipes"] = catalog.exercises()
        recipes = state["recipes"]
        assets = {}
        for item in request.items:
            recipe = next(r for r in recipes["exercises"] if r["id"] == item.exercise)
            require(
                len(item.asset_ids) == recipe["clips_per_item"]
                and len(set(item.asset_ids)) == len(item.asset_ids),
                "Exercise clip membership does not match its recipe",
            )
            if item.exercise == "acousmatic_contract":
                require(
                    set(item.roles) == {"authentic", "constructed", "near_foil"}
                    and len(item.roles) == 3,
                    "Acousmatic items require all three distinct evaluator-only roles",
                )
            else:
                require(not item.roles, "Clip roles belong only to Acousmatic Contract")
            require(
                item.exercise == "fart" or item.label == "undetermined",
                "Target/foil labels belong only to Fart",
            )
            require(
                item.label == "undetermined" or bool(item.label_source.strip()),
                "A declared target/foil label requires provenance",
            )
            audio_hashes = set()
            for aid in item.asset_ids:
                row = self.asset_summary(aid) if metadata_only else self.asset(aid)[0]
                assets[aid] = row["sha256"]
                audio_hashes.add(row["body"]["sha256"])
                low, high = recipe["duration_target_seconds"]
                require(
                    low <= row["body"]["duration_seconds"] <= high,
                    f"{recipe['title']} requires {low}–{high} second clips; crop explicitly",
                )
            require(
                len(audio_hashes) == len(item.asset_ids),
                "Matched clips must contain distinct audio bytes",
            )
        body = dict(
            contract="khipu/eval-dataset/v1",
            **request.model_dump(),
            recipe_sha256=recipes["sha256"],
            asset_hashes=assets,
            quality_eligible=False,
            provenance_assurance="user_declared",
            semantic_gold_available=False,
        )
        return {
            "plan": body,
            "sha256": digest(canonical(body)),
            "runnable": False,
            "note": "Dataset preparation is not model execution. Conformance runs produce synthetic responses only.",
        }

    def freeze(self, request):
        preview = self.preview(request.model_dump(exclude={"expected"}))
        require(preview["sha256"] == request.expected, "Dataset changed; preview again")
        return self.store.save("datasets", preview["plan"], preview["sha256"])

    @scoped_read
    def read(self, identifier):
        row = self.store.read("datasets", identifier)
        body = row["body"]
        request = {k: body[k] for k in Manifest.model_fields}
        require(self.preview(request)["plan"] == body, "Dataset resources changed")
        return row

    @scoped_read
    def corpus(self, identifier):
        row = self.read(identifier)
        return {
            "items": [{**i, "evidence_class": "observational"} for i in row["body"]["items"]],
            "sha256": digest(canonical(row["body"])),
            "id": "dataset-" + identifier,
            "version": "1.0.0",
        }

    @scoped_read
    def input(self, identifier, item_id, clip_id):
        return self.bound_input(self.read(identifier), item_id, clip_id)

    @scoped_read
    def bound_input(self, dataset, item_id, clip_id):
        item = next((i for i in dataset["body"]["items"] if i["id"] == item_id), None)
        require(
            item and clip_id in item["asset_ids"],
            "Audio does not belong to the frozen dataset item",
        )
        asset, raw = self.asset(clip_id)
        require(
            dataset["body"]["asset_hashes"][clip_id] == asset["sha256"],
            "Audio metadata changed during input resolution",
        )
        return {"audio": raw, "sha256": asset["body"]["sha256"], "media_type": "audio/wav"}

    def listing(self):
        result = {}
        for kind, reader in (("audio_assets", lambda i: self.asset(i)[0]), ("datasets", self.read)):
            rows, missing = self.store.list(kind)
            available = []
            for row in rows:
                try:
                    available.append(reader(row["id"]))
                except (HTTPException, OSError, ValueError):
                    missing += 1
            result[kind] = available
            result[kind + "_unavailable"] = missing
        return result

    @scoped_read
    def preset(self, identifier, exercise):
        corpus = self.corpus(identifier)
        require(
            any(i["exercise"] == exercise for i in corpus["items"]), "Exercise absent from dataset"
        )
        from .presets import resolve

        preset = resolve(exercise + "-v1")
        preset.update(
            id="dataset-" + identifier + ":" + exercise,
            corpus_sha256=corpus["sha256"],
            items=[i for i in corpus["items"] if i["exercise"] == exercise],
            assets=[],
            evidence_class="fixture",
            execution="Synthetic conformance only; no live model qualified",
        )
        preset["configuration"]["suite"] = "dataset-" + identifier
        preset.pop("sha256")
        return dict(preset, sha256=digest(canonical(preset)))
