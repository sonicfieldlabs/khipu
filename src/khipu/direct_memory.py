"""The direct listener has no storage capability. Khipu retains one settled account."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime

from akousma import AkousmataStore, validation_errors
from akousma.listening_context import listening_context_errors
from fastapi import HTTPException
from pydantic import Field

from .harness_listening import account
from .harness_runtime import Refused
from .model_contracts import Contract
from .source_inputs import owner_request

REPORT = "khipu.agent-report"
PASS = "khipu.direct-pass"
PASS_CONTRACT = "khipu/direct-pass/v1"
PREFIX = "akm_kh_"
ARCHIVE = "/reasoning/workspace/routing/archive/"


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def identifier(workspace_id, operation):
    return PREFIX + digest([workspace_id, operation])


class Covenant(Contract):
    id: str = Field(min_length=1, max_length=256)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


def policy(origins, audio_ms):
    """Only the excerpt length goes to the workspace policy owner."""
    if "oida" not in origins:
        raise Refused("Remembering requires the local workspace policy service")
    value = owner_request(
        origins["oida"],
        f"/policy/external-file-memory?audio_ms={audio_ms}",
        timeout=4,
        response_limit=4096,
    )
    if (
        not isinstance(value, dict)
        or value.get("contract") != "oida/external-file-memory/v1"
        or value.get("allowed") is not True
        or value.get("audio_ms") != audio_ms
        or "covenant" not in value
    ):
        raise Refused("Unverified workspace retention policy")
    if value["covenant"] is not None:
        try:
            return Covenant.model_validate(value["covenant"]).model_dump()
        except ValueError:
            raise Refused("Invalid workspace covenant reference") from None
    return None


def _validate(request, window, receipt, report):
    # Reconstruct the entire report from its qualitative claims. This also binds
    # listener, evidence, pass, recipient, categories and lack of action authority.
    target = request.target
    claims = [
        dict(
            category=f["category"],
            statement=f["claim"]["statement"],
            confidence=f["claim"]["confidence"],
        )
        for f in report["features"]
    ]
    expected = account(
        request,
        window,
        json.dumps(
            dict(claims=claims, limitations=report["limitations"]),
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        version=receipt["version"],
    )
    if (
        report != expected
        or receipt["requested"] != target.model_dump()
        or receipt["operation"] != request.operation
        or receipt["effective_model"] != target.model_id
        or receipt["audio"] != window.evidence()
        or receipt["effort"] != window.effort
        or receipt["error"]
        or receipt.get("reroutes")
        or receipt.get("provider_error")
        or receipt["completion"]
        != {"codex": "completed", "antigravity": "end_turn"}[target.harness_id]
    ):
        raise Refused("The report, packet and listening receipt disagree")


def canonical(workspace_id, request, window, receipt, report, covenant):
    """Compose Earworm 1.7, Auditum v3 and AKOÚŌ without retaining an audio object."""
    _validate(request, window, receipt, report)
    target = request.target
    rid = identifier(workspace_id, request.operation)
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    lid = report["listening_pass_id"]
    subject = report["subject_ref"]
    submitted = report["input_refs"][0]
    context = dict(
        context_policy="independent",
        context_record_refs=[],
        focus_question_sha256=hashlib.sha256(window.focus.encode()).hexdigest()
        if window.focus
        else None,
        identity_document_applied=False,
    )
    provenance = {
        "contract": PASS_CONTRACT,
        **{
            k: receipt[k]
            for k in (
                "requested",
                "effective_model",
                "model_basis",
                "version",
                "effort",
                "billing",
                "usage",
                "completion",
                "audio",
            )
        },
        "context": context,
        "source_interval_samples": [0, window.frames],
        "representation": "PCM samples repacked as WAV without source metadata",
        "report_sha256": digest(report),
        "covenant": covenant,
    }

    def unknown(reason):
        return dict(status="unknown", reason=reason)

    access = dict(
        contract="earworm/listening-access/v1",
        declaration_id="access:" + rid,
        subject_ref=subject,
        capture=unknown("A file does not establish a capture apparatus"),
        sampled_representation=dict(
            status="known",
            representation_ref=submitted,
            sample_rate_hz=window.rate,
            channels=window.channels,
            retained_band_hz=dict(lower=0, upper=window.rate / 2),
            evidence_refs=[submitted],
        ),
        model_input=unknown(
            "The submitted PCM is verified. Internal preprocessing and effective bandwidth are not observable."
        ),
        human_access=[unknown("No human listening assessment")],
    )
    declaration = dict(
        contract="earworm/listening-context/v1",
        contexts=[
            dict(
                listening_ref=lid,
                subject_ref=subject,
                recipients=report["recipients"],
                access_declaration_ref=access["declaration_id"],
                report=dict(
                    ref=report["report_id"],
                    contract=report["contract"],
                    format="structured",
                    readability=dict(status="known", value="machine_readable"),
                    human_rendering=dict(
                        status="none", reason="Only the structured report was retained"
                    ),
                ),
                renderings=[],
            )
        ],
        claims=[
            dict(
                claim_ref=f["claim"]["claim_id"],
                listening_ref=lid,
                validity=unknown("No validity interval declared"),
                retention=unknown("Subject to current owner policy"),
            )
            for f in report["features"]
        ],
    )
    decision = "retain:" + rid
    auditum = dict(
        contract="earworm/auditum/v3",
        listenings=[
            dict(
                listening_id=lid,
                listener_id=report["listener_id"],
                listener_type="agent",
                created_at=now,
                report_namespace=REPORT,
                contract=report["contract"],
                listening_pass_ref=lid,
                context_ref="#/extensions/earworm_listening_context/contexts/0",
                listening_provenance_ref=f"#/listening/{PASS}/payload",
                claim_set_ref=f"#/listening/{REPORT}/payload/features",
                route=[target.harness_id, target.provider_id, receipt["effective_model"]],
                route_decision_refs=[decision],
            )
        ],
        route_decisions=[
            dict(
                decision_id=decision,
                gate="memory",
                outcome="proceed",
                subject=subject,
                reason="The local operator requested a private account of this pass",
                decided_at=now,
                listening_id=lid,
                authority=dict(
                    mode="observe_only",
                    actor="agent:khipu",
                    granted_by="explicit local remember action",
                    requires_confirmation=True,
                    reversible=True,
                ),
            )
        ],
        honest_absences=[
            dict(
                id="absence:" + rid,
                kind="not_retained",
                subject="raw audio",
                attributed_to="agent:khipu",
                listening_id=lid,
                count=1,
                note="No audio stored with this account. Provider retention is independent.",
            )
        ],
        disagreements=[],
        actions=[],
    )
    record = dict(
        akousma_id=rid,
        schema_version="1.7.0",
        created_at=now,
        subject=subject,
        provenance=dict(
            source_type="imported",
            origin="file",
            originating_app="khipu",
            created_at=now,
            consent_status="unknown",
        ),
        listening={
            REPORT: dict(contract=report["contract"], created_at=now, payload=report),
            PASS: dict(contract=PASS_CONTRACT, created_at=now, payload=provenance),
        },
        lineage=dict(parent_akousma_ids=[], operation="listen"),
        summary=f"{target.harness_id} · {target.model_id} · {report['features'][0]['claim']['statement'][:400]}",
        tags=[target.harness_id, target.provider_id, target.model_id],
        annotations={},
        auditum=auditum,
        extensions=dict(earworm_listening_access=access, earworm_listening_context=declaration),
    )
    if covenant:
        record["covenant"] = covenant
    if validation_errors(record) or listening_context_errors(declaration, record):
        raise Refused("Invalid canonical listening account")
    return record


class Retention:
    """An explicit local request. No payload is queued for recovery or replay."""

    def __init__(self, workspace, origins, call, window, request):
        self.request = request
        self.workspace = workspace
        self.origins = origins
        self.call = call
        self.window = window
        self.root = workspace.paths["akousmata"]
        self.covenant = policy(origins, call.audio_ms)
        self.check_path()

    def check_path(self):
        if (
            self.root.resolve() != self.workspace.root / "akousmata"
            or (self.root / "index.sqlite").is_symlink()
        ):
            raise Refused("Invalid workspace memory location")

    def check(self):
        self.check_path()
        if policy(self.origins, self.call.audio_ms) != self.covenant:
            raise Refused("Workspace covenant changed during listening")

    def save(self, receipt, report, cancelled):
        try:
            record = canonical(
                self.workspace.id, self.call, self.window, receipt, report, self.covenant
            )
            rid = record["akousma_id"]
            self.check_path()
            with AkousmataStore(self.root) as store, store.conn:
                store.conn.execute("BEGIN IMMEDIATE")
                if store.get(rid) is not None or store.forgotten(rid):
                    raise Refused("An account or forgetting receipt already exists")
                self.check()
                if cancelled():
                    raise Refused("No longer admitted")
                store.put(record, commit=False)
                if store.get(rid) != record or cancelled():
                    raise Refused("Unconfirmed account")
            bind(self.request, record)
            return rid
        except (
            HTTPException,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            OSError,
            sqlite3.Error,
        ):
            raise Refused(
                "Provider turn settled. Memory was not confirmed. Inspect the job without replaying it."
            ) from None


def current_link(workspace, origins, receipt):
    """A settlement is evidence of usage, never authority to disclose a saved report."""
    rid = identifier(workspace.id, receipt["operation"])
    try:
        record = current_records(workspace, origins, [rid]).get(rid)
        if record is not None:
            proof = record["listening"][PASS]["payload"]
            if all(
                proof[k] == receipt[k] for k in ("requested", "audio", "effective_model", "effort")
            ):
                return dict(record_id=rid)
    except HTTPException:
        pass
    return dict(record_id=None)


def current_records(workspace, origins, ids):
    """Verify a bounded local read against the archive's current policy *and* digest."""
    from contextlib import closing

    from .observatory_export import ReadOnlyStore

    if not ids or not workspace or "oida" not in origins:
        return {}
    try:
        with closing(ReadOnlyStore(workspace.paths["akousmata"]).conn) as db:
            rows = db.execute(
                "SELECT akousma_id,record FROM akousmata WHERE originating_app='khipu' AND akousma_id IN ("
                + ",".join("?" for _ in ids)
                + ")",
                ids,
            )
            records = {k: json.loads(raw) for k, raw in rows if k.startswith(PREFIX)}
        if not records:
            return {}
        value = owner_request(
            origins["oida"],
            ARCHIVE + "digests",
            data=json.dumps(dict(ids=list(records))).encode(),
            timeout=5,
            response_limit=128 * 1024,
        )
        if value["contract"] != "oida/archive-digests/v1":
            raise ValueError()
        allowed = {}
        for rid, record in records.items():
            view = value["views"].get(rid) or {}
            if view.get("state") != "available" or view.get("record_sha256") != digest(record):
                continue
            proof = record["listening"][PASS]["payload"]
            report = record["listening"][REPORT]["payload"]
            if (
                record["akousma_id"] == rid
                and proof["contract"] == PASS_CONTRACT
                and proof["report_sha256"] == digest(report)
            ):
                allowed[rid] = record
        return allowed
    except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(423, "Cannot verify current listening records") from None


def reader(request):
    """Only the local operator can opt into and read direct accounts."""
    from .operation_policy import agent_of, ingress

    workspace = getattr(request.app.state, "direct_workspace", None)
    if workspace and ingress(request) == "loopback" and not agent_of(request):
        return workspace
    return None


def require_reader(request, rid):
    if rid.startswith(PREFIX) and not reader(request):
        raise HTTPException(403, "Direct accounts require the local workspace operator")


def bind(request, record):
    """Keep a digest on this response only. Recheck after all slower owner reads."""
    rid = record["akousma_id"]
    if rid.startswith(PREFIX):
        request.scope.setdefault("state", {}).setdefault("direct_records", {})[rid] = digest(record)


def ensure_current(workspace, origins, expected):
    current = current_records(workspace, origins, list(expected))
    if {rid: digest(record) for rid, record in current.items()} != expected:
        raise HTTPException(423, "Listening record access changed before delivery")


def direct_card(record):
    from akousmata_app.records import card

    provenance = record["listening"][PASS]["payload"]
    audio = provenance["audio"]
    return dict(
        card(record),
        duration_seconds=audio["frames"] / audio["sample_rate"],
        harness_id=provenance["requested"]["harness_id"],
        provider_id=provenance["requested"]["provider_id"],
        model_id=provenance["effective_model"],
    )


def _ordered(row):
    return row.get("created_at") or "", row["akousma_id"]


def combined_page(fetch, offset, limit, oldest_first=False):
    """Partition two sorted owner streams at the requested rank, without loading history."""

    def pair(app, n):
        rows = fetch(app, max(n - 1, 0), 2)
        if not n:
            return None, next(iter(rows), None)
        return (rows + [None, None])[:2]

    def earlier(left, right):
        return (
            _ordered(left) < _ordered(right) if oldest_first else _ordered(left) > _ordered(right)
        )

    # i and j are the number of entries skipped in each stream. Neither
    # skipped tail can follow the other stream's next visible item.
    if offset and not fetch("khipu", 0, 1):
        return fetch("oida", offset, limit)
    lo, hi = 0, offset
    while lo < hi:
        i = (lo + hi) // 2
        prev, _ = pair("khipu", offset - i)
        _, nxt = pair("oida", i)
        if not prev or (nxt and earlier(nxt, prev)):
            lo = i + 1
        else:
            hi = i
    rows = fetch("oida", lo, limit) + fetch("khipu", offset - lo, limit)
    return sorted(rows, key=_ordered, reverse=not oldest_first)[:limit]


def private_page(
    call, workspace, origins, request, *, limit, offset=0, oldest_first=False, **filters
):
    from urllib.parse import urlencode

    def fetch(producer, start, count):
        path = "/api/records?" + urlencode(
            dict(
                app_filter=producer,
                accountable="true",
                limit=count,
                offset=start,
                oldest_first=str(oldest_first).lower(),
                **filters,
            )
        )
        rows = call(path)["records"]
        if not isinstance(rows, list) or any(
            not isinstance(row, dict)
            or row.get("originating_app") != producer
            or not isinstance(row.get("akousma_id"), str)
            for row in rows
        ):
            raise HTTPException(502, "Invalid archive page")
        return rows[:count]

    # Consume the same number of *source* rows even when some are withheld.
    page = combined_page(fetch, offset, limit + 1, oldest_first)
    rows = page[:limit]
    ids = [r["akousma_id"] for r in rows if r["originating_app"] == "khipu"]
    allowed = current_records(workspace, origins, ids)
    cards = []
    for row in rows:
        rid = row["akousma_id"]
        if row["originating_app"] == "oida":
            cards.append(
                dict(row, harness_id="oida")
                if "agent" in (row.get("listener_types") or [])
                else row
            )
        elif rid in allowed:
            bind(request, allowed[rid])
            cards.append(direct_card(allowed[rid]))
    return cards, len(page) > limit


def recent_cards(call, workspace, origins, limit, *, request=None):
    """The extra stream is absent from agent, remote and non-workspace feeds."""
    if not workspace:
        return []
    rows = call(f"/api/records?app_filter=khipu&accountable=true&limit={limit}")["records"]
    ids = [row["akousma_id"] for row in rows[:limit] if row.get("originating_app") == "khipu"]
    records = current_records(workspace, origins, ids).values()
    if request is not None:
        for record in records:
            bind(request, record)
    return [direct_card(r) for r in records]


def merge_cards(local, direct, limit):
    if not direct:
        return local[:limit]
    return sorted([*local, *direct], key=_ordered, reverse=True)[:limit]
