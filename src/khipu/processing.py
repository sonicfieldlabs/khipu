"""Bounded, explicitly granted GERM transformations. Never retry an uncertain dispatch."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .sqlite_util import transaction
from .state_paths import station_path

KEY = r"^[a-f0-9]{64}$"
REQUEST = r"^kp_[a-f0-9]{32}$"
LIMITS = dict(depth=3, model_calls=3, worker_seconds=1800, output_seconds=360, retained_mib=1024)
TERMINAL = {"done", "failed", "cancelled", "refused"}


class Anchor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    polarity: Literal["+", "-"]
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class Processing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    request_id: str = Field(pattern=REQUEST)
    source_key: str = Field(pattern=KEY)
    source_record_id: str | None = Field(default=None, pattern="^[A-Za-z0-9_:-]{1,100}$")
    sha256: str = Field(pattern=KEY)
    operation: Literal["enhance", "stems", "harvest"]
    model: str = Field(min_length=1, max_length=160)
    expected_revision: str = Field(min_length=1, max_length=256)
    grant: Literal["derive-and-retain"]
    consent_granted: bool
    start: float = Field(default=0, ge=0)
    seconds: float = Field(gt=0, le=60)
    count: Literal[2, 4, 6] = 2
    prompt: str = Field(default="", max_length=256)
    anchors: list[Anchor] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def bounds(self):
        if not self.consent_granted:
            raise ValueError("Processing requires consent")
        if self.operation != "stems" and self.count != 2:
            raise ValueError("Select a stem count only for separation")
        if (self.operation == "harvest") != bool(self.prompt.strip() or self.anchors):
            raise ValueError("Only Harvest requires a prompt or time anchors")
        if any(not a.start < a.end <= self.seconds for a in self.anchors):
            raise ValueError("Use excerpt-relative anchors within the selected interval")
        if re.search(r"(/Users/|/home/|https?://|Bearer |hf_[a-zA-Z0-9]{10})", self.prompt):
            raise ValueError("Use a sound description")
        return self

    def wire(self):
        return {
            **self.model_dump(exclude={"source_record_id"}),
            "anchors": [[a.polarity, a.start, a.end] for a in self.anchors],
        }

    def cost(self):
        outputs = (
            self.count if self.operation == "stems" else 2 if self.operation == "harvest" else 1
        )
        return dict(
            model_calls=1,
            worker_seconds=600,
            output_seconds=self.seconds * outputs,
            retained_mib=128 * outputs,
        )


def request_hash(body):
    # GERM's stable request identity includes the defaults on its full processing contract.
    params = {
        k: v
        for k, v in body.items()
        if k not in {"request_id", "operation", "source", "consent_granted"}
    }
    params.update(judge=False, candidates=1, predict_spans=False, visual=None, visual_grant=None)
    data = json.dumps(
        dict(operation=body["operation"], parameters=params),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


@contextmanager
def ledger():
    path = station_path("processing.sqlite3")
    if not path:
        raise HTTPException(503, "Configure a local station to retain processing receipts")
    with transaction(path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, root TEXT NOT NULL, depth INTEGER NOT NULL,
            created REAL NOT NULL, request TEXT NOT NULL, state TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_root ON jobs(root)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON jobs(created)")
        db.execute("""CREATE TABLE IF NOT EXISTS outputs(
            key TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), digest TEXT NOT NULL)""")
        yield db


def lookup(db, identifier):
    row = db.execute(
        "SELECT request,state,depth,root FROM jobs WHERE id=?", (identifier,)
    ).fetchone()
    if row:
        return Processing.model_validate_json(row[0]), row[1], row[2], row[3]
    return None


def allowance(db, key, digest, identifier, sound_id=None):
    parent = db.execute(
        "SELECT root,depth,digest FROM outputs JOIN jobs ON jobs.id=outputs.job WHERE key=?", (key,)
    ).fetchone()
    if (
        not parent
        and sound_id
        and re.fullmatch(r"harvest-kp_[a-f0-9]{32}-[a-z0-9_-]{1,40}", sound_id)
    ):
        raise HTTPException(409, "Recover the parent processing receipt before continuing")
    if parent and parent[2] != digest:
        raise HTTPException(409, "Derivative bytes changed")
    root, depth = (parent[0], parent[1] + 1) if parent else (identifier, 1)
    remaining = {**LIMITS, "depth": LIMITS["depth"] - depth + 1}
    if parent:
        for (request,) in db.execute(
            "SELECT request FROM jobs WHERE root=? AND state != 'refused'", (root,)
        ):
            for k, v in Processing.model_validate_json(request).cost().items():
                remaining[k] -= v
    return root, depth, remaining


def reserve(req, sound_id=None):
    with ledger() as db:
        previous = lookup(db, req.request_id)
        if previous:
            if previous[0] != req:
                raise HTTPException(
                    409, "Processing request ID already bound to different parameters"
                )
            return False
        root, depth, remaining = allowance(db, req.source_key, req.sha256, req.request_id, sound_id)
        if remaining["depth"] < 1 or any(remaining[k] < v for k, v in req.cost().items()):
            raise HTTPException(409, "Processing budget exhausted for this lineage")
        db.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
            (req.request_id, root, depth, time.time(), req.model_dump_json(), "pending"),
        )
        return True


def recent():
    with ledger() as db:
        return [
            dict(id=identifier, status=state, depth=depth, created=created, operation=operation)
            for identifier, state, depth, created, operation in db.execute(
                "SELECT id,state,depth,created,json_extract(request,'$.operation') FROM jobs ORDER BY created DESC LIMIT 40"
            )
        ]


def remember(req, status, outputs=()):
    with ledger() as db:
        current = lookup(db, req.request_id)
        if current and current[1] in TERMINAL and current[1] != status:
            raise HTTPException(409, "A settled processing request cannot change state")
        db.execute("UPDATE jobs SET state=? WHERE id=?", (status, req.request_id))
        for output in outputs:
            db.execute(
                "INSERT OR IGNORE INTO outputs VALUES(?,?,?)",
                (output["key"], req.request_id, output["sha256"]),
            )
            if db.execute(
                "SELECT job,digest FROM outputs WHERE key=?", (output["key"],)
            ).fetchone() != (req.request_id, output["sha256"]):
                raise HTTPException(409, "Conflicting derivative identity")


def verified_group(req, group):
    """Return only portable evidence. Never return an owner path or raw worker report."""
    conflict = HTTPException(409, "Processing receipt does not match the authorized request")
    if not isinstance(group, dict) or any(
        group.get(k) != v
        for k, v in dict(
            id=req.request_id,
            request_hash=request_hash(req.wire()),
            source_sha256=req.sha256,
            operation=req.operation,
            model=req.model,
        ).items()
    ):
        raise conflict
    status = group.get("status")
    if status not in {"running", "needs_review", "failed", "cancelled", "done"}:
        raise conflict
    result = dict(id=req.request_id, status=status, request_hash=group["request_hash"], outputs=[])
    if status != "done":
        return result
    interval = group.get("source_interval") or {}
    rate = interval.get("sample_rate")
    if (
        group.get("revision") != req.expected_revision
        or not isinstance(rate, int)
        or rate <= 0
        or interval.get("start_frame") != round(req.start * rate)
        or interval.get("end_frame") != round((req.start + req.seconds) * rate)
    ):
        raise conflict
    seen = set()
    expected = req.count if req.operation == "stems" else 2 if req.operation == "harvest" else 1
    if len(group.get("outputs") or []) != expected:
        raise conflict
    for item in group["outputs"]:
        role = item.get("role")
        if (
            not isinstance(role, str)
            or not re.fullmatch("[a-z0-9_-]{1,40}", role)
            or role in seen
            or item.get("sound_id") != f"harvest-{req.request_id}-{role}"
            or not re.fullmatch(KEY, str(item.get("sha256", "")))
            or "sha256:" + req.sha256 not in (item.get("parents") or [])
        ):
            raise conflict
        seen.add(role)
        result["outputs"].append(
            dict(
                key=hashlib.sha256(item["sound_id"].encode()).hexdigest(),
                **{
                    k: item.get(k)
                    for k in (
                        "role",
                        "sound_id",
                        "sha256",
                        "parents",
                        "frames",
                        "sample_rate",
                        "channels",
                        "time_map",
                    )
                },
            )
        )
    result.update(
        source_interval=interval, revision=group["revision"], quality=group.get("quality")
    )
    return result


def review_offers(call, source):
    """A planner can stop and propose a review. Only the local operator can grant a derivation."""
    if (
        source.kind != "library"
        or not re.fullmatch(KEY, source.ref)
        or not source.expected_source_sha256
    ):
        return {}
    try:
        with ledger() as db:
            _, depth, left = allowance(db, source.ref, source.expected_source_sha256, None)
        if left["depth"] < 1 or left["model_calls"] < 1 or left["worker_seconds"] < 600:
            return {}
        models = call("germ", "/process/models", timeout=5)["models"]
        result = {}
        for row in sorted(models, key=lambda m: m.get("model") == "mock"):
            op = row["operation"]
            if not row.get("available") or op not in {"enhance", "stems", "harvest"}:
                continue
            if source.seconds > (row.get("max_input_seconds") or 60):
                continue
            n = len(row.get("labels") or []) or (1 if op == "enhance" else 2)
            if (
                not 1 <= n <= 6
                or n * 128 > left["retained_mib"]
                or n * source.seconds > left["output_seconds"]
            ):
                continue
            key = "review_" + op
            if key in result:
                continue
            result[key] = dict(
                operation=op,
                source_key=source.ref,
                sha256=source.expected_source_sha256,
                start=source.start_seconds,
                seconds=source.seconds,
                model=row["model"],
                revision=row["revision"],
                count=n,
                depth=depth,
                remaining=left,
                description=f"Stop for operator review of {op} ({'simulated' if row['model'] == 'mock' else 'local'}). "
                f"Requires derive-and-retain permission. Depth {depth}/{LIMITS['depth']}, one of {left['model_calls']} remaining calls, "
                f"at most 600 worker seconds, {n * source.seconds:g} output seconds and {n * 128} MiB. No processing is authorized.",
            )
        return result
    except (HTTPException, sqlite3.Error, OSError, KeyError, TypeError, ValueError):
        return {}
