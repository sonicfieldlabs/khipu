"""Bounded data-only replay. Imported code, paths and requests are never executed."""

import base64
import copy
import re
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import catalog
from .campaigns import Campaigns, Configuration
from .evaluations import Comparison, Evaluations, Reference, Review, require
from .identity import same_workspace
from .imports import MAX_BODY, MAX_DECODED, canonical, parse
from .sources import digest

CONTRACT = "khipu/eval-package/v2"
LEGACY_CONTRACT = "khipu/eval-package/v1"
ID = r"[a-f0-9]{32}"
KINDS = ("references", "evaluations", "reviews", "comparisons")
SETTLED = {"complete", "partial", "failed", "cancelled"}


class ExportSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    campaign_ids: list[str] = Field(default_factory=list, max_length=4)
    comparison_ids: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def valid(self):
        require(bool(self.campaign_ids or self.comparison_ids), "Select campaigns or comparisons")
        for rows in (self.campaign_ids, self.comparison_ids):
            require(len(rows) == len(set(rows)), "Duplicate selection")
            require(all(re.fullmatch(ID, v) for v in rows), "Invalid selection identity")
        return self


class ExportRequest(ExportSelection):
    expected: str = Field(pattern="^[a-f0-9]{64}$")


def resources():
    # All six small CC0 conformance clips plus their definitions and license notices.
    names = {
        "recipes.json",
        "corpus.json",
        "references.json",
        "LICENSE.conformance.txt",
        "LICENSE.akouo.txt",
        "historical/LICENSE",
        "historical/LICENSE.md",
    }
    names.update(a["path"] for a in catalog.document("corpus.json")["assets"])
    names.update(
        e["response_schema"] for e in catalog.exercises()["exercises"] if e["response_schema"]
    )
    # response_schema values are relative to schemas/ in the packaged validator.
    names = {"schemas/" + n if n.endswith(".schema.json") and "/" not in n else n for n in names}
    return {
        **{n: catalog.resource(n) for n in sorted(names)},
        "manifest.json": catalog.ROOT.joinpath("manifest.json").read_bytes(),
    }


def journal(raw, identifier):
    require(len(raw) <= 8 * 1024 * 1024 and raw.endswith(b"\n"), "Invalid journal size or tail")
    state, events, previous = None, [], "0" * 64
    for sequence, line in enumerate(raw.splitlines()):
        require(sequence < 5000, "Journal event limit exceeded")
        event = parse(line)
        sha = event.pop("sha256")
        require(
            event["sequence"] == sequence
            and event["previous"] == previous
            and digest(canonical(event)) == sha,
            "Journal chain mismatch",
        )
        previous = sha
        payload = copy.deepcopy(event["payload"])
        if sequence == 0:
            require(
                event["kind"] == "frozen" and payload["id"] == identifier, "Invalid journal origin"
            )
            state = payload
            require(
                state["status"] == "frozen"
                and all(
                    t["status"] == "planned" and not t["passes"] and not t["attempts"]
                    for t in state["trials"].values()
                ),
                "Journal does not start with unexecuted trials",
            )
        else:
            require(set(payload) <= {"campaign", "trial"}, "Unsupported journal mutation")
            change = payload.get("campaign", {})
            require(set(change) <= {"status", "pause_origin"}, "Frozen plan mutation")
            state.update(change)
            if "trial" in payload:
                trial = payload["trial"]
                require(
                    trial["id"] in state["trials"]
                    and trial["spec"] == state["trials"][trial["id"]]["spec"],
                    "Trial identity or input changed",
                )
                state["trials"][trial["id"]] = trial
        events.append(dict(event, sha256=sha))
    require(
        state is not None and state["status"] in SETTLED, "Only settled campaigns can be archived"
    )
    return state, events


class MemoryArtifacts:
    """Evaluator's ordinary checks and estimator, with no persistent save operation."""

    def __init__(self, rows):
        self.rows = rows
        self.target = None

    def read(self, kind, identifier):
        require((kind, identifier) in self.rows, "Package dependency missing")
        return copy.deepcopy(self.rows[kind, identifier])

    def list(self, kind):
        return [copy.deepcopy(v) for (k, _), v in self.rows.items() if k == kind], 0

    def save(self, kind, body, key):
        row = self.read(kind, self.target)
        require(canonical(row["body"]) == canonical(body), "Recomputed evaluator artifact differs")
        return row


def validate_campaign(state, workspace, datasets=None):
    plan = state["plan"]
    require(
        state["contract"] == "khipu/benchmark-campaign/v1"
        and plan["contract"] == "khipu/benchmark-plan/v1",
        "Unsupported campaign contract",
    )
    require(
        plan["workspace"] == workspace
        and plan["evidence_class"] == "fixture"
        and plan["quality_eligible"] is False,
        "Campaign origin or evidence class mismatch",
    )
    config = Configuration.model_validate(plan["configuration"])
    require(config.deployment == "khipu-conformance-v1", "Live campaign import is not qualified")

    # Rebuild requests and input membership using installed resources, without probing or inference.
    class RecordedExecutor:
        deployment = "khipu-conformance-v1"

        def qualification(self, probe=False):
            return copy.deepcopy(plan["qualification"])

    c = Campaigns(None, workspace, executor=RecordedExecutor())
    if datasets is not None:
        c.datasets = datasets
    c.runtime_identity = plan["runtime_identity"]
    require(
        canonical(c.preview(config)["plan"]) == canonical(plan), "Campaign plan does not reproduce"
    )
    expected = {digest(canonical([state["id"], spec]))[:32]: spec for spec in plan["trials"]}
    require(set(state["trials"]) == set(expected), "Campaign membership mismatch")
    for tid, trial in state["trials"].items():
        spec = expected[tid]
        require(trial["id"] == tid and trial["spec"] == spec, "Trial binding mismatch")
        require(
            trial["status"] in {"completed", "failed", "cancelled", "unknown", "skipped"},
            "Unsettled trial",
        )
        require(
            len(trial["passes"]) <= spec["passes"]
            and len(trial["attempts"]) <= spec["passes"] * config.max_attempts,
            "Trial execution bound exceeded",
        )
        attempts = {a["id"]: a for a in trial["attempts"]}
        require(len(attempts) == len(trial["attempts"]), "Duplicate attempt")
        for index, sealed in enumerate(trial["passes"]):
            seal = dict(sealed)
            sha = seal.pop("sha256")
            require(digest(canonical(seal)) == sha, "Response seal mismatch")
            raw = base64.b64decode(seal["raw_base64"], validate=True)
            receipt = seal["receipt"]
            observation = trial["passes"][0]["receipt"]["text"] if index else None
            envelope = catalog.request_envelope(
                spec["exercise"],
                spec["variant"],
                spec["condition"],
                measured=spec["measurements"],
                observation=observation,
            )
            require(
                len(raw) <= 65536
                and digest(raw) == seal["raw_sha256"]
                and parse(raw) == receipt
                and digest(receipt["text"].encode()) == seal["text_sha256"]
                and seal["request"] == envelope
                and receipt["request_sha256"] == envelope["sha256"]
                and receipt["input_sha256"] == spec["input_sha256"]
                and receipt["deployment"] == config.deployment
                and receipt["evidence_class"] == "fixture"
                and receipt["physical_model_calls"] == 0,
                "Response/input/request attestation mismatch",
            )
            attempt = attempts.get(receipt["operation_id"])
            require(
                attempt is not None
                and attempt["status"] == "completed"
                and attempt["stage"] == index
                and attempt["request"] == envelope
                and attempt["seal_sha256"] == sha,
                "Attempt/seal mismatch",
            )
        require(
            sum(a["status"] == "completed" for a in attempts.values()) == len(trial["passes"]),
            "Completed attempt has no seal",
        )
        if trial["status"] == "completed":
            require(
                len(trial["passes"]) == spec["passes"]
                and trial["selected_response_sha256"] == trial["passes"][-1]["sha256"],
                "Completed response missing",
            )
    if state["status"] == "complete":
        require(
            all(t["status"] == "completed" for t in state["trials"].values()),
            "Complete campaign has unfinished trials",
        )


def replay(raw):
    """Verify all bytes, reconstruct journals and recompute every included score/cohort."""
    try:
        return _replay(raw)
    except HTTPException:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        raise HTTPException(422, "Malformed or unsupported Eval package") from None


def _replay(raw):
    require(len(raw) <= MAX_BODY, "Package exceeds 32 MiB")
    package = parse(raw)
    require(
        isinstance(package, dict)
        and set(package) == {"contract", "workspace", "selection", "artifacts", "sha256"},
        "Unsupported package fields",
    )
    body = {k: v for k, v in package.items() if k != "sha256"}
    require(
        package["contract"] in {CONTRACT, LEGACY_CONTRACT}
        and digest(canonical(body)) == package["sha256"],
        "Package digest or contract mismatch",
    )
    selection = ExportSelection.model_validate(package["selection"])
    require(
        isinstance(package["artifacts"], list) and len(package["artifacts"]) <= 2048,
        "Artifact count exceeds bound",
    )
    decoded, rows, campaigns, total = {}, {}, {}, 0
    required_resources = resources()
    for a in package["artifacts"]:
        require(set(a) == {"name", "sha256", "content_base64"}, "Unsupported artifact fields")
        name = a["name"]
        require(isinstance(name, str) and name not in decoded, "Duplicate artifact")
        # Names are data identifiers only. None become disk extraction paths.
        match = re.fullmatch(
            r"(campaigns|references|evaluations|reviews|comparisons)/(" + ID + r")\.(jsonl|json)",
            name,
        )
        resource_name = name.removeprefix("resources/")
        require(
            bool(match) or (name.startswith("resources/") and resource_name in required_resources),
            "Unknown artifact name",
        )
        content = base64.b64decode(a["content_base64"], validate=True)
        total += len(content)
        require(
            total <= MAX_DECODED and len(content) <= 8 * 1024 * 1024,
            "Decoded package exceeds bound",
        )
        require(digest(content) == a["sha256"], "Artifact checksum mismatch")
        decoded[name] = content
        if match:
            kind, identifier, ext = match.groups()
            require(ext == ("jsonl" if kind == "campaigns" else "json"), "Artifact type mismatch")
            if kind == "campaigns":
                campaigns[identifier] = journal(content, identifier)
                state = campaigns[identifier][0]
                require(
                    same_workspace(state["plan"]["workspace"], package["workspace"]),
                    "Campaign workspace mismatch",
                )
                validate_campaign(
                    state,
                    package["workspace"]
                    if package["contract"] == LEGACY_CONTRACT
                    else state["plan"]["workspace"],
                )
            else:
                require(len(content) <= 2 * 1024 * 1024, "Evaluator artifact exceeds bound")
                row = parse(content)
                sha = row.pop("sha256")
                require(
                    set(row) == {"id", "workspace", "created_at", "body"}
                    and row["id"] == identifier
                    and (
                        row["workspace"] == package["workspace"]
                        if package["contract"] == LEGACY_CONTRACT
                        else same_workspace(row["workspace"], package["workspace"])
                    )
                    and digest(canonical(row)) == sha,
                    "Evaluator artifact integrity mismatch",
                )
                rows[kind, identifier] = dict(row, sha256=sha)
        else:
            require(
                content == required_resources[resource_name], "Installed resource version differs"
            )
    require(
        {"resources/" + n for n in required_resources} <= set(decoded),
        "Required licensed resources missing",
    )
    require(0 < len(campaigns) <= 8, "Campaign count exceeds bound")
    require(sum(k == "comparisons" for k, _ in rows) <= 4, "Comparison count exceeds bound")
    require(
        set(selection.campaign_ids) <= set(campaigns)
        and set(selection.comparison_ids) == {i for k, i in rows if k == "comparisons"},
        "Selection membership mismatch",
    )
    memory = MemoryArtifacts(rows)
    required = set()
    pending = [("campaigns", i) for i in selection.campaign_ids] + [
        ("comparisons", i) for i in selection.comparison_ids
    ]
    while pending:
        kind, identifier = pending.pop()
        if (kind, identifier) in required:
            continue
        required.add((kind, identifier))
        if kind == "campaigns":
            require(identifier in campaigns, "Selected campaign missing")
            continue
        b = memory.read(kind, identifier)["body"]
        if kind == "comparisons":
            pending.extend(("campaigns", c) for c in b["campaign_hashes"])
            for binding in b["evaluation_bindings"]:
                pending.append(("evaluations", binding["evaluation_id"]))
                pending.extend(("reviews", r) for r in binding["reviews"])
        elif kind == "evaluations":
            pending.append(("campaigns", b["selection"]["campaign_id"]))
            if b["selection"]["reference_id"]:
                pending.append(("references", b["selection"]["reference_id"]))
        elif kind == "reviews":
            pending.append(("evaluations", b["evaluation_id"]))
        pending.extend((kind, p) for p in b.get("parents", []))
    require(
        required == set(rows) | {("campaigns", c) for c in campaigns},
        "Unselected artifacts in package",
    )
    cs = SimpleNamespace(
        workspace=package["workspace"],
        store=SimpleNamespace(root=None, read=lambda cid: copy.deepcopy(campaigns[cid])),
    )
    evaluations = Evaluations(cs)
    evaluations.store = memory
    for kind in KINDS:
        for (k, identifier), row in rows.items():
            if k != kind:
                continue
            memory.target = identifier
            b = row["body"]
            if kind in {"references", "reviews"}:
                model = Reference if kind == "references" else Review
                request = model.model_validate(
                    {
                        **{n: b[n] for n in model.model_fields if n != "idempotency_key"},
                        "idempotency_key": "replay",
                    }
                )
                (evaluations.reference if kind == "references" else evaluations.review)(request)
            elif kind == "evaluations":
                evaluations.read(identifier)
            else:
                evaluations.comparison(identifier)
                policy = b.get("comparison_policy", "human-local-v1")
                require(
                    policy in {"human-local-v1", "human-local-v2"}, "Unsupported comparison policy"
                )
                evaluator = evaluations.reader(row["workspace"], legacy=policy == "human-local-v1")
                evaluator.compare(
                    Comparison.model_validate({**b["configuration"], "idempotency_key": "replay"})
                )
    return {
        "package": package,
        "report": {
            "sha256": package["sha256"],
            "source_workspace": package["workspace"],
            "campaigns": len(campaigns),
            "counts": {k: sum(kind == k for kind, _ in rows) for k in KINDS},
            "artifacts": len(decoded),
            "decoded_bytes": total,
            "reproduction": "exact_saved_evidence_and_recomputed_statistics",
            "inference_rerun": False,
            "quality_eligible": False,
            "origin_assurance": "Checksums prove consistency, not authenticity of an imported origin",
            "comparisons": [
                {"id": i, "sha256": r["sha256"], "body": r["body"]}
                for (k, i), r in rows.items()
                if k == "comparisons"
            ],
            "campaign_details": [
                {
                    "id": cid,
                    "status": s["status"],
                    "configuration": s["plan"]["configuration"],
                    "trials": len(s["trials"]),
                    "sealed_passes": sum(len(t["passes"]) for t in s["trials"].values()),
                }
                for cid, (s, _) in campaigns.items()
            ],
        },
    }


def assemble(evaluations, selection, *, origin=None):
    files, pending = (
        {},
        [("campaigns", i) for i in selection.campaign_ids]
        + [("comparisons", i) for i in selection.comparison_ids],
    )
    while pending:
        kind, identifier = pending.pop()
        name = f"{kind}/{identifier}." + ("jsonl" if kind == "campaigns" else "json")
        if name in files:
            continue
        require(len(files) < 2000, "Dependency limit exceeded")
        if kind == "campaigns":
            state, _ = evaluations.campaigns.store.read(identifier)
            require(
                state["status"] in SETTLED and not evaluations.campaigns.is_live(identifier),
                "Wait for campaign settlement before exporting",
            )
            raw = evaluations.campaigns.store.path(identifier, "events.jsonl").read_bytes()
            require(journal(raw, identifier)[0] == state, "Campaign changed during export")
        else:
            row = evaluations.store.read(kind, identifier)
            raw = evaluations.store.path(kind, identifier).read_bytes()
            require(parse(raw) == row, "Artifact changed during export")
            b = row["body"]
            if kind == "comparisons":
                evaluations.comparison(identifier)
                pending.extend(("campaigns", cid) for cid in b["campaign_hashes"])
                for binding in b["evaluation_bindings"]:
                    pending.append(("evaluations", binding["evaluation_id"]))
                    pending.extend(("reviews", rid) for rid in binding["reviews"])
            elif kind == "evaluations":
                pending.append(("campaigns", b["selection"]["campaign_id"]))
                if b["selection"]["reference_id"]:
                    pending.append(("references", b["selection"]["reference_id"]))
            elif kind == "reviews":
                pending.append(("evaluations", b["evaluation_id"]))
            pending.extend((kind, p) for p in b.get("parents", []))
        files[name] = raw
        require(sum(len(v) for v in files.values()) <= MAX_DECODED, "Export exceeds decoded bound")
    files.update({"resources/" + n: v for n, v in resources().items()})
    body = {
        "contract": origin["contract"] if origin else CONTRACT,
        "workspace": origin["workspace"] if origin else evaluations.campaigns.workspace,
        "selection": selection.model_dump(),
        "artifacts": [
            {"name": n, "sha256": digest(raw), "content_base64": base64.b64encode(raw).decode()}
            for n, raw in sorted(files.items())
        ],
    }
    body["sha256"] = digest(canonical(body))
    raw = canonical(body)
    return raw, replay(raw)["report"]
