"""Reviewed owner-operation policy. New mutations fail closed until classified.

Paths are complete FastAPI templates, never URL substrings. The coverage test
compares this registry to the actual app (including optional owner routers).
Work includes bounded network/audio queries; Eval workers own durable admission.
Provider budgets remain enforced by the owner: admission does not grant spending.
"""

import ipaddress
import re
from dataclasses import dataclass, replace

from fastapi import HTTPException, Request
from starlette.routing import compile_path


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    effect: str
    local_only: bool = False
    selector: str | None = None
    variants: tuple[tuple[str, str], ...] = ()

    @property
    def admission(self):
        return self.effect == "work"


def ingress(request: Request) -> str:
    marked = getattr(request.state, "ingress", None)
    if marked is not None:
        return marked if marked in {"loopback", "tailnet"} else "unknown"
    try:
        return (
            "loopback"
            if request.client and ipaddress.ip_address(request.client.host).is_loopback
            else "unknown"
        )
    except ValueError:
        return "unknown"


AGENT_LABEL = re.compile(r"^[a-z][a-z0-9-]{1,30}$")


def agent_of(request: Request) -> str | None:
    """The agent a local client says it acts for (`X-Khipu-Agent`), as `agent:<label>`.

    Attribution, never authentication: saying it only lowers what an order claims (an agent's
    order is model-proposed), so any owner client may say it. A malformed label is refused."""
    label = request.headers.get("x-khipu-agent")
    if label is None:
        return None
    if not AGENT_LABEL.fullmatch(label):
        raise HTTPException(422, "X-Khipu-Agent: 2 to 31 lowercase letters, digits or hyphens")
    return "agent:" + label


def require_local(request: Request):
    if ingress(request) != "loopback":
        raise HTTPException(403, "Sensitive controls are available only on this computer")


def group(method, effect, paths, *, local_only=False):
    return tuple(
        Operation(method, "/api/owner/" + path, effect, local_only) for path in paths.split()
    )


OPERATIONS = (
    *group(
        "GET",
        "read",
        "harnesses/usage harnesses/jobs/{operation} harnesses/jobs/{operation}/answer",
        local_only=True,
    ),
    *group("POST", "cancel", "harnesses/jobs/{operation}/cancel", local_only=True),
    *group(
        "POST",
        "work",
        "harnesses/inquire harnesses/synthesize harnesses/codex/discover harnesses/codex/listen harnesses/antigravity/discover harnesses/antigravity/listen",
        local_only=True,
    ),
    *group(
        "GET",
        "read",
        "analysis/catalog analysis/processing analysis/processing/{identifier} analysis/sources/{key} analysis/embeddings/status",
        local_only=True,
    ),
    *group(
        "POST",
        "work",
        "analysis/evaluate analysis/process analysis/embeddings/{action}",
        local_only=True,
    ),
    *group(
        "POST",
        "cancel",
        "analysis/processing/{identifier}/cancel analysis/embeddings/jobs/{job_id}/cancel",
        local_only=True,
    ),
    *group("GET", "read", "research/local/recipes", local_only=True),
    *group("POST", "read", "research/local/recipes/preview", local_only=True),
    *group(
        "GET",
        "read",
        "research/local/records/{identifier} research/local/relations/{identifier}",
        local_only=True,
    ),
    *group(
        "POST",
        "cancel",
        "research/local/jobs/{identifier}/cancel research/local/jobs/{identifier}/abandon",
        local_only=True,
    ),
    *group(
        "GET",
        "read",
        "research/local/status research/local/catalog research/local/sessions/{identifier} research/local/jobs/{identifier}",
        local_only=True,
    ),
    *group("POST", "work", "research/local/read research/local/ask", local_only=True),
    *group("GET", "read", "sonicfield/status"),
    Operation(
        "POST",
        "/api/owner/sonicfield/{action}",
        "selected",
        selector="action",
        variants=tuple((name, "work") for name in ("search", "record", "page", "relations")),
    ),
    *group("GET", "read", "sources/local-observations", local_only=True),
    *group("GET", "read", "monitoring/events", local_only=True),
    *group(
        "GET",
        "read",
        "train/status train/corpus train/records train/records/{identifier} train/audio/{identifier}.wav train/accounts/{identifier}.json",
    ),
    *group(
        "POST",
        "configure",
        "train/sources train/families train/intake train/sessions train/sessions/{identifier}/turn train/sessions/{identifier}/resume train/ideas train/recipes train/reviews train/research-exposures train/previews train/index/rebuild",
    ),
    *group(
        "POST", "cancel", "train/sessions/{identifier}/cancel train/attempts/{identifier}/cancel"
    ),
    *group("POST", "reconcile", "train/attempts/{identifier}/reconcile"),
    *group("POST", "work", "train/recipes/{identifier}/start"),
    *group(
        "GET",
        "read",
        """
        inscriptions/capabilities inscriptions/providers inscriptions/providers/{provider_id}/models
        inscriptions/executions/{operation_ref} inscriptions/terms/{terms_ref}
        history/inscriptions history/inscriptions/{record_id}
        listening-profiles listening-profiles/presets listening-profiles/drafts/{document_id}
        listening-profiles/revisions/{revision_ref} station/inscriptions/settings
    """,
    ),
    *group("POST", "work", "inscriptions/execute"),
    *group("POST", "read", "history/inscriptions/{record_id}/revisit"),
    *group("POST", "configure", "listening-profiles/presets/{name} listening-profiles/revisions"),
    *group("PUT", "configure", "listening-profiles/drafts"),
    # Sensitive controls (K-02): adopting or revoking a LISTENING.md revision changes what every
    # later operation in the scope applies, and inscription sharing opens retained text to Station
    # readers. Like authorities and material terms, they are refused away from this computer.
    *group(
        "POST",
        "configure",
        "listening-profiles/adoptions listening-profiles/adoptions/{adoption_ref}/revoke",
        local_only=True,
    ),
    *group("PUT", "configure", "station/inscriptions/settings", local_only=True),
    *group("POST", "configure", "listening-profiles/authorities", local_only=True),
    *group(
        "DELETE", "configure", "listening-profiles/authorities/{authority_ref}", local_only=True
    ),
    *group("PUT", "configure", "inscriptions/terms/{terms_ref}", local_only=True),
    # Deliveries are accepted while a run is active or the transport is held: receiving audio
    # starts no work. The audio route sits behind the playback grant like every other.
    *group(
        "GET",
        "read",
        "arrivals arrivals/{identifier} arrivals/by-key/{key} arrivals/audio/{identifier}"
        " arrivals/retention",
    ),
    *group("POST", "configure", "arrivals"),
    *group("PUT", "configure", "arrivals/retention"),
    # Pools: named folders a session may hear. Reading a folder again is the folder index's
    # bounded scan, the same work as `sources/folders/refresh`.
    *group("GET", "read", "pools pools/{identifier}/files"),
    # The line: an order is held, never work; "skip" cancels the current listening.
    *group("GET", "read", "line"),
    *group("POST", "configure", "line"),
    *group("POST", "cancel", "line/skip"),
    Operation(
        "POST",
        "/api/owner/line/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("next", "configure"), ("cancel", "configure")),
    ),
    # Sessions: a preview reads owners and starts nothing; a start or a continuation is work
    # (it takes Control); a stop or a close is configuration of the session's own record.
    *group(
        "GET",
        "read",
        "sessions sessions/ceilings sessions/{identifier} sessions/{identifier}/brief",
    ),
    *group("POST", "read", "sessions/preview"),
    *group("PUT", "configure", "sessions/ceilings"),
    *group("POST", "work", "sessions/start"),
    # Orders in plain words: the local planner reads a sentence through Oída; nothing starts.
    *group("POST", "read", "direction"),
    *group("GET", "read", "sessions/presets"),
    *group("PUT", "configure", "sessions/presets/{identifier}"),
    *group("DELETE", "configure", "sessions/presets/{identifier}"),
    # Decisions of recursive sessions: read, marked, exported; exercise results kept; the local
    # planner admitted by naming a passing result. All the owner's.
    *group("GET", "read", "sessions/{identifier}/decisions decisions/admissions"),
    # The relay: its state is read; its settings and a hand by hand decide what leaves for the
    # receiver on this computer, so they are refused away from it.
    *group("GET", "read", "relay"),
    *group("PUT", "configure", "relay/settings", local_only=True),
    *group("POST", "configure", "relay/sessions/{identifier}/hand", local_only=True),
    # Reports on a session: written beside its records, never into them.
    *group("GET", "read", "sessions/{identifier}/reports"),
    *group("PUT", "configure", "sessions/{identifier}/reports/{report}"),
    *group("PUT", "configure", "decisions/{identifier}/mark decisions/admissions/local_planner"),
    *group("POST", "configure", "decisions/export decisions/exercises/results"),
    Operation(
        "POST",
        "/api/owner/sessions/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("stop", "configure"), ("continue", "work"), ("close", "configure")),
    ),
    *group("PUT", "configure", "pools/{identifier}"),
    *group("DELETE", "configure", "pools/{identifier}"),
    *group("POST", "work", "pools/{identifier}/folders/{folder}/read"),
    # Ordering a listening holds it; the transport starts it from its own tick when Khipu is
    # free. So an order is accepted while a run is active, and a held transport keeps it.
    *group("GET", "read", "queue monitoring/brief"),
    *group("POST", "configure", "queue"),
    Operation(
        "POST",
        "/api/owner/queue/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("cancel", "configure"), ("first", "configure")),
    ),
    Operation(
        "POST",
        "/api/owner/arrivals/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("dismiss", "configure"), ("restore", "configure"), ("link-note", "configure")),
    ),
    # The listener's note on an arrival: written or corrected until a human account carries it.
    *group("PUT", "configure", "arrivals/{identifier}/note"),
    *group("GET", "read", "workspaces workspaces/current"),
    *group("POST", "configure", "workspaces workspaces/{slug}/archive workspaces/{slug}/unarchive"),
    *group("PUT", "configure", "workspaces/{slug}"),
    # The supervisor owns generation changes, unsettled-work checks and leases.
    *group("POST", "lifecycle", "workspaces/{slug}/open workspaces/{slug}/restart"),
    *group(
        "POST",
        "read",
        """
        benchmark/campaigns/preview
        benchmark/datasets/preview
        benchmark/datasets/{identifier}/export/preview
        benchmark/evaluations/preview
        benchmark/evaluations/{identifier}/adjudication-preview
        benchmark/exports/preview
        benchmark/import/preview
        benchmark/packages/import/preview
        benchmark/preparation/audio/preview
        benchmark/preparation/provision/preview
        benchmark/preparation/references/preview
        benchmark/qualification/deployments
        benchmark/retention/preview
        benchmark/retrospective/preview
        benchmark/studies/preview
        benchmark/study-comparisons/preview
        benchmark/study-comparisons/{identifier}/export/preview
        benchmark/study-deployments
        benchmark/storage/repair-preview
        benchmark/templates/preview
        control/plan/preview
        control/circuit/score
        modulation/agent/validate
        modulation/preview
        sources/resolve-metadata
    """,
    ),
    Operation("HEAD", "/api/owner/station/packages/{name}/{file:path}", "read"),
    *group("HEAD", "read", "station/auditum/records/{akousma_id}", local_only=True),
    *group("GET", "read", "station/auditum/records/{akousma_id}", local_only=True),
    *group("HEAD", "read", "station/auditum/{name}", local_only=True),
    *group("GET", "read", "station/auditum/{name}", local_only=True),
    *group("POST", "work", "station/auditum/export", local_only=True),
    *group("POST", "work", "station/auditum/session-weave", local_only=True),
    *group("POST", "work", "station/auditum/germ-handoff", local_only=True),
    *group(
        "POST",
        "cancel",
        """
        acoustic/jobs/{job_id}/cancel
        control/stop
        generation/jobs/{identifier}/cancel
        reasoning/chains/{identifier}/stop
        routing/jobs/{identifier}/cancel
    """,
    ),
    *group(
        "GET",
        "read",
        """
        acoustic/status
        acoustics/catalog
        acoustics/operation/{identifier}
        benchmark/activity
        benchmark/activity/{key}
        benchmark/audio/datasets/{identifier}/{item}/{clip}
        benchmark/audio/references/{item}/{clip}
        benchmark/audio/tasks/{identifier}
        benchmark/campaigns
        benchmark/campaigns/{identifier}
        benchmark/campaigns/{identifier}/trials/{trial_id}
        benchmark/capacity
        benchmark/collections/{kind}
        benchmark/comparisons
        benchmark/comparisons/{identifier}
        benchmark/comparisons/{identifier}/evidence
        benchmark/coverage
        benchmark/datasets
        benchmark/datasets/{identifier}
        benchmark/datasets/{identifier}/presets/{exercise}
        benchmark/evaluations
        benchmark/evaluations/{identifier}
        benchmark/evaluations/{identifier}/task
        benchmark/exercises
        benchmark/historical/{identifier}/{kind}
        benchmark/import/example
        benchmark/items
        benchmark/packages
        benchmark/packages/{identifier}
        benchmark/packages/{identifier}/artifact
        benchmark/packages/{identifier}/download
        benchmark/packages/{identifier}/readiness
        benchmark/packages/{identifier}/readiness/download
        benchmark/presets
        benchmark/presets/current
        benchmark/presets/{identifier}
        benchmark/qualification
        benchmark/reference-annotations
        benchmark/reference-annotations/{identifier}
        benchmark/references/{suite}/{item}
        benchmark/retrospective/{key}/responses
        benchmark/reviews
        benchmark/reviews/{identifier}
        benchmark/rubrics
        benchmark/storage
        benchmark/status
        benchmark/studies
        benchmark/studies/{identifier}
        benchmark/studies/{identifier}/evidence
        benchmark/study-comparisons/{identifier}
        benchmark/suites
        capabilities
        control/runs/{identifier}
        control/state
        covenant
        discovery/runs/{rid}
        discovery/state
        evidence/{identifier}
        evidence/{identifier}/download/{view_id}
        evidence/{identifier}/phase/{view_id}/{other}/{other_view}
        evidence/{identifier}/views/{view_id}
        generation/audio/{key}
        generation/jobs/{identifier}
        generation/requests/{identifier}
        generation/library
        generation/memory-context
        generation/options
        generation/research/jobs/{identifier}
        generation/research/jobs/{identifier}/artifacts/{name}
        generation/research/options
        generation/simulated/sources
        generation/spectral/sources
        history
        history/executions
        history/executions/{kind}/{identifier}
        history/units
        history/{identifier}
        listening/options
        memory
        memory/{identifier}
        memory/{identifier}/stack
        memory/runs/{session_id}
        control/circuit/stations
        models
        modulation/catalog
        modulation/presets
        modulation/state
        monitoring/capabilities
        monitoring/diagnostics
        monitoring/state
        observatory
        observatory/readiness-report/{identifier}
        playback-session
        programs/state
        programs/{identifier}
        reasoning/audio-decisions
        reasoning/budget
        reasoning/chains
        reasoning/chains/{identifier}
        reasoning/chains/{identifier}/comparison
        reasoning/chains/{identifier}/circuit
        reasoning/config
        reasoning/models
        reasoning/options
        routing/config
        routing/costs
        routing/jobs/{identifier}
        routing/options
        routing/qualify/typesafe
        routing/queue
        sources/catalog
        sources/cosmo
        sources/devices
        sources/directory
        sources/directory/curated
        sources/folders
        sources/mic/{identity}/chunks/{sequence}
        sources/registered
        sources/system-output
        station/packages
        station/packages/{name}/{file:path}
        station/preview
        station/publications
        station/sessions
        station/settings
        station/status
        agents/access
        transport/agenda
        transport/snapshots
        transport/snapshots/{identifier}
        transport/state
    """,
    ),
    *group(
        "POST",
        "work",
        """
        acoustics/preview
        benchmark/datasets/audio
        benchmark/datasets/crop
        benchmark/datasets/{identifier}/export
        benchmark/exports
        benchmark/import
        benchmark/index/rebuild
        benchmark/packages/import
        benchmark/packages/index/rebuild
        benchmark/preparation/audio/save
        benchmark/preparation/provision/save
        benchmark/retrospective
        benchmark/study-comparisons/{identifier}/export
        control/run
        generation/native-relisten
        generation/render
        generation/research/run
        generation/simulated/render
        listening/run
        memory/export
        programs/start
        programs/swarm
        reasoning/chains/{identifier}/synthesize
        routing/decide
        routing/jobs
        sources/folders/refresh
        sources/mic/start
        sources/system-output/start
        sources/upload
        station/packages
        station/publications
        station/publications/prepare
    """,
    ),
    *group(
        "POST",
        "configure",
        """
        benchmark/campaigns/freeze
        benchmark/comparisons
        benchmark/datasets
        benchmark/datasets/{identifier}/references
        benchmark/evaluations
        benchmark/evaluations/{identifier}/resolve
        benchmark/imports/{key}/forget
        benchmark/packages/{identifier}/remove
        benchmark/preparation/references/save
        benchmark/reference-annotations
        benchmark/storage/repair
        benchmark/retention/remove
        benchmark/reviews
        benchmark/studies
        benchmark/studies/{identifier}/prepare
        benchmark/study-comparisons
        benchmark/templates
        control/presets
        history
        modulation/presets
        modulation/presets/{identifier}/delete
        playback-session
        programs/presets
        programs/recipes
        routing/config
        sources/registered
        station/journal/reset
        transport/agenda/save
        transport/agenda/{identifier}/disable
        transport/snapshots/save
    """,
    ),
    *group(
        "POST",
        "self_admitted",
        """
        benchmark/campaigns/{identifier}/start
        benchmark/studies/{identifier}/start
    """,
    ),
    *group(
        "POST",
        "reconcile",
        """
        control/runs/{identifier}/reconcile
        transport/actions/{identifier}/review
        transport/occurrences/{identifier}/{scheduled}/review
    """,
    ),
    *group(
        "PUT",
        "configure",
        """
        covenant
        station/settings
        agents/access
    """,
    ),
    *group(
        "DELETE",
        "configure",
        """
        playback-session
    """,
    ),
    *group(
        "PUT",
        "configure",
        """
        reasoning/audio-decisions
        reasoning/budget
        reasoning/providers/{provider_id}/credential
    """,
        local_only=True,
    ),
    *group(
        "DELETE",
        "configure",
        """
        reasoning/providers/{provider_id}/credential
    """,
        local_only=True,
    ),
    *group(
        "POST",
        "work",
        """
        reasoning/providers/{provider_id}/probe-audio
        routing/qualify/typesafe
    """,
        local_only=True,
    ),
    *group(
        "POST",
        "configure",
        """
        routing/costs/config
    """,
        local_only=True,
    ),
    *group(
        "POST",
        "reconcile",
        """
        routing/costs/{identifier}/reconcile
    """,
        local_only=True,
    ),
    *group(
        "GET",
        "work",
        """
        sources/radio/{station_id}
    """,
    ),
    Operation(
        "POST",
        "/api/owner/acoustic/{operation}",
        "selected",
        selector="operation",
        variants=(("query", "work"), ("backfill", "work")),
    ),
    Operation(
        "POST",
        "/api/owner/discovery/{action}",
        "selected",
        selector="action",
        variants=(
            ("start", "work"),
            ("pause", "control"),
            ("resume", "work"),
            ("stop", "cancel"),
            ("discard", "configure"),
            ("restore", "configure"),
            ("import", "work"),
            ("listen", "work"),
        ),
    ),
    Operation(
        "POST",
        "/api/owner/generation/models/{action}",
        "selected",
        selector="action",
        variants=(("load", "work"), ("reboot", "work")),
    ),
    Operation(
        "POST",
        "/api/owner/generation/spectral/{action}",
        "selected",
        selector="action",
        variants=(("audify", "work"), ("frame", "work")),
    ),
    Operation(
        "POST",
        "/api/owner/reasoning/{operation}",
        "selected",
        selector="operation",
        variants=(("config", "configure"), ("enable", "configure")),
    ),
    Operation(
        "POST",
        "/api/owner/sources/mic/{identity}/{action}",
        "selected",
        selector="action",
        variants=(("status", "read"), ("stop", "cancel")),
    ),
    Operation(
        "POST",
        "/api/owner/benchmark/campaigns/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(
            ("resume", "self_admitted"),
            ("pause", "control"),
            ("stop", "cancel"),
            ("reconcile", "reconcile"),
        ),
    ),
    Operation(
        "POST",
        "/api/owner/programs/{identifier}/intervene",
        "selected",
        selector="body",
        variants=(
            ("fork", "configure"),
            ("pause", "control"),
            ("resume", "work"),
            ("stop", "cancel"),
            ("redirect", "configure"),
        ),
    ),
    Operation(
        "POST",
        "/api/owner/reasoning/chains/{identifier}/intervene",
        "selected",
        selector="body",
        variants=(
            ("fork", "configure"),
            ("pause", "control"),
            ("resume", "work"),
            ("redirect", "configure"),
            ("landmark", "configure"),
        ),
    ),
    Operation(
        "POST",
        "/api/owner/transport/{action}",
        "selected",
        selector="action",
        variants=(
            ("resume", "control"),
            ("pause", "control"),
            ("stop", "cancel"),
            ("reconcile", "reconcile"),
        ),
    ),
    Operation(
        "POST",
        "/api/owner/transport/snapshots/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("rename", "configure"), ("delete", "configure"), ("duplicate", "configure")),
    ),
    Operation(
        "POST",
        "/api/owner/transport/agenda/{identifier}/{action}",
        "selected",
        selector="action",
        variants=(("enable", "configure"), ("delete", "configure")),
    ),
)
_RULES = tuple((op, compile_path(op.path)[0]) for op in OPERATIONS)


def operation_for(method: str, path: str, body_action: str | None = None):
    for op, pattern in _RULES:
        if op.method != method:
            continue
        match = pattern.fullmatch(path)
        if not match:
            continue
        if not op.selector:
            return op
        if op.selector == "body" and body_action is None:
            return op
        selected = body_action if op.selector == "body" else match.group(op.selector)
        effect = dict(op.variants).get(selected)
        if effect:
            return replace(op, effect=effect)
    return None
