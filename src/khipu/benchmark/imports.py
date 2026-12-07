"""Bounded historical import. Raw bytes stay private; projections are allowlists.

No archive extraction, URL fetching, filesystem path ingestion or model calls.
Schema checks prove structure, not scientific validity or historical signatures.
"""

import base64
import binascii
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException

from .. import sqlite_util
from . import catalog
from .projection import dependencies
from .sources import digest, read_only

MAX_BODY = 32 * 1024 * 1024
MAX_DECODED = 24 * 1024 * 1024
KINDS = {
    "suite": ("benchmark-suite", "suite_id"),
    "run": ("run", "run_id"),
    "trials": ("trial", "trial_id"),
    "responses": ("response", "response_id"),
    "scores": ("score", "score_id"),
    "references": ("gold-annotation", "annotation_id"),
}


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def parse(raw):
    def pairs(values):
        out = {}
        for key, value in values:
            if key in out:
                raise ValueError("Duplicate JSON key")
            out[key] = value
        return out

    def invalid(_):
        raise ValueError("Non-finite JSON number")

    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)
    pending = [(value, 0)]
    while pending:
        node, depth = pending.pop()
        if depth > 40:
            raise ValueError("JSON nesting exceeds limit")
        if isinstance(node, (dict, list)):
            pending.extend(
                (v, depth + 1) for v in (node.values() if isinstance(node, dict) else node)
            )
    return value


def unique(rows, field):
    result = {r[field]: r for r in rows}
    if len(result) != len(rows):
        raise ValueError("Duplicate artifact identity")
    return result


def prepare(raw):
    if len(raw) > MAX_BODY:
        raise ValueError("Import exceeds 32 MiB")
    bundle = parse(raw)
    catalog.validate(bundle, "import.schema.json")
    records = {kind: [] for kind in KINDS}
    files, decoded, total = {}, {}, 0
    record_ids = set(bundle["record_ids"])
    decision_ids = set(bundle["routing_decision_ids"])
    for artifact in bundle["artifacts"]:
        name, kind = artifact["name"], artifact["kind"]
        if name in files:
            raise ValueError("Duplicate artifact name")
        try:
            content = base64.b64decode(artifact["content_base64"], validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Invalid artifact base64") from None
        total += len(content)
        if total > MAX_DECODED or len(content) > 8 * 1024 * 1024:
            raise ValueError("Decoded artifact size exceeds limit")
        if digest(content) != artifact["sha256"]:
            raise ValueError("Artifact checksum mismatch")
        files[name] = artifact
        decoded[name] = content
        if kind in KINDS:
            if len(content) > 4 * 1024 * 1024:
                raise ValueError("Structured artifact exceeds 4 MiB")
            values = (
                [parse(content)]
                if kind in ("suite", "run")
                else [parse(line) for line in content.splitlines() if line.strip()]
            )
            records[kind].extend(values)
            if sum(map(len, records.values())) > 5000:
                raise ValueError("Import exceeds 5000 records")
            for value in values:
                catalog.validate(value, KINDS[kind][0] + ".schema.json", historical=True)
                # Inspect every nested object, including protected reference fields.
                pending = [value]
                while pending:
                    node = pending.pop()
                    if isinstance(node, dict):
                        r, d, _ = dependencies(node)
                        record_ids.update(r)
                        decision_ids.update(d)
                        pending.extend(node.values())
                    elif isinstance(node, list):
                        pending.extend(node)
    if len(records["suite"]) != 1 or len(records["run"]) > 1:
        raise ValueError("Exactly one suite and at most one run are required")
    suite = records["suite"][0]
    namespace = suite["suite_id"] + ":" + suite["suite_version"]
    items = unique(suite["items"], "item_id")
    assets = unique(suite.get("audio_assets", []), "asset_id")
    if not items or len(items) > 1000 or len(assets) > 3000:
        raise ValueError("Suite membership exceeds bounds or is empty")
    by_kind = {kind: unique(values, KINDS[kind][1]) for kind, values in records.items()}
    refs = by_kind["references"]
    audio = {a["sha256"]: decoded[a["name"]] for a in files.values() if a["kind"] == "audio"}
    if set(audio) - {a["sha256"] for a in assets.values()}:
        raise ValueError("Unbound audio artifact")
    for asset in assets.values():
        if asset["sha256"] in audio:
            rights = asset["rights"]
            if (
                rights["consent_status"] not in {"owned", "licensed", "public_domain"}
                or rights["redistribution"] == "prohibited"
            ):
                raise ValueError("Included audio needs affirmative retention rights")
    for item in items.values():
        if any(a not in assets for a in item["audio_asset_ids"]):
            raise ValueError("Item references an undeclared asset")
        if item["prompt_id"] not in suite.get("prompts", {}) or any(
            p not in suite.get("prompts", {}) for p in item.get("track_prompt_ids", {}).values()
        ):
            raise ValueError("Item references an undeclared prompt")
        ref = refs.get(item["gold_annotation_id"])
        if ref and ref["item_id"] != item["item_id"]:
            raise ValueError("Reference identity does not match item")
    for ref in refs.values():
        if (
            ref["item_id"] not in items
            or items[ref["item_id"]]["gold_annotation_id"] != ref["annotation_id"]
        ):
            raise ValueError("Unbound reference artifact")
    run = records["run"][0] if records["run"] else None
    if run and (run["suite_id"], run["suite_version"], run["score_version"]) != (
        suite["suite_id"],
        suite["suite_version"],
        suite["score_version"],
    ):
        raise ValueError("Run and suite versions differ")
    trials, responses = by_kind["trials"], by_kind["responses"]
    for trial in trials.values():
        if (
            not run
            or trial["run_id"] != run["run_id"]
            or trial["item_id"] not in items
            or trial["track"] != run["track"]
        ):
            raise ValueError("Trial lineage does not match run and item")
        item = items[trial["item_id"]]
        if trial["track"] not in item.get("eligible_tracks", suite["tracks"]):
            raise ValueError("Trial condition is ineligible for the historical item")
        lineage = unique(trial["input_lineage"], "asset_id")
        if trial["status"] == "completed" and set(lineage) != set(item["audio_asset_ids"]):
            raise ValueError("Completed trial does not bind every item input")
        for asset_id, link in lineage.items():
            if asset_id not in item["audio_asset_ids"]:
                raise ValueError("Trial input belongs to another item")
            asset = assets[asset_id]
            if (
                link["derivative_sha256"] != asset["sha256"]
                or link["source_sha256"] != (asset.get("source_sha256") or asset["sha256"])
                or link["staged_sha256"] != asset["sha256"]
            ):
                raise ValueError("Trial input hashes differ from corpus binding")
        response = responses.get(trial.get("response_id"))
        if response and response["trial_id"] != trial["trial_id"]:
            raise ValueError("Trial response identity differs")
    for response in responses.values():
        trial = trials.get(response["trial_id"])
        if not trial or trial.get("response_id") != response["response_id"]:
            raise ValueError("Unbound response")
        if digest(response["text"].encode()) != response["sha256"]:
            raise ValueError("Response text checksum mismatch")
    for score in by_kind["scores"].values():
        if (
            not run
            or score["run_id"] != run["run_id"]
            or (score.get("item_id") and score["item_id"] not in items)
            or (score.get("response_id") and score["response_id"] not in responses)
        ):
            raise ValueError("Unbound historical score")
        if (
            score.get("response_id")
            and score.get("item_id")
            != trials[responses[score["response_id"]]["trial_id"]]["item_id"]
        ):
            raise ValueError("Score response belongs to another item")
        if (
            score.get("item_id")
            and score.get("benchmark")
            and score["benchmark"] != items[score["item_id"]]["benchmark"]
        ):
            raise ValueError("Score exercise differs from item")
    checksum_coverage = {"verified": 0, "missing": 0}
    if run:
        for name, expected in run["artifact_checksums"].items():
            if name not in files:
                checksum_coverage["missing"] += 1
            elif files[name]["sha256"] != expected:
                raise ValueError("Run artifact checksum mismatch")
            else:
                checksum_coverage["verified"] += 1
    identities = []
    for kind, values in records.items():
        for value in values:
            identity = value[KINDS[kind][1]]
            scope = namespace if kind in ("suite", "references") else "historical"
            identities.append((f"{kind}:{scope}:{identity}", digest(canonical(value))))
    classification = (
        "fixture" if all(i["split"] == "fixture" for i in items.values()) else "historical"
    )
    projection = {
        "key": digest(canonical(bundle)),
        "suite_id": suite["suite_id"],
        "suite_version": suite["suite_version"],
        "score_version": suite["score_version"],
        "evidence_class": classification,
        "schema_version": suite["schema_version"],
        "run_id": run["run_id"] if run else None,
        "track": run["track"] if run else None,
        "item_count": len(items),
        "asset_count": len(assets),
        "artifact_count": len(files),
        "decoded_bytes": total,
        "counts": {k: len(v) for k, v in records.items()},
        "checksum_coverage": checksum_coverage,
        "declared_trial_count": run["trial_count"] if run else None,
        "missing_responses": sum(
            t["status"] == "completed" and t.get("response_id") not in responses
            for t in trials.values()
        ),
        "signature_verified": False,
        "runnable": False,
        "quality_eligible": False,
        "items": [
            {
                "id": i["item_id"],
                "exercise": i["benchmark"],
                "split": i["split"],
                "asset_ids": i["audio_asset_ids"],
                "evidence_class": classification,
                "audio_available": sum(assets[a]["sha256"] in audio for a in i["audio_asset_ids"]),
                "reference_available": i["gold_annotation_id"] in refs,
            }
            for i in items.values()
        ],
        "artifacts": [{k: a[k] for k in ("name", "kind", "sha256")} for a in files.values()],
    }
    return {
        "raw": raw,
        "bundle": bundle,
        "records": records,
        "projection": projection,
        "identities": identities,
        "record_ids": sorted(record_ids),
        "routing_decision_ids": sorted(decision_ids),
    }


def example():
    artifacts = []
    for name, kind in [
        ("suite.json", "suite"),
        ("pilot-gold.jsonl", "references"),
        ("benchmark.yaml", "attachment"),
        ("LICENSE", "attachment"),
        ("LICENSE.md", "attachment"),
    ]:
        content = catalog.resource("historical/" + name)
        artifacts.append(
            dict(
                name=name,
                kind=kind,
                sha256=digest(content),
                content_base64=base64.b64encode(content).decode(),
            )
        )
    for asset in catalog.document("historical/suite.json")["audio_assets"]:
        name = asset["uri"]
        content = catalog.resource("historical/" + Path(name).name)
        artifacts.append(
            dict(
                name=name,
                kind="audio",
                sha256=digest(content),
                content_base64=base64.b64encode(content).decode(),
            )
        )
    return {
        "contract": "khipu/auditumswe-import/v1",
        "record_ids": [],
        "routing_decision_ids": [],
        "artifacts": artifacts,
    }


class ImportStore:
    def __init__(self, root, reads):
        self.root = Path(root) if root else None
        self.reads = reads

    def path(self):
        if self.root is None:
            raise HTTPException(409, "Workspace storage is not configured")
        path = self.root / "benchmark" / "imports.sqlite3"
        if not path.resolve().is_relative_to(self.root.resolve()) or path.is_symlink():
            raise HTTPException(409, "Import store is outside this workspace")
        return path

    def permitted(self, value):
        try:
            r, d = value["record_ids"], value["routing_decision_ids"]
            with self.reads.budget(20):
                visible = self.reads.visibility(r) if r else {}
                disclosed = self.reads.routing_disclosed(d) if d else {}
            return all(visible.get(i) == "available" for i in r) and all(
                disclosed.get(i) is True for i in d
            )
        except Exception:
            return False

    def preview(self, raw):
        try:
            value = prepare(raw)
        except (ValueError, TypeError, KeyError, RecursionError):
            raise HTTPException(
                422, "Invalid import: check schemas, checksums, size and identity links"
            ) from None
        if not self.permitted(value):
            raise HTTPException(403, "Linked owner evidence is withheld or unavailable")
        path = self.path()
        if path.exists():
            try:
                with closing(read_only(path)) as db:
                    self.check_conflicts(db, value)
            except sqlite3.Error:
                raise HTTPException(409, "Import store is unavailable") from None
        return value

    @staticmethod
    def check_conflicts(db, value):
        for identity, sha in value["identities"]:
            if db.execute(
                "SELECT 1 FROM identities WHERE identity=? AND sha256<>? LIMIT 1", (identity, sha)
            ).fetchone():
                raise HTTPException(409, "Historical identity conflicts with a retained import")

    def save(self, raw, expected):
        value = self.preview(raw)
        key = value["projection"]["key"]
        if key != expected:
            raise HTTPException(409, "Import changed since preview")
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        # The rollback journal, not WAL: secure_delete overwrites a removed import in place.
        try:
            with (
                closing(sqlite_util.connect(path, timeout=5, wal=False, isolation_level="")) as db,
                db,
            ):
                db.execute("PRAGMA secure_delete=ON")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS packages (key TEXT PRIMARY KEY, raw BLOB NOT NULL, metadata TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE IF NOT EXISTS identities (package TEXT NOT NULL, identity TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(package,identity))"
                )
                db.execute("BEGIN IMMEDIATE")
                self.check_conflicts(db, value)
                exists = db.execute("SELECT 1 FROM packages WHERE key=?", (key,)).fetchone()
                if not exists:
                    if db.execute("SELECT count(*) FROM packages").fetchone()[0] >= 500:
                        raise HTTPException(409, "Import catalogue is full; remove a package first")
                    metadata = {
                        k: value[k] for k in ("projection", "record_ids", "routing_decision_ids")
                    }
                    db.execute(
                        "INSERT INTO packages VALUES (?,?,?)", (key, raw, json.dumps(metadata))
                    )
                    db.executemany(
                        "INSERT INTO identities VALUES (?,?,?)",
                        [(key, i, s) for i, s in value["identities"]],
                    )
        except sqlite3.Error:
            raise HTTPException(409, "Import store is unavailable") from None
        return {"key": key, "state": "already_imported" if exists else "imported"}

    def list(self):
        if self.root is None:
            return {"suites": [], "withheld": 0}
        path = self.path()
        if not path.exists():
            return {"suites": [], "withheld": 0}
        try:
            with closing(read_only(path)) as db:
                rows = db.execute(
                    "SELECT metadata FROM packages ORDER BY rowid DESC LIMIT 501"
                ).fetchall()
            if len(rows) > 500:
                raise HTTPException(409, "Import catalogue exceeds 500 packages")
            values = [parse(r[0]) for r in rows]
            with self.reads.budget(20):
                allowed = [v["projection"] for v in values if self.permitted(v)]
            return {"suites": allowed, "withheld": len(values) - len(allowed)}
        except (sqlite3.Error, ValueError, KeyError):
            raise HTTPException(409, "Import store is unavailable") from None

    def get(self, key):
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise HTTPException(404, "Import not found")
        path = self.path()
        if not path.exists():
            raise HTTPException(404, "Import not found")
        try:
            with closing(read_only(path)) as db:
                row = db.execute(
                    "SELECT raw, metadata FROM packages WHERE key=?", (key,)
                ).fetchone()
            if row and self.permitted(parse(row[1])):
                value = prepare(row[0])
                if value["projection"]["key"] == key and self.permitted(value):
                    return value
        except (sqlite3.Error, ValueError, KeyError):
            raise HTTPException(409, "Import store is unavailable") from None
        raise HTTPException(404, "Import not found or currently withheld")

    def forget(self, key):
        # Removing a package is permitted even after an owner dependency is withdrawn.
        if not re.fullmatch("[a-f0-9]{64}", key):
            raise HTTPException(404, "Import not found")
        path = self.path()
        if path.exists():
            try:
                with (
                    closing(
                        sqlite_util.connect(path, timeout=5, wal=False, isolation_level="")
                    ) as db,
                    db,
                ):
                    db.execute("PRAGMA secure_delete=ON")
                    db.execute("DELETE FROM identities WHERE package=?", (key,))
                    db.execute("DELETE FROM packages WHERE key=?", (key,))
            except sqlite3.Error:
                raise HTTPException(409, "Import store is unavailable") from None
        return {"state": "forgotten", "key": key}
