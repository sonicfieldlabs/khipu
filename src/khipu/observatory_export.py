"""Export existing host-approved projections without opening a writable store."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from akousmata_app import publication

PRIVACY_OMITTED_FIELDS = [
    "file_system_absolute_path",
    "host_ip_address",
    "client_internal_auth_token",
    "temporary_scratch_dir",
    "source_system_path",
]


REPRODUCIBILITY_LEVELS = [
    "inspectable",  # the records and their limits can be read
    "replayable",  # a retained media object can be played again
    "rerunnable",  # permitted inputs and a qualified environment could execute it again
    "reproducible_result",  # a defined re-execution meets stated comparison criteria
]


def _grant_for(record_id: str, store=None) -> dict:
    """Ask Akousmata what is granted for this record. Never assume."""
    if not record_id:
        return {"state": "no_record", "fields": [], "checked": False}
    if store is None:
        return {
            "state": "unchecked",
            "fields": [],
            "checked": False,
            "reason": "No Akousmata store was supplied to this audit.",
        }
    try:
        status = publication.grant_status(store, record_id)
    except Exception as exc:  # a store that cannot answer is not a grant
        return {"state": "unavailable", "fields": [], "checked": False, "reason": str(exc)}
    return {
        "state": status.get("state", "unpublished"),
        "fields": status.get("fields", []),
        "checked": True,
    }


def audit_readiness(run: dict, store=None, limits: list | None = None) -> dict:
    """What a selected case would and would not support publishing.

    Read-only and bounded. It publishes nothing, infers no consent, and states
    what it could not check rather than passing it. A grant is what Akousmata
    holds for the exact record; the absence of one is a failed check, not a
    default.
    """
    identifier = run.get("id") or run.get("akousma_id") or "unknown"
    status = run.get("status", "unknown")
    options = run.get("options", {}) or {}
    results = run.get("results", {}) or {}

    # Retention, from the run's own receipt rather than from the request.
    receipt = results.get("retention_receipt") or run.get("retention_receipt") or {}
    effective = results.get("effective_retention") or run.get("effective_retention") or {}
    retention = {
        "requested_mode": options.get("retention_mode") or effective.get("requested_mode"),
        "effective_mode": effective.get("effective_mode"),
        "receipt_status": receipt.get("status"),
        "retained_clip_id": receipt.get("retained_clip_id"),
        "available_until": effective.get("available_until"),
        "passed": bool(receipt),
        "reason": (
            "Read from the run's retention receipt."
            if receipt
            else "This run carries no retention receipt, so its custody is unverified."
        ),
    }

    # The four aperture registers, from receipts. Unknown is a state, not a gap.
    from .acoustics import resolve_four_limits

    registers = limits or resolve_four_limits(
        options.get("source"),
        {
            "pass_provenance": results.get("pass_provenance"),
            "features": results.get("features"),
            "file_window": results.get("window"),
        },
    )
    unrecorded = [
        register["kind"]
        for register in registers
        if register.get("status") in {"unknown", "unaudited"}
    ]
    aperture = {
        "registers": {register["kind"]: register.get("status") for register in registers},
        "unrecorded": unrecorded,
        "passed": len(registers) == 4,
        "reason": (
            "All four registers are present; those without a receipt read unknown."
            if len(registers) == 4
            else "The four registers could not be resolved."
        ),
    }

    # Disclosure. Khipu checks its own payload for the field names it
    # never publishes; this is a check on this audit's inputs, not a promise
    # about an exporter that has not run.
    leaked = sorted(
        {
            field
            for field in PRIVACY_OMITTED_FIELDS
            if field in run or field in options or field in results
        }
    )
    disclosure = {
        "passed": not leaked,
        "leaked_fields": leaked,
        "omitted_fields": PRIVACY_OMITTED_FIELDS,
        "reason": (
            "No private field name appears in this run payload."
            if not leaked
            else "This run payload carries field names that must never be published."
        ),
    }

    record_id = results.get("record_id") or run.get("record_id")
    grant = _grant_for(record_id, store)
    grant["passed"] = grant.get("state") == "granted"
    grant["record_id"] = record_id
    if not grant["checked"]:
        grant["reason"] = grant.get(
            "reason", "The grant could not be checked, so nothing here is publishable."
        )
    elif not grant["passed"]:
        grant["reason"] = (
            f"Akousmata reports this record as {grant['state']}. "
            "A metadata grant is not an audio grant, and no grant is not permission."
        )
    else:
        grant["reason"] = "Akousmata holds a current grant for the named fields."

    checks = {
        "retention_integrity": retention,
        "aperture_registers": aperture,
        "disclosure": disclosure,
        "grant": grant,
    }
    blocking = [name for name, check in checks.items() if not check.get("passed")]

    # Reproducibility, in the paper's four levels. Playing a retained file is
    # replayable; rerunning needs a qualified environment this audit cannot see.
    sound_key = results.get("sound_key") or run.get("sound_key")
    retained = receipt.get("status") == "retained" or bool(receipt.get("retained_clip_id"))
    level = "replayable" if (retained or sound_key) and grant["passed"] else "inspectable"

    return {
        "contract": "centaur/readiness-report/v1",
        "run_id": identifier,
        "run_status": status,
        "readiness": "ready" if not blocking and status == "complete" else "not_ready",
        "blocking_checks": blocking,
        "reproducibility_level": level,
        "reproducibility_levels": REPRODUCIBILITY_LEVELS,
        "reproducibility_reason": (
            "A retained, granted media object can be played again. Rerunning needs "
            "permitted inputs and a qualified environment, which this audit does not check."
        ),
        "checks": checks,
        "publishes_nothing": True,
        "timestamp": datetime.now(UTC).isoformat(),
    }


class ReadOnlyStore:
    def __init__(self, root):
        path = Path(root).resolve() / "index.sqlite"
        if not path.is_file():
            raise ValueError("An existing Akousmata store is required")
        self.conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA query_only=ON")

    def get(self, identifier):
        row = self.conn.execute(
            "SELECT record FROM akousmata WHERE akousma_id=?", (identifier,)
        ).fetchone()
        return json.loads(row["record"]) if row else None


def export(store_root, destination, reader, expires_at):
    expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    if expiry.tzinfo is None or expiry <= datetime.now(UTC):
        raise ValueError("A future timezone-aware expiry is required")
    destination, reader = Path(destination).absolute(), Path(reader).resolve()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new artifact directory; existing artifacts are preserved")
    if not (reader / "artifact.html").is_file():
        raise ValueError("Build the artifact reader first")
    store = ReadOnlyStore(store_root)
    try:
        store.conn.execute("BEGIN")
        records, cursor = [], None
        while True:
            page = publication.public_page(store, limit=200, cursor=cursor)
            for projection in page["records"]:
                record = store.get(projection["akousma_id"])
                claims = (
                    (record or {})
                    .get("extensions", {})
                    .get("earworm_listening_context", {})
                    .get("claims", [])
                )
                if claims:
                    from akousma.listening_context import claim_validity_at

                    if any(
                        claim_validity_at(claim, expiry.isoformat()) != "current"
                        for claim in claims
                    ):
                        raise ValueError(
                            "Artifact expiry exceeds a receiving claim's current validity"
                        )
            records.extend(page["records"])
            if len(records) > 1000:
                raise ValueError(
                    "Artifact exceeds 1000-record cap; narrow approved publication first"
                )
            cursor = page["next_cursor"]
            if not cursor:
                break
        value = dict(
            contract="centaur/observatory-projection/v1", records=records, edges=[], spectral=[]
        )
        payload = (
            json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n"
        ).encode()
        if len(payload) > 4 * 1024 * 1024:
            raise ValueError("Artifact exceeds 4 MiB cap")
        # Public projections carry the approved consent/attribution fields. The
        # host contract has no public derivative or graph grants: export neither.
        manifest = dict(
            contract="centaur/observatory-export/v1",
            file="observatory.json",
            sha256=hashlib.sha256(payload).hexdigest(),
            created_at=datetime.now(UTC).isoformat(),
            expires_at=expiry.isoformat(),
            projection_contract=publication.CONTRACT,
            scope="Existing approved metadata only; no native data, derivatives, lineage, snapshots or agenda",
            withdrawal="Rebuild and replace hosted artifact; downloaded copies cannot be recalled",
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".observatory-", dir=destination.parent))
        try:
            for file in reader.rglob("*"):
                if file.is_symlink():
                    raise ValueError("Reader assets must not be symlinked")
                if file.is_file():
                    relative = file.relative_to(reader)
                    if file.suffix not in {".html", ".js", ".css"}:
                        raise ValueError("Unexpected reader asset")
                    target = staging / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file, target)
            (staging / "artifact.html").rename(staging / "index.html")
            (staging / "observatory.json").write_bytes(payload)
            manifest["assets"] = {
                str(f.relative_to(staging)): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(staging.rglob("*"))
                if f.is_file()
            }
            (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            if any(
                hashlib.sha256((staging / name).read_bytes()).hexdigest() != digest
                for name, digest in manifest["assets"].items()
            ):
                raise ValueError("Staging hash verification failed")
            # A new destination and one same-filesystem rename: never partially served.
            if destination.exists():
                raise ValueError("Destination appeared during export")
            os.rename(staging, destination)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return manifest
    finally:
        store.conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reader", type=Path, default=None)
    parser.add_argument("--expires-at", required=True)
    args = parser.parse_args()
    from importlib.resources import files

    reader = args.reader or Path(str(files("khipu").joinpath("artifact")))
    print(json.dumps(export(args.store, args.out, reader, args.expires_at), indent=2))


if __name__ == "__main__":
    main()
