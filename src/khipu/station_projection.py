"""Khipu's retained receipts as one typed stream for the Listening Station.

The Listening Station is a separate player. It shows what Khipu is doing and
replays what Khipu retained, and it reads nothing but what Khipu shares. This
module is the translation: pure functions from the receipts Khipu already keeps
(runs and their steps, programs and their events, Swarms, attention paths,
discoveries, operation receipts, and the record and sound lists Khipu already
reads) into ``telar/station-event/v1`` events.

The same functions serve both of the Station's modes. Run incrementally over the
live stores they feed a journal (Live); run over one execution's receipts they
produce that execution's complete timeline (Historical).

Rules this module does not bend:

* **Events carry no content.** Ids, kinds, statuses, clocks and typed facts only.
  Summaries, tags, labels, reasons and claim text are named by ``content_ref`` and
  resolved at read time, under the owners' current visibility, so a record that is
  withheld later loses its text without any stored event being rewritten.
* **Clocks keep their names.** An event's ``clock`` is the native clock its receipt
  recorded. When a receipt records none, ``clock`` is null and ``order_at`` says
  which other clock placed it, with ``order_basis`` saying so.
* **Absence and failure are states.** A failed run, a refused decision, a stopped
  program is emitted as what it is. Nothing is omitted to make a trace look clean.
* **Reconstruction is labelled.** An event rebuilt from a retained receipt is
  ``reconstructed_from_receipt``; one the live projector saw change is
  ``observed_live``; one computed from other events is ``deterministic_derived``.
  What a receipt does not keep, such as a stage start other than the latest, is
  not invented.
* **Deterministic identity.** An event's id is a hash of what it is about, never of
  when it was read, so projecting the same receipts twice gives the same events.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath

CONTRACT_EVENT = "telar/station-event/v1"
# This application's owner value inside telar/station-event/v1. It is a contract
# value, part of every event id, and stays "telar" after the Khipu rename; readers
# display it as Khipu.
STATION_OWNER = "telar"
# Provenance labels inside telar/station-event/v1 events are part of each event id and
# the journal re-projects by id, so they keep the wording under which they were first
# journaled. Renaming them needs a new event contract, not a product rename.
READ_THROUGH = "read through Telar"
CONTRACT_TIMELINE = "telar/station-timeline/v1"
CONTRACT_SESSIONS = "telar/station-sessions/v1"

FAMILIES = (
    "signal",
    "listening",
    "processing",
    "reasoning",
    "routing",
    "memory",
    "graph",
    "sounding",
    "program",
    "swarm",
    "modulation",
    "transport",
)
BASES = ("observed_live", "reconstructed_from_receipt", "deterministic_derived")
CLOCK_KINDS = ("execution", "capture", "pass", "ingestion", "observation", "source")
ORDER_BASES = ("native_clock", "parent_clock", "derived_from_related_receipt")
SESSION_KINDS = ("run", "loop", "chain", "swarm", "attention", "discovery", "session")

#: Which family a run stage belongs to. A queue is waiting for shared hardware.
STAGE_FAMILY = {
    "queue": "processing",
    "source": "signal",
    "listening": "listening",
    "memory": "memory",
    "retrieval": "memory",
    "reasoning": "reasoning",
    "generation": "sounding",
    "generation_review": "listening",
}
ACTIVE = {"running", "paused", "pausing", "stopping"}
ROUTING_DECISION = "oida/routing-decision/v1"

#: Where each receipt family lives, relative to a workspace root. These are the
#: on-disk addresses kept from an earlier name of this application.
STORES = {
    "runs": ("station/control/control.sqlite3", "runs"),
    "programs": ("station/control/programs.sqlite3", "programs"),
    "swarms": ("station/control/programs.sqlite3", "swarms"),
    "chains": ("station/situated/chains.sqlite3", "chains"),
    "discoveries": ("station/discovery/discovery.sqlite3", "runs"),
    "operations": ("station/monitoring/operations.sqlite3", "operations"),
    # Listening sessions and the reports written on them, beside Control's own store.
    "listening_sessions": ("station/control/sessions.sqlite3", "sessions"),
    "reports": ("station/control/sessions.sqlite3", "reports"),
}

CANNOT_ESTABLISH = [
    "A run keeps only its latest stage start; earlier stage starts are absent, not inferred.",
    "Events that share a clock are ordered by a stable tie-break, not by execution order.",
    "Graph events are placed by the clocks of related receipts; the layout of a graph is not evidence.",
    "Content (summaries, tags, labels, reasons, claim text) is resolved at read time and may be withheld.",
    "A shared or reused analysis is one analysis, not independent corroboration.",
    "A generated sound listened to afterwards is a new subject, not corroboration of its source.",
]


# ── small, strict helpers ────────────────────────────────────────────────────


def leaf(value) -> str | None:
    """A model or file identity reduced to its last path component."""
    if not isinstance(value, str) or not value:
        return None
    name = value
    if "/" in value or "\\" in value:
        name = PureWindowsPath(value).name if "\\" in value else PurePosixPath(value).name
    return name[:200] or None


def clock_value(value) -> str | None:
    """A present, parseable ISO timestamp, kept verbatim; anything else is None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _int(value) -> int | None:
    return value if type(value) is int else None


def _str(value, size=120) -> str | None:
    return value[:size] if isinstance(value, str) and value else None


def _compact(value: dict) -> dict:
    return {k: v for k, v in value.items() if v is not None and v != [] and v != {}}


def sound_alias(value) -> str | None:
    """An opaque identity for a GERM sound.

    Native sound ids can embed a slug of the generation prompt, which is text
    derived from listening accounts. Events name sounds by this alias; the read
    path maps it back under current visibility.
    """
    if not isinstance(value, str) or not value:
        return None
    return "snd_" + hashlib.sha256(value.encode()).hexdigest()[:20]


OUTPUT_KINDS = {"generated", "output"}
INPUT_KINDS = {"recording", "upload", "import", "discovery"}


def sound_role(kind) -> str:
    """Which side of a listening a GERM library sound is on, from GERM's own kind.

    ``generated`` (a generation provider made it) and ``output`` (GERM processing
    made it) are sounds the stack made; ``recording``, ``upload``, ``import`` and
    ``discovery`` are sounds that came in, and can be a listening's retained input.
    Anything else is ``other`` and is never served as either.
    """
    return "output" if kind in OUTPUT_KINDS else "input" if kind in INPUT_KINDS else "other"


def research_alias(identifier: str) -> str:
    """The Station's name for an Oída research sample; never its path."""
    return sound_alias("research:" + identifier)


def research_sample_events(
    sample: dict, *, basis: str, observed_at: str | None = None
) -> list[dict]:
    """An Oída research sample: the exact input a radio listening heard, kept locally for a while."""
    sid = research_alias(sample["id"])
    record = sample.get("record_id")
    return [
        event(
            "sounding",
            "sounding.available",
            clock_at=sample.get("retained_at"),
            subject={"owner": "oida", "kind": "sound", "id": sid},
            basis=basis,
            store=f"oida research samples ({READ_THROUGH})",
            locator=f"research-samples[alias={sid}]",
            actor=_actor("listener"),
            refs={"sound": sid, "records": [record] if isinstance(record, str) else []},
            facts={
                "sound_kind": "research_sample",
                "sound_role": "input",
                "audience": "local",
                "expires_at": _str(sample.get("expires_at"), 40),
                "sample_rate": _int(sample.get("sample_rate")),
                "channels": _int(sample.get("channels")),
                "sha256": _str(sample.get("sha256"), 64),
            },
            observed_at=observed_at,
        )
    ]


def graph_id(value) -> str | None:
    """A graph node id with any embedded sound identity aliased."""
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("sound:"):
        return "sound:" + sound_alias(value[len("sound:") :])
    return value


def routing_ids(value) -> list[str]:
    """Ids of retained routing decisions inside a receipt, for read-time disclosure."""
    found: set[str] = set()

    def visit(item):
        if isinstance(item, dict):
            if item.get("contract") == ROUTING_DECISION and isinstance(item.get("id"), str):
                found.add(item["id"])
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return sorted(found)


def event(
    family: str,
    kind: str,
    *,
    subject: dict,
    basis: str,
    store: str,
    locator: str,
    clock_at: str | None = None,
    clock_kind: str = "execution",
    order_at: str | None = None,
    order_basis: str | None = None,
    status: str | None = None,
    actor: dict | None = None,
    refs: dict | None = None,
    facts: dict | None = None,
    content_ref: dict | None = None,
    discriminator: str = "",
    observed_at: str | None = None,
) -> dict:
    if family not in FAMILIES:
        raise ValueError(f"unknown station family {family!r}")
    if basis not in BASES:
        raise ValueError(f"unknown station basis {basis!r}")
    if clock_kind not in CLOCK_KINDS:
        raise ValueError(f"unknown clock kind {clock_kind!r}")
    clock_at = clock_value(clock_at)
    if clock_at:
        order_at, order_basis = clock_at, "native_clock"
    else:
        order_at = clock_value(order_at)
        order_basis = order_basis if order_at else None
    if order_basis is not None and order_basis not in ORDER_BASES:
        raise ValueError(f"unknown order basis {order_basis!r}")
    identity = json.dumps(
        [
            family,
            kind,
            subject.get("owner"),
            subject.get("kind"),
            subject.get("id"),
            clock_at,
            discriminator,
        ],
        separators=(",", ":"),
    )
    return _compact(
        {
            "contract": CONTRACT_EVENT,
            "id": "ev_" + hashlib.sha256(identity.encode()).hexdigest()[:24],
            "family": family,
            "kind": kind,
            "actor": _compact(actor or {}) or None,
            "subject": subject,
            "refs": _compact(refs or {}) or None,
            "clock": {"kind": clock_kind, "at": clock_at} if clock_at else None,
            "order_at": order_at,
            "order_basis": order_basis,
            "observed_at": observed_at,
            "basis": basis,
            "status": _str(status, 40),
            "facts": _compact(facts or {}) or None,
            "content_ref": content_ref,
            "evidence": {"store": store, "locator": locator},
        }
    )


def _score_facts(options: dict) -> dict:
    """A circuit score's digests, when the run's circuit names the score that set it."""
    circuit = options.get("circuit") if isinstance(options.get("circuit"), dict) else {}
    score = circuit.get("score") if isinstance(circuit.get("score"), dict) else {}
    hexes = {
        "score_sha256": score.get("score_sha256"),
        "score_orientation_sha256": score.get("orientation_sha256"),
        "score_policy_sha256": score.get("policy_sha256"),
    }
    return {
        k: v for k, v in hexes.items() if isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
    }


def _actor(role, lane=None, provider=None, model=None) -> dict:
    deployment = _compact({"provider": leaf(provider), "model": leaf(model)})
    return _compact({"role": role, "lane": lane, "deployment": deployment or None})


# ── one receipt family at a time ─────────────────────────────────────────────


def run_events(
    run: dict,
    *,
    basis: str,
    lane: str | None = None,
    program: str | None = None,
    swarm: str | None = None,
    observed_at: str | None = None,
) -> list[dict]:
    rid = run["id"]
    store = STORES["runs"][0]
    at = f"runs[id={rid}]"
    subject = {"owner": STATION_OWNER, "kind": "run", "id": rid}
    options = run.get("options") if isinstance(run.get("options"), dict) else {}
    source = options.get("source") if isinstance(options.get("source"), dict) else {}
    results = run.get("results") if isinstance(run.get("results"), dict) else {}
    created = run.get("created_at")
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    refs = {"run": rid, "program": program, "swarm": swarm}
    out = [
        event(
            "signal",
            "run.admitted",
            clock_at=created,
            locator=at,
            status="admitted",
            actor=_actor("listener", lane),
            refs=refs,
            facts={
                "source_kind": _str(source.get("kind"), 40),
                "route_preset": _str(source.get("route_preset"), 60),
                "listening_mode": _str(source.get("listening_mode"), 60),
                "window_seconds": source.get("seconds")
                if isinstance(source.get("seconds"), (int, float))
                else None,
                "retention_mode": _str(
                    options.get("retention_mode") or source.get("retention_mode"), 40
                ),
                "reasoning": options.get("reasoning")
                if isinstance(options.get("reasoning"), bool)
                else None,
                "initiator_class": _str(run.get("initiator_class"), 60),
                # What set the run: its options' digest, and a circuit score's three digests when
                # one set it. Digests only; the options themselves never enter an event.
                "options_sha256": hashlib.sha256(
                    json.dumps(
                        options, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                    ).encode()
                ).hexdigest()
                if options
                else None,
                **_score_facts(options),
            },
            content_ref={"kind": "run_source", "id": rid},
            **base,
        )
    ]
    steps = run.get("steps") if isinstance(run.get("steps"), list) else []
    last_step_at = created
    # What the owner says the run's own listening took (oida/listen-timings/v1), beside the
    # stage's latency, which counts the acquisition of the window too.
    timings = (
        (run.get("results") or {}).get("listening_timings")
        if isinstance(run.get("results"), dict)
        else None
    )
    timings = timings if isinstance(timings, dict) else {}
    generated = next(
        (
            row.get("ms")
            for row in timings.get("stages") or []
            if isinstance(row, dict) and row.get("stage") == "generate"
        ),
        None,
    )
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        stage = _str(step.get("stage"), 40) or "unknown"
        heard = (
            {"listen_ms": _int(timings.get("total_ms")), "generate_ms": _int(generated)}
            if stage == "listening"
            else {}
        )
        out.append(
            event(
                STAGE_FAMILY.get(stage, "processing"),
                "run.stage_completed",
                clock_at=step.get("at"),
                order_at=last_step_at,
                order_basis="parent_clock",
                locator=f"{at}.steps[{index}]",
                status="complete",
                actor=_actor("listener", lane),
                refs=refs,
                facts={"stage": stage, "latency_ms": _int(step.get("latency_ms")), **heard},
                content_ref={"kind": "run_step_detail", "id": rid, "index": index},
                discriminator=f"{index}:{stage}",
                **base,
            )
        )
        last_step_at = clock_value(step.get("at")) or last_step_at
    if run.get("status") in ACTIVE and run.get("stage"):
        stage = _str(run.get("stage"), 40)
        out.append(
            event(
                STAGE_FAMILY.get(stage, "processing"),
                "run.stage_started",
                clock_at=run.get("stage_started_at"),
                order_at=last_step_at,
                order_basis="parent_clock",
                locator=f"{at}.stage",
                status=run.get("status"),
                actor=_actor("listener", lane),
                refs=refs,
                facts={"stage": stage, "waiting": bool(run.get("waiting_for"))},
                discriminator=f"started:{stage}",
                **base,
            )
        )
    listening_at = (
        next(
            (
                clock_value(s.get("at"))
                for s in steps
                if isinstance(s, dict) and s.get("stage") == "listening"
            ),
            None,
        )
        or last_step_at
    )
    record = results.get("record_id")
    if isinstance(record, str) and record:
        passes = [p for p in results.get("pass_provenance") or [] if isinstance(p, dict)]
        first = passes[0] if passes else {}
        out.append(
            event(
                "listening",
                "listening.account_retained",
                clock_at=results.get("record_created_at"),
                clock_kind="ingestion",
                order_at=listening_at,
                order_basis="parent_clock",
                locator=f"{at}.results.record_id",
                status="retained",
                actor=_actor("route", lane, first.get("provider"), first.get("model")),
                refs={**refs, "record": record},
                facts={
                    "passes": len(passes),
                    "models": sorted({m for m in (leaf(p.get("model")) for p in passes) if m}),
                    "listening_count": _int(results.get("listening_count")),
                    "absence_count": _int(results.get("absence_count")),
                },
                content_ref={"kind": "record_summary", "id": record},
                **base,
            )
        )
    shared = results.get("analysis_receipt")
    if isinstance(shared, dict) and shared.get("reused"):
        out.append(
            event(
                "listening",
                "listening.analysis_reused",
                order_at=listening_at,
                order_basis="parent_clock",
                locator=f"{at}.results.analysis_receipt",
                status="reused",
                actor=_actor("listener", lane),
                refs={**refs, "producer_run": _str(shared.get("producer_run_id"), 100)},
                facts={"independent_corroboration": False},
                **base,
            )
        )
    retrieval = results.get("acoustic_retrieval")
    if isinstance(retrieval, dict) and isinstance(retrieval.get("results"), list):
        hits = [r for r in retrieval["results"] if isinstance(r, dict)]
        out.append(
            event(
                "memory",
                "memory.acoustic_hypothesis",
                order_at=listening_at,
                order_basis="parent_clock",
                locator=f"{at}.results.acoustic_retrieval",
                status="inferred",
                actor=_actor("route", lane),
                refs={
                    **refs,
                    "records": sorted(
                        {h["record_id"] for h in hits if isinstance(h.get("record_id"), str)}
                    ),
                },
                facts={"candidates": len(hits), "claim_kind": "inferred"},
                **base,
            )
        )
    generation_at = (
        next(
            (
                clock_value(s.get("at"))
                for s in steps
                if isinstance(s, dict) and s.get("stage") == "generation"
            ),
            None,
        )
        or last_step_at
    )
    for index, ticket in enumerate(results.get("generation_jobs") or []):
        if not isinstance(ticket, dict):
            continue
        out.append(
            event(
                "sounding",
                "sounding.job_submitted",
                clock_at=ticket.get("created_at"),
                order_at=generation_at,
                order_basis="parent_clock",
                locator=f"{at}.results.generation_jobs[{index}]",
                status=ticket.get("status"),
                actor=_actor("generator", lane, ticket.get("provider"), ticket.get("model")),
                refs={**refs, "job": _str(ticket.get("job_id"), 100)},
                facts={"mode": _str(ticket.get("mode"), 40)},
                discriminator=str(ticket.get("job_id") or index),
                **base,
            )
        )
    for index, sound in enumerate(results.get("sounds") or []):
        if not isinstance(sound, dict) or not isinstance(sound.get("sound_id"), str):
            continue
        out.append(
            event(
                "sounding",
                "sounding.rendered",
                clock_at=sound.get("created_at"),
                order_at=generation_at,
                order_basis="parent_clock",
                locator=f"{at}.results.sounds[{index}]",
                status="rendered",
                actor=_actor("generator", lane, sound.get("provider"), sound.get("model")),
                refs={
                    **refs,
                    "sound": sound_alias(sound["sound_id"]),
                    "records": sorted(
                        {m for m in sound.get("memory_ids") or [] if isinstance(m, str)}
                    ),
                    "parents": sorted(
                        {sound_alias(p) for p in sound.get("parents") or [] if isinstance(p, str)}
                    ),
                },
                facts={
                    "duration_seconds": sound.get("duration")
                    if isinstance(sound.get("duration"), (int, float))
                    else None,
                    "sound_kind": _str(sound.get("kind"), 40),
                    "sound_role": sound_role(sound.get("kind")),
                    "audio_key": sound.get("key") if isinstance(sound.get("key"), str) else None,
                },
                content_ref={"kind": "sound_title", "id": sound_alias(sound["sound_id"])},
                discriminator=sound_alias(sound["sound_id"]),
                **base,
            )
        )
    review = results.get("generation_review")
    if isinstance(review, dict) and (review.get("record_id") or review.get("status")):
        out.append(
            event(
                "listening",
                "listening.generated_review",
                order_at=last_step_at,
                order_basis="parent_clock",
                locator=f"{at}.results.generation_review",
                status=review.get("status"),
                actor=_actor("route", lane),
                refs={
                    **refs,
                    "record": _str(review.get("record_id"), 100),
                    "parent_record": _str(review.get("parent_record_id"), 100),
                },
                facts={"independent_corroboration": False, "new_subject": True},
                content_ref={"kind": "record_summary", "id": review["record_id"]}
                if isinstance(review.get("record_id"), str)
                else None,
                **base,
            )
        )
    status = run.get("status")
    if status not in ACTIVE:
        out.append(
            event(
                "transport",
                f"run.{status}"
                if isinstance(status, str) and status.isidentifier()
                else "run.ended",
                clock_at=run.get("updated_at"),
                order_at=last_step_at,
                order_basis="parent_clock",
                locator=f"{at}.status",
                status=status,
                actor=_actor("listener", lane),
                refs=refs,
                facts={
                    "has_error": bool(run.get("error")),
                    "recovered": bool(run.get("recovery_receipts")),
                },
                content_ref={"kind": "run_error", "id": rid} if run.get("error") else None,
                **base,
            )
        )
    return out


def program_events(
    program: dict, *, basis: str, lane: str | None = None, observed_at: str | None = None
) -> list[dict]:
    pid = program["id"]
    plan = program.get("plan") if isinstance(program.get("plan"), dict) else {}
    kind = plan.get("kind") if plan.get("kind") in {"loop", "chain"} else "program"
    store = STORES["programs"][0]
    at = f"programs[id={pid}]"
    subject = {"owner": STATION_OWNER, "kind": kind, "id": pid}
    swarm = _str(program.get("swarm_id"), 100)
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    refs = {"program": pid, "swarm": swarm}
    actor = _actor("coordinator", lane)
    created = program.get("created_at")
    out = [
        event(
            "program",
            "program.started",
            clock_at=created,
            locator=at,
            status="started",
            actor=actor,
            refs={**refs, "parent_program": _str(plan.get("parent_id"), 100)},
            facts={
                "program_kind": kind,
                "cycles_planned": _int(plan.get("cycles")),
                "steps_planned": len(plan["steps"])
                if isinstance(plan.get("steps"), list)
                else None,
                "role": _str(plan.get("role"), 60),
                "allow_generation": plan.get("allow_generation")
                if isinstance(plan.get("allow_generation"), bool)
                else None,
                "modulated": bool(plan.get("modulation")),
            },
            content_ref={"kind": "program_name", "id": pid},
            **base,
        )
    ]
    for index, item in enumerate(program.get("events") or []):
        if not isinstance(item, dict):
            continue
        family_name = _str(item.get("type"), 40) or "unknown"
        facts = {
            "event_family": family_name,
            "cycle": _int(item.get("cycle")),
            "step": _int(item.get("step")),
            "index_convention": "unknown",
        }
        if family_name == "modulation":
            applied = [a for a in item.get("applied") or [] if isinstance(a, dict)]
            skipped = [s for s in item.get("skipped") or [] if isinstance(s, dict)]
            facts.update(
                applied=len(applied),
                skipped=len(skipped),
                destinations=sorted(
                    {d for d in (_str(a.get("destination"), 80) for a in applied) if d}
                ),
            )
            family, kind_name = "modulation", "modulation.applied"
        else:
            family, kind_name = (
                "program",
                "program.step" if family_name == "run" else "program.event",
            )
        out.append(
            event(
                family,
                kind_name,
                clock_at=item.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.events[{index}]",
                status=item.get("status"),
                actor=actor,
                refs={
                    **refs,
                    "run": _str(item.get("run_id"), 100),
                    "record": _str(item.get("record_id"), 100),
                },
                facts=facts,
                discriminator=f"{index}:{family_name}",
                **base,
            )
        )
    status = program.get("status")
    if status not in ACTIVE:
        out.append(
            event(
                "program",
                "program.ended",
                clock_at=program.get("updated_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.status",
                status=status,
                actor=actor,
                refs=refs,
                facts={
                    "cycle": _int(program.get("cycle")),
                    "step": _int(program.get("step")),
                    "runs": len(program.get("run_ids") or []),
                    "has_stopping_reason": bool(program.get("stopping_reason")),
                },
                content_ref={"kind": "program_stopping_reason", "id": pid}
                if program.get("stopping_reason")
                else None,
                **base,
            )
        )
    return out


def _source_kind(source) -> str:
    """A move's source as a kind: never a file's path or a pool's folder."""
    text = str(source or "")
    if text.startswith("radio:"):
        return "radio"
    if text.startswith("input:"):
        return "input"
    if text.startswith("arrival:"):
        return "remote"
    return "file"


def listening_session_events(
    session: dict, reports: list[dict], *, basis: str, lane: str | None = None
) -> list[dict]:
    """A listening session as the Station reads it: its start, each move (a window heard, by
    the run that heard it), the final reports written on it, and its end. A move names its
    source by kind (a station also by its registry id); a file's path or name never travels."""
    sid = session["id"]
    store = STORES["listening_sessions"][0]
    at = f"sessions[id={sid}]"
    subject = {"owner": STATION_OWNER, "kind": "session", "id": sid}
    base = dict(subject=subject, basis=basis, store=store)
    actor = _actor("coordinator", lane)
    order = session.get("order") if isinstance(session.get("order"), dict) else {}
    sources = order.get("sources") if isinstance(order.get("sources"), dict) else {}
    timing = order.get("timing") if isinstance(order.get("timing"), dict) else {}
    recursion = order.get("recursion") if isinstance(order.get("recursion"), dict) else {}
    origin = session.get("origin") if isinstance(session.get("origin"), dict) else {}
    created = session.get("started_at")
    out = [
        event(
            "program",
            "session.started",
            clock_at=created,
            locator=at,
            status="started",
            actor=actor,
            refs={"session": sid},
            facts={
                "timing": _str(timing.get("form"), 20),
                "hours": timing.get("hours")
                if isinstance(timing.get("hours"), (int, float))
                else None,
                "sounds": _int(timing.get("sounds")),
                "stations": len((sources.get("radio") or {}).get("stations") or [])
                if isinstance(sources.get("radio"), dict)
                else 0,
                "pools": len(sources.get("pools") or []),
                "inputs": len(sources.get("inputs") or []),
                "recursion": recursion.get("enabled") is True,
                "decider": _str(recursion.get("decider"), 60)
                if recursion.get("enabled") is True
                else "fixed",
                "ordered_by": "agent" if origin.get("agent") else "person",
            },
            content_ref={"kind": "session_title", "id": sid},
            **base,
        )
    ]
    for index, move in enumerate(session.get("moves") or []):
        if not isinstance(move, dict):
            continue
        kind = _source_kind(move.get("source"))
        out.append(
            event(
                "program",
                "session.move",
                clock_at=move.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.moves[{index}]",
                status=move.get("status"),
                actor=actor,
                refs={
                    "session": sid,
                    "run": _str(move.get("run"), 100),
                    "record": _str(move.get("record"), 100),
                },
                facts={
                    "move": _int(move.get("move")),
                    "source_kind": kind,
                    "station": _str(str(move["source"]).removeprefix("radio:"), 100)
                    if kind == "radio"
                    else None,
                    "window_start_seconds": move.get("window")
                    if isinstance(move.get("window"), (int, float))
                    else None,
                },
                discriminator=f"{index}",
                **base,
            )
        )
    for report in reports:
        if report.get("session") != sid or report.get("state") != "final":
            continue
        authors = [a for a in report.get("authors") or [] if isinstance(a, dict)]
        out.append(
            event(
                "program",
                "session.reported",
                clock_at=report.get("written_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"reports[id={report.get('id')}]",
                status="final",
                actor=actor,
                refs={"session": sid},
                facts={
                    "agents": sum(a.get("kind") == "agent" for a in authors),
                    "persons": sum(a.get("kind") == "person" for a in authors),
                    "revision": _int(report.get("revision")),
                    "cites": len(report.get("cites") or []),
                },
                content_ref={"kind": "session_report", "id": _str(report.get("id"), 60)},
                discriminator=str(report.get("id")),
                **base,
            )
        )
    if session.get("state") == "ended":
        out.append(
            event(
                "program",
                "session.ended",
                clock_at=session.get("ended_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.end",
                status=_str(session.get("end"), 40),
                actor=actor,
                refs={"session": sid},
                facts={
                    "windows": _int(session.get("windows")),
                    "sounds": _int(session.get("sounds")),
                    "failed": _int(session.get("failed")),
                    "listened_seconds": session.get("listened_seconds")
                    if isinstance(session.get("listened_seconds"), (int, float))
                    else None,
                },
                **base,
            )
        )
    return out


def swarm_events(
    swarm: dict, *, basis: str, lanes: dict[str, str] | None = None, observed_at: str | None = None
) -> list[dict]:
    sid = swarm["id"]
    store = STORES["swarms"][0]
    at = f"swarms[id={sid}]"
    subject = {"owner": STATION_OWNER, "kind": "swarm", "id": sid}
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    agents = [a for a in swarm.get("agent_ids") or [] if isinstance(a, str)]
    created = swarm.get("created_at")
    out = [
        event(
            "swarm",
            "swarm.started",
            clock_at=created,
            locator=at,
            actor=_actor("coordinator"),
            refs={"swarm": sid},
            facts={"agents": len(agents)},
            content_ref={"kind": "swarm_name", "id": sid},
            **base,
        )
    ]
    for index, agent in enumerate(agents):
        out.append(
            event(
                "swarm",
                "swarm.agent_joined",
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.agent_ids[{index}]",
                actor=_actor("coordinator", (lanes or {}).get(agent)),
                refs={"swarm": sid, "program": agent},
                facts={"agent_index": index},
                discriminator=agent,
                **base,
            )
        )
    return out


def chain_events(
    chain: dict,
    *,
    basis: str,
    lane: str | None = None,
    run: str | None = None,
    program: str | None = None,
    swarm: str | None = None,
    observed_at: str | None = None,
) -> list[dict]:
    cid = chain["id"]
    store = STORES["chains"][0]
    at = f"chains[id={cid}]"
    subject = {"owner": STATION_OWNER, "kind": "attention", "id": cid}
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    refs = {"chain": cid, "run": run, "program": program, "swarm": swarm}
    created = chain.get("created_at")
    source = chain.get("source") if isinstance(chain.get("source"), dict) else {}
    out = [
        event(
            "reasoning",
            "path.started",
            clock_at=created,
            locator=at,
            status="started",
            actor=_actor("reasoner", lane),
            refs={
                **refs,
                "record": _str(chain.get("record_id"), 100),
                "parent_chain": _str(chain.get("parent_id"), 100),
            },
            facts={
                "origin": _str(chain.get("origin"), 40),
                "source_kind": _str(source.get("kind"), 40),
                "subject_generated": chain.get("subject_generated")
                if isinstance(chain.get("subject_generated"), bool)
                else None,
            },
            content_ref={"kind": "chain_source", "id": cid},
            **base,
        )
    ]
    for index, decision in enumerate(chain.get("decisions") or []):
        if not isinstance(decision, dict) or not isinstance(decision.get("id"), str):
            continue
        did = decision["id"]
        compared = sorted(
            {
                c["record_id"]
                for c in decision.get("compared_records") or []
                if isinstance(c, dict) and isinstance(c.get("record_id"), str)
            }
        )
        context = [c for c in decision.get("context_sources") or [] if isinstance(c, dict)]
        memories = sorted(
            {
                c["reference"]
                for c in context
                if c.get("kind") == "memory" and isinstance(c.get("reference"), str)
            }
        )
        result = decision.get("decision") if isinstance(decision.get("decision"), dict) else {}
        move = result.get("next_move") if isinstance(result.get("next_move"), dict) else {}
        common = dict(
            actor=_actor("reasoner", lane, decision.get("provider_id"), decision.get("model_id")),
            refs={
                **refs,
                "record": _str(decision.get("record_id"), 100),
                "records": sorted(set(compared) | set(memories)),
                "decision": did,
                "routing_decisions": routing_ids(decision),
            },
            **base,
        )
        out.append(
            event(
                "reasoning",
                "reasoning.decision_requested",
                clock_at=decision.get("created_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.decisions[{index}]",
                status="requested",
                facts={
                    "event_type": _str(decision.get("event_type"), 40),
                    "compared": len(compared),
                    "context_sources": len(context),
                },
                discriminator=f"requested:{did}",
                **common,
            )
        )
        if decision.get("status") != "running":
            out.append(
                event(
                    "reasoning",
                    "reasoning.decision_completed",
                    clock_at=decision.get("completed_at"),
                    order_at=decision.get("created_at") or created,
                    order_basis="parent_clock",
                    locator=f"{at}.decisions[{index}]",
                    status=decision.get("status"),
                    facts={
                        "action": _str(decision.get("action") or move.get("action"), 40),
                        "latency_ms": _int(decision.get("latency_ms")),
                        "findings": len(result.get("findings") or []),
                        "compared": len(compared),
                    },
                    content_ref={"kind": "decision_reason", "id": cid, "decision": did},
                    discriminator=f"completed:{did}",
                    **common,
                )
            )
    for index, receipt in enumerate(chain.get("decision_receipts") or []):
        if not isinstance(receipt, dict):
            continue
        state = _str(receipt.get("execution_state"), 40)
        out.append(
            event(
                "routing",
                "routing.refused" if state in {"refused", "not_admitted"} else "routing.admitted",
                clock_at=receipt.get("created_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.decision_receipts[{index}]",
                status=state,
                actor=_actor("router", lane, receipt.get("provider_id")),
                refs={
                    **refs,
                    "decision": _str(receipt.get("decision_id"), 100),
                    "routing_decisions": routing_ids(receipt),
                },
                facts={
                    "action": _str(receipt.get("action"), 40),
                    "is_authorizing": receipt.get("is_authorizing")
                    if isinstance(receipt.get("is_authorizing"), bool)
                    else None,
                    "initiator_class": _str(receipt.get("initiator_class"), 60),
                },
                discriminator=str(receipt.get("decision_id") or index),
                **base,
            )
        )
    for index, move in enumerate(chain.get("moves") or []):
        if not isinstance(move, dict):
            continue
        applied = move.get("source") if isinstance(move.get("source"), dict) else {}
        took = move.get("listening") if isinstance(move.get("listening"), dict) else {}
        out.append(
            event(
                "listening",
                "listening.relisten" if move.get("action") == "relisten" else "listening.move",
                clock_at=move.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.moves[{index}]",
                status=move.get("status"),
                actor=_actor("listener", lane, None, applied.get("model_id")),
                refs={
                    **refs,
                    "record": _str(move.get("record_id"), 100),
                    "from_record": _str(move.get("from_record_id"), 100),
                },
                facts={
                    "action": _str(move.get("action"), 40),
                    "listening_mode": _str(applied.get("listening_mode"), 60),
                    "route_preset": _str(applied.get("route_preset"), 60),
                    # What the listening took: the whole call, Oída's own total, its generation.
                    "latency_ms": _int(took.get("elapsed_ms")),
                    "listen_ms": _int(took.get("listen_ms")),
                    "generate_ms": _int(took.get("generate_ms")),
                },
                discriminator=str(index),
                **base,
            )
        )
    circuit_events(chain, out, refs=refs, base=base, at=at, created=created, lane=lane)
    for index, landmark in enumerate(chain.get("landmarks") or []):
        if not isinstance(landmark, dict) or not isinstance(landmark.get("record_id"), str):
            continue
        out.append(
            event(
                "memory",
                "memory.landmark",
                clock_at=landmark.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.landmarks[{index}]",
                actor=_actor("reasoner", lane),
                refs={**refs, "record": landmark["record_id"]},
                facts={"landmark_type": _str(landmark.get("type"), 40)},
                discriminator=str(landmark.get("id") or index),
                **base,
            )
        )
    status = chain.get("status")
    if status not in ACTIVE:
        out.append(
            event(
                "reasoning",
                "path.ended",
                clock_at=chain.get("updated_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.status",
                status=status,
                actor=_actor("reasoner", lane),
                refs=refs,
                facts={
                    "has_error": bool(chain.get("error")),
                    "records": len(chain.get("record_ids") or []),
                },
                content_ref={"kind": "chain_error", "id": cid} if chain.get("error") else None,
                **base,
            )
        )
    return out


#: The words a circuit move may carry as facts: vocabulary ids, never a reason or a reading.
CIRCUIT_MOVES = {
    "relisten_same",
    "analyze",
    "switch_source",
    "new_fragment",
    "sound",
    "reason",
    "retrieve",
    "stop",
}
CIRCUIT_LAYERS = {"general", "focused", "corrective", "sounding", "recall", "closing"}
CIRCUIT_CONFIDENCE = {"high", "medium", "low"}


def circuit_events(chain: dict, out: list, *, refs, base, at, created, lane) -> None:
    """A circuit's moves, the stations it cooled and the windows it held, as Station events.

    Additive kinds (`listening.circuit_move`, `signal.station_cooled`,
    `listening.window_released`): a Station core that does not know them skips them. Their
    facts are vocabulary ids, counts and flags; the router's reasoning, its alternative
    reading, a failure's message and a lease's id never enter an event.
    """
    circuit = chain.get("circuit") if isinstance(chain.get("circuit"), dict) else None
    if circuit is None:
        return
    decisions = {
        d.get("id"): d
        for d in chain.get("decisions") or []
        if isinstance(d, dict) and isinstance(d.get("id"), str)
    }
    for index, move in enumerate(chain.get("moves") or []):
        shaped = (
            move.get("circuit")
            if isinstance(move, dict) and isinstance(move.get("circuit"), dict)
            else None
        )
        if shaped is None:
            continue
        applied = move.get("source") if isinstance(move.get("source"), dict) else {}
        kind = shaped.get("move") if shaped.get("move") in CIRCUIT_MOVES else None
        decision = decisions.get(move.get("decision_id")) or {}
        proposal = decision.get("proposal") if isinstance(decision.get("proposal"), dict) else {}
        offered = ((decision.get("prepared_context") or {}).get("host_context") or {}).get(
            "candidates"
        )
        route = (
            (proposal.get("arguments") or {}).get("route")
            if isinstance(proposal.get("arguments"), dict)
            else None
        )
        fallback = decision.get("fallback") if isinstance(decision.get("fallback"), dict) else {}
        jobs = move.get("jobs") if isinstance(move.get("jobs"), list) else []
        out.append(
            event(
                "listening",
                "listening.circuit_move",
                clock_at=move.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.moves[{index}].circuit",
                status=move.get("status"),
                actor=_actor("router", lane, shaped.get("decider")),
                refs={
                    **refs,
                    "record": _str(move.get("record_id"), 100),
                    "from_record": _str(move.get("from_record_id"), 100),
                    "decision": _str(move.get("decision_id"), 100),
                },
                facts={
                    "move": kind,
                    "layer": shaped.get("layer") if shaped.get("layer") in CIRCUIT_LAYERS else None,
                    "depth": _int(shaped.get("depth")),
                    "ear": _str(shaped.get("primary"), 60),
                    "confidence": shaped.get("confidence")
                    if shaped.get("confidence") in CIRCUIT_CONFIDENCE
                    else None,
                    "station": _str(applied.get("ref"), 80)
                    if applied.get("kind") == "radio"
                    else None,
                    # Whether this move heard a live window anew; read from the action too, so
                    # a move word this projection does not know still counts its window.
                    "new_window": kind in {"switch_source", "new_fragment"}
                    or (kind is None and move.get("action") in {"switch_source", "continue"}),
                    "held": bool(move.get("window_lease")),
                    # What was offered and chosen: a candidate id and a count, never the arguments.
                    "candidate": _str(proposal.get("candidate_id"), 80)
                    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(proposal.get("candidate_id") or ""))
                    else None,
                    "offered": len(offered) if isinstance(offered, list) else None,
                    "fallback_from": _str(fallback.get("from"), 80),
                    # The families the router heard (`music`, `signal`, …): its vocabulary.
                    "heard_as": [
                        h
                        for h in (route or {}).get("heard_as") or []
                        if isinstance(h, str) and re.fullmatch(r"[a-z][a-z_-]{1,40}", h)
                    ][:8]
                    if isinstance(route, dict)
                    else None,
                    "generator": _str((jobs[0] or {}).get("model"), 60)
                    if kind == "sound" and jobs and isinstance(jobs[0], dict)
                    else None,
                },
                # The alternative reading is the router's words: resolved at read time, like a reason.
                content_ref={"kind": "circuit_reading", "id": chain["id"], "move": index}
                if shaped.get("alternative_reading")
                else None,
                discriminator=f"circuit:{index}",
                **base,
            )
        )
    for index, failure in enumerate(circuit.get("station_failures") or []):
        if not isinstance(failure, dict):
            continue
        out.append(
            event(
                "signal",
                "signal.station_cooled",
                clock_at=failure.get("at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.circuit.station_failures[{index}]",
                status="cooled",
                actor=_actor("coordinator", lane),
                refs=refs,
                facts={
                    "station": _str(failure.get("source_key"), 80),
                    "cooled_until_window": _int(failure.get("cooled_until_window")),
                    "failures_in_a_row": _int(failure.get("failures_in_a_row")),
                },
                discriminator=f"cooled:{index}",
                **base,
            )
        )
    for index, receipt in enumerate(circuit.get("lease_receipts") or []):
        if not isinstance(receipt, dict):
            continue
        out.append(
            event(
                "listening",
                "listening.window_released",
                clock_at=receipt.get("deleted_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.circuit.lease_receipts[{index}]",
                status=_str(receipt.get("status"), 40),
                actor=_actor("owner", lane),
                refs={
                    **refs,
                    "records": sorted(
                        r for r in receipt.get("record_ids") or [] if isinstance(r, str)
                    )[:16],
                },
                facts={
                    "owner": "oida",
                    "listenings": len(receipt.get("record_ids") or []),
                    "audio_deleted": receipt.get("audio_deleted")
                    if isinstance(receipt.get("audio_deleted"), bool)
                    else None,
                },
                discriminator=f"released:{index}",
                **base,
            )
        )


def discovery_events(
    discovery: dict,
    *,
    basis: str,
    lane: str | None = None,
    program: str | None = None,
    swarm: str | None = None,
    locator: str | None = None,
    observed_at: str | None = None,
) -> list[dict]:
    did = discovery["id"]
    store = STORES["programs" if locator else "discoveries"][0]
    at = locator or f"discovery[id={did}]"
    subject = {"owner": STATION_OWNER, "kind": "discovery", "id": did}
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    refs = {"discovery": did, "program": program, "swarm": swarm}
    created = discovery.get("created_at")
    out = [
        event(
            "signal",
            "discovery.started",
            clock_at=created,
            locator=at,
            status="started",
            actor=_actor("listener", lane),
            refs=refs,
            content_ref={"kind": "discovery_direction", "id": did},
            **base,
        )
    ]
    for index, candidate in enumerate(discovery.get("candidates") or []):
        if not isinstance(candidate, dict):
            continue
        cid = str(candidate.get("id") or index)
        facts = {
            "provider": _str(candidate.get("provider"), 80),
            "state": _str(candidate.get("state"), 40),
            "depth": _int(candidate.get("depth")),
        }
        crefs = {
            **refs,
            "chain": _str(candidate.get("reasoning_chain_id"), 100),
            "sound": sound_alias(candidate.get("sound_id")),
        }
        out.append(
            event(
                "signal",
                "signal.candidate_found",
                clock_at=candidate.get("found_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.candidates[{index}]",
                status="found",
                actor=_actor("listener", lane),
                refs=crefs,
                facts=facts,
                content_ref={"kind": "candidate_title", "id": did, "candidate": cid},
                discriminator=f"found:{cid}",
                **base,
            )
        )
        heard = candidate.get("listening") if isinstance(candidate.get("listening"), dict) else {}
        if isinstance(heard.get("record_id"), str):
            out.append(
                event(
                    "listening",
                    "signal.candidate_listened",
                    clock_at=heard.get("at"),
                    order_at=candidate.get("found_at") or created,
                    order_basis="parent_clock",
                    locator=f"{at}.candidates[{index}].listening",
                    status="listened",
                    actor=_actor("listener", lane),
                    refs={**crefs, "record": heard["record_id"]},
                    facts=facts,
                    content_ref={"kind": "record_summary", "id": heard["record_id"]},
                    discriminator=f"listened:{cid}",
                    **base,
                )
            )
        if candidate.get("state") == "failed":
            out.append(
                event(
                    "signal",
                    "signal.candidate_failed",
                    order_at=candidate.get("found_at") or created,
                    order_basis="parent_clock",
                    locator=f"{at}.candidates[{index}].state",
                    status="failed",
                    actor=_actor("listener", lane),
                    refs=crefs,
                    facts=facts,
                    content_ref={"kind": "candidate_error", "id": did, "candidate": cid},
                    discriminator=f"failed:{cid}",
                    **base,
                )
            )
    status = discovery.get("status")
    if status not in ACTIVE:
        out.append(
            event(
                "signal",
                "discovery.ended",
                clock_at=discovery.get("updated_at"),
                order_at=created,
                order_basis="parent_clock",
                locator=f"{at}.status",
                status=status,
                actor=_actor("listener", lane),
                refs=refs,
                facts={"candidates": len(discovery.get("candidates") or [])},
                content_ref={"kind": "discovery_stage", "id": did},
                **base,
            )
        )
    return out


def operation_events(
    operation: dict,
    *,
    basis: str,
    lane: str | None = None,
    refs: dict | None = None,
    observed_at: str | None = None,
) -> list[dict]:
    oid = operation["id"]
    store = STORES["operations"][0]
    at = f"operations[id={oid}]"
    subject = {"owner": STATION_OWNER, "kind": "operation", "id": oid}
    base = dict(subject=subject, basis=basis, store=store, observed_at=observed_at)
    actor = _actor("owner", lane, operation.get("owner"), operation.get("model"))
    facts = {
        "operation_kind": _str(operation.get("kind"), 60),
        "owner": _str(operation.get("owner"), 40),
        "modality": _str(operation.get("modality"), 60),
        "source_kind": _str(operation.get("source_kind"), 40),
    }
    if isinstance(operation.get("window_seconds"), (int, float)):
        facts["window_seconds"] = operation["window_seconds"]
    oref = {**(refs or {}), "operation": _str(operation.get("reference"), 120)}
    out = [
        event(
            "processing",
            "operation.started",
            clock_at=operation.get("created_at"),
            locator=at,
            status="running",
            actor=actor,
            refs=oref,
            facts=facts,
            content_ref={"kind": "operation_source", "id": oid}
            if operation.get("source_label")
            else None,
            **base,
        )
    ]
    status = operation.get("status")
    if status != "running":
        out.append(
            event(
                "processing",
                "operation.failed"
                if status == "failed"
                else "operation.completed"
                if status == "complete"
                else "operation.ended",
                clock_at=operation.get("completed_at"),
                order_at=operation.get("created_at"),
                order_basis="parent_clock",
                locator=f"{at}.status",
                status=status,
                actor=actor,
                refs=oref,
                facts={
                    **facts,
                    "latency_ms": _int(operation.get("latency_ms")),
                    "has_error": bool(operation.get("error")),
                },
                content_ref={"kind": "operation_error", "id": oid}
                if operation.get("error")
                else None,
                **base,
            )
        )
    return out


def record_events(card: dict, *, basis: str, observed_at: str | None = None) -> list[dict]:
    """A visibility-filtered record card. The caller has already applied visibility."""
    rid = card["akousma_id"]
    subject = {"owner": "akousmata", "kind": "record", "id": rid}
    out = [
        event(
            "memory",
            "memory.record_retained",
            clock_at=card.get("created_at"),
            clock_kind="ingestion",
            subject=subject,
            basis=basis,
            store=f"akousmata ({READ_THROUGH})",
            locator=f"records[akousma_id={rid}]",
            actor=_actor("memory"),
            refs={"record": rid, "revision_of": _str(card.get("revision_of"), 100)},
            facts={
                "listening_count": _int(card.get("listening_count")),
                "distinct_listeners": _int(card.get("distinct_listener_count")),
                "disagreement_count": _int(card.get("disagreement_count")),
                "honest_absence_count": _int(card.get("honest_absence_count")),
                "source_type": _str(card.get("source_type"), 40),
            },
            content_ref={"kind": "record_summary", "id": rid},
            observed_at=observed_at,
        )
    ]
    return out


def sound_events(item: dict, *, basis: str, observed_at: str | None = None) -> list[dict]:
    """A GERM library item as Khipu reads it."""
    sid = sound_alias(item["sound_id"])
    return [
        event(
            "sounding",
            "sounding.available",
            clock_at=item.get("created_at"),
            subject={"owner": "germ", "kind": "sound", "id": sid},
            basis=basis,
            store=f"germ library ({READ_THROUGH})",
            locator=f"library[sound_id={sid}]",
            actor=_actor("generator", None, item.get("provider"), item.get("model")),
            refs={
                "sound": sid,
                "records": sorted({m for m in item.get("memory_ids") or [] if isinstance(m, str)}),
                "parents": sorted(
                    {sound_alias(p) for p in item.get("parents") or [] if isinstance(p, str)}
                ),
            },
            facts={
                "sound_kind": _str(item.get("kind"), 40),
                "sound_role": sound_role(item.get("kind")),
                "duration_seconds": item.get("duration")
                if isinstance(item.get("duration"), (int, float))
                else None,
                "audio_key": item.get("key") if isinstance(item.get("key"), str) else None,
            },
            content_ref={"kind": "sound_title", "id": sid},
            observed_at=observed_at,
        )
    ]


NODE_FIELDS = (
    "id",
    "kind",
    "status",
    "record_id",
    "sound_id",
    "stub",
    "accounts",
    "listeners",
    "absences",
    "disagreements",
    "sound_kind",
    "provider",
    "modality",
    "source_kind",
    "duration",
    "stage",
    "landmark",
    # A circuit's marks (N6): vocabulary ids and flags only; the alternative reading stays out.
    "circuit_station",
    "circuit_sounding",
    "circuit_move",
    "layer",
    "ear",
    "confidence",
    "decider",
    "held",
)
EDGE_FIELDS = ("id", "source", "target", "kind", "edge_type", "traffic_type", "basis", "status")


def graph_events(
    projection: dict,
    *,
    basis: str,
    fallback_at: str | None,
    known: set[str] | None = None,
    observed_at: str | None = None,
) -> list[dict]:
    """Nodes and edges of an Observatory projection, without their labels or reasons."""
    known = known or set()
    out = []
    node_at: dict[str, str | None] = {}
    for node in projection.get("nodes") or []:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            continue
        nid = graph_id(node["id"])
        node_at[nid] = clock_value(node.get("at")) or clock_value(fallback_at)
        if "node:" + nid in known:
            continue
        facts = {
            k: node.get(k)
            for k in NODE_FIELDS
            if k not in {"id", "kind", "status"}
            and isinstance(node.get(k), (str, int, float, bool))
        }
        if "sound_id" in facts:
            facts["sound_id"] = sound_alias(facts["sound_id"])
        if "model" in node:
            facts["model"] = leaf(node.get("model"))
        out.append(
            event(
                "graph",
                "graph.node_added",
                subject={"owner": STATION_OWNER, "kind": "graph_node", "id": nid},
                basis=basis,
                store="observatory projection",
                locator=f"nodes[id={nid}]",
                order_at=node_at[nid],
                order_basis="derived_from_related_receipt",
                status=_str(node.get("status"), 40),
                facts={"node_kind": _str(node.get("kind"), 40), **facts},
                content_ref={"kind": "graph_label", "id": nid},
                observed_at=observed_at,
            )
        )
    for edge in projection.get("edges") or []:
        if (
            not isinstance(edge, dict)
            or not isinstance(edge.get("id"), str)
            or "edge:" + edge["id"] in known
        ):
            continue
        ends = [
            node_at.get(graph_id(edge.get("source"))),
            node_at.get(graph_id(edge.get("target"))),
        ]
        ends = [e for e in ends if e]
        out.append(
            event(
                "graph",
                "graph.edge_added",
                subject={"owner": STATION_OWNER, "kind": "graph_edge", "id": edge["id"]},
                basis=basis,
                store="observatory projection",
                locator=f"edges[id={edge['id']}]",
                order_at=max(ends) if ends else clock_value(fallback_at),
                order_basis="derived_from_related_receipt",
                status=_str(edge.get("status"), 40),
                facts={
                    f"edge_{k}" if k in {"kind", "basis"} else k: graph_id(edge.get(k))
                    if k in {"source", "target"}
                    else edge.get(k)
                    for k in EDGE_FIELDS
                    if k not in {"id", "status"} and isinstance(edge.get(k), str)
                },
                observed_at=observed_at,
            )
        )
    return out


# ── sessions ────────────────────────────────────────────────────────────────


@dataclass
class Receipts:
    """Everything a timeline may read. Lists of native payloads, already frozen."""

    runs: list[dict] = field(default_factory=list)
    programs: list[dict] = field(default_factory=list)
    swarms: list[dict] = field(default_factory=list)
    chains: list[dict] = field(default_factory=list)
    discoveries: list[dict] = field(default_factory=list)
    operations: list[dict] = field(default_factory=list)
    listening_sessions: list[dict] = field(default_factory=list)
    reports: list[dict] = field(default_factory=list)
    #: Visibility-filtered record cards. Absent records become boundaries.
    records: list[dict] = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)

    def by_id(self, name: str) -> dict[str, dict]:
        key = "akousma_id" if name == "records" else "id"
        return {
            item[key]: item
            for item in getattr(self, name)
            if isinstance(item, dict) and isinstance(item.get(key), str)
        }


def _program_kind(program: dict) -> str:
    plan = program.get("plan") if isinstance(program.get("plan"), dict) else {}
    return plan["kind"] if plan.get("kind") in {"loop", "chain"} else "loop"


def _embedded_discoveries(program: dict) -> list[dict]:
    items = [d for d in program.get("discoveries") or [] if isinstance(d, dict)]
    current = program.get("discovery_current")
    if isinstance(current, dict) and all(current.get("id") != d.get("id") for d in items):
        items.append(current)
    return [d for d in items if isinstance(d.get("id"), str)]


def _program_run_ids(program: dict) -> list[str]:
    ordered = [r for r in program.get("run_ids") or [] if isinstance(r, str)]
    for item in program.get("events") or []:
        if (
            isinstance(item, dict)
            and isinstance(item.get("run_id"), str)
            and item["run_id"] not in ordered
        ):
            ordered.append(item["run_id"])
    return ordered


def _span(events: list[dict]) -> tuple[str | None, str | None]:
    clocks = sorted(e["order_at"] for e in events if e.get("order_at"))
    return (clocks[0], clocks[-1]) if clocks else (None, None)


def sessions(receipts: Receipts) -> dict:
    """The historical index: every execution that can be replayed, with its members counted."""
    rows = []
    for run in receipts.runs:
        rows.append(
            dict(
                key=f"run:{run['id']}",
                kind="run",
                id=run["id"],
                status=run.get("status"),
                started_at=clock_value(run.get("created_at")),
                ended_at=clock_value(run.get("updated_at")),
                members={"runs": 1},
            )
        )
    for program in receipts.programs:
        kind = _program_kind(program)
        rows.append(
            dict(
                key=f"{kind}:{program['id']}",
                kind=kind,
                id=program["id"],
                status=program.get("status"),
                started_at=clock_value(program.get("created_at")),
                ended_at=clock_value(program.get("updated_at")),
                swarm=_str(program.get("swarm_id"), 100),
                members={
                    "runs": len(_program_run_ids(program)),
                    "discoveries": len(_embedded_discoveries(program)),
                },
            )
        )
    programs = receipts.by_id("programs")
    for swarm in receipts.swarms:
        agents = [a for a in swarm.get("agent_ids") or [] if isinstance(a, str)]
        rows.append(
            dict(
                key=f"swarm:{swarm['id']}",
                kind="swarm",
                id=swarm["id"],
                status=_swarm_status([programs[a] for a in agents if a in programs]),
                started_at=clock_value(swarm.get("created_at")),
                ended_at=None,
                members={
                    "agents": len(agents),
                    "runs": sum(
                        len(_program_run_ids(programs[a])) for a in agents if a in programs
                    ),
                },
            )
        )
    for chain in receipts.chains:
        rows.append(
            dict(
                key=f"attention:{chain['id']}",
                kind="attention",
                id=chain["id"],
                status=chain.get("status"),
                started_at=clock_value(chain.get("created_at")),
                ended_at=clock_value(chain.get("updated_at")),
                parent=_str(chain.get("parent_id"), 100),
                members={
                    "decisions": len(chain.get("decisions") or []),
                    "moves": len(chain.get("moves") or []),
                },
            )
        )
    for session in receipts.listening_sessions:
        rows.append(
            dict(
                key=f"session:{session['id']}",
                kind="session",
                id=session["id"],
                status=session.get("state"),
                started_at=clock_value(session.get("started_at")),
                ended_at=clock_value(session.get("ended_at")),
                members={"runs": len([r for r in session.get("runs") or [] if r])},
            )
        )
    for discovery in receipts.discoveries:
        rows.append(
            dict(
                key=f"discovery:{discovery['id']}",
                kind="discovery",
                id=discovery["id"],
                status=discovery.get("status"),
                started_at=clock_value(discovery.get("created_at")),
                ended_at=clock_value(discovery.get("updated_at")),
                members={"candidates": len(discovery.get("candidates") or [])},
            )
        )
    rows = [_compact(r) for r in rows]
    rows.sort(key=lambda r: (r.get("started_at") or "", r["kind"], r["id"]), reverse=True)
    return {
        "contract": CONTRACT_SESSIONS,
        "sessions": rows,
        "counts": {k: sum(r["kind"] == k for r in rows) for k in SESSION_KINDS},
    }


def _swarm_status(programs: list[dict]) -> str:
    states = {p.get("status") for p in programs}
    if states & ACTIVE:
        return "running"
    if states and states <= {"complete"}:
        return "complete"
    return "mixed" if states else "unknown"


class _Builder:
    def __init__(self, receipts: Receipts):
        self.r = receipts
        self.runs = receipts.by_id("runs")
        self.programs = receipts.by_id("programs")
        self.chains = receipts.by_id("chains")
        self.discoveries = receipts.by_id("discoveries")
        self.swarms = receipts.by_id("swarms")
        self.cards = receipts.by_id("records")
        self.member_ids: set[str] = set()
        self.decision_chain = {
            d["id"]: c["id"]
            for c in receipts.chains
            for d in c.get("decisions") or []
            if isinstance(d, dict) and isinstance(d.get("id"), str)
        }
        self.events: list[dict] = []
        self.seen: set[str] = set()
        self.boundaries: dict[tuple[str, str], str] = {}
        self.problems: list[dict] = list(receipts.problems)
        self.member_runs: list[dict] = []
        self.member_programs: list[dict] = []
        self.member_chains: list[dict] = []
        self.member_discoveries: list[tuple[dict, str | None]] = []
        self.lanes: dict[str, dict] = {}

    def add(self, items: list[dict]):
        for item in items:
            if item["id"] not in self.seen:
                self.seen.add(item["id"])
                self.events.append(item)

    def safe(self, label: str, function, *args, **kwargs) -> list[dict]:
        try:
            return function(*args, **kwargs)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            self.problems.append(
                {"locator": label, "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}
            )
            return []

    def boundary(self, kind: str, identifier: str, reason: str):
        self.boundaries.setdefault((kind, identifier), reason)

    def lane(self, lane: str, **meta):
        self.lanes.setdefault(lane, {"lane": lane, **_compact(meta)})
        return lane

    # members

    def run(self, rid: str, *, lane: str, program=None, swarm=None, basis: str):
        run = self.runs.get(rid)
        if run is None:
            self.boundary("run", rid, "named by a receipt but not in the run store")
            return
        if "run:" + rid in self.member_ids:
            return
        self.member_ids.add("run:" + rid)
        self.member_runs.append(run)
        self.add(
            self.safe(
                f"runs[id={rid}]",
                run_events,
                run,
                basis=basis,
                lane=lane,
                program=program,
                swarm=swarm,
            )
        )
        results = run.get("results") if isinstance(run.get("results"), dict) else {}
        chain = results.get("reasoning_chain")
        chain_ids = {c["id"] for c in self.r.chains if c.get("parent_id") == rid}
        if isinstance(chain, dict) and isinstance(chain.get("id"), str):
            chain_ids.add(chain["id"])
        for cid in sorted(chain_ids):
            self.chain(cid, lane=lane, run=rid, program=program, swarm=swarm, basis=basis)

    def chain(
        self, cid: str, *, lane: str, basis: str, run=None, program=None, swarm=None, forks=False
    ):
        chain = self.chains.get(cid)
        if chain is None:
            self.boundary("attention", cid, "named by a receipt but not in the attention store")
            return
        if "chain:" + cid in self.member_ids:
            return
        self.member_ids.add("chain:" + cid)
        self.member_chains.append(chain)
        self.add(
            self.safe(
                f"chains[id={cid}]",
                chain_events,
                chain,
                basis=basis,
                lane=lane,
                run=run,
                program=program,
                swarm=swarm,
            )
        )
        if forks:
            for other in self.r.chains:
                if other.get("parent_id") == cid:
                    self.chain(other["id"], lane=lane, basis=basis, forks=True)

    def discovery(
        self, discovery: dict, *, lane: str, basis: str, program=None, swarm=None, locator=None
    ):
        key = f"discovery:{locator or discovery.get('id')}"
        if key in self.member_ids:
            return
        self.member_ids.add(key)
        self.member_discoveries.append((discovery, program))
        self.add(
            self.safe(
                locator or f"discovery[id={discovery.get('id')}]",
                discovery_events,
                discovery,
                basis=basis,
                lane=lane,
                program=program,
                swarm=swarm,
                locator=locator,
            )
        )
        for candidate in discovery.get("candidates") or []:
            if isinstance(candidate, dict) and isinstance(candidate.get("reasoning_chain_id"), str):
                self.chain(
                    candidate["reasoning_chain_id"],
                    lane=lane,
                    basis=basis,
                    program=program,
                    swarm=swarm,
                )

    def program(self, pid: str, *, lane: str, basis: str, swarm=None):
        program = self.programs.get(pid)
        if program is None:
            self.boundary("program", pid, "named by a receipt but not in the program store")
            return
        if "program:" + pid in self.member_ids:
            return
        self.member_ids.add("program:" + pid)
        self.member_programs.append(program)
        self.add(self.safe(f"programs[id={pid}]", program_events, program, basis=basis, lane=lane))
        for rid in _program_run_ids(program):
            self.run(rid, lane=lane, program=pid, swarm=swarm, basis=basis)
        for index, discovery in enumerate(_embedded_discoveries(program)):
            self.discovery(
                discovery,
                lane=lane,
                basis=basis,
                program=pid,
                swarm=swarm,
                locator=f"programs[id={pid}].discoveries[{index}]",
            )

    def operations(self, basis: str):
        run_ids = {r["id"] for r in self.member_runs}
        chain_ids = {c["id"] for c in self.member_chains}
        lanes_by_run = {
            e["refs"]["run"]: e.get("actor", {}).get("lane")
            for e in self.events
            if e["kind"] == "run.admitted" and e.get("refs", {}).get("run")
        }
        for operation in self.r.operations:
            if not isinstance(operation, dict) or not isinstance(operation.get("id"), str):
                continue
            reference = (
                operation.get("reference") if isinstance(operation.get("reference"), str) else ""
            )
            refs, lane = {}, None
            if reference.startswith("control-") and reference[8:] in run_ids:
                refs["run"] = reference[8:]
                lane = lanes_by_run.get(refs["run"])
            elif reference.startswith("situated-") and reference[9:] in chain_ids:
                refs["chain"] = reference[9:]
            elif reference in chain_ids:
                refs["chain"] = reference
            elif self.decision_chain.get(reference) in chain_ids:
                refs["chain"] = self.decision_chain[reference]
            else:
                continue
            self.add(
                self.safe(
                    f"operations[id={operation['id']}]",
                    operation_events,
                    operation,
                    basis=basis,
                    lane=lane,
                    refs=refs,
                )
            )

    def referenced_records(self) -> set[str]:
        found = set()
        for item in self.events:
            refs = item.get("refs") or {}
            for key in ("record", "parent_record", "from_record"):
                if isinstance(refs.get(key), str):
                    found.add(refs[key])
        for chain in self.member_chains:
            found |= {r for r in chain.get("record_ids") or [] if isinstance(r, str)}
        return found

    def records(self, basis: str):
        for rid in sorted(self.referenced_records()):
            card = self.cards.get(rid)
            if card is None:
                self.boundary(
                    "record",
                    rid,
                    "not in the supplied record list: withheld, forgotten, or outside the read window",
                )
                continue
            self.add(self.safe(f"records[akousma_id={rid}]", record_events, card, basis=basis))

    def graph(self, basis: str, fallback_at: str | None) -> dict:
        from .observatory import project

        sounds = [
            s
            for r in self.member_runs
            for s in (r.get("results") or {}).get("sounds") or []
            if isinstance(s, dict)
        ]
        records = [self.cards[r] for r in sorted(self.referenced_records()) if r in self.cards]
        parts = {
            "memory": {"records": records},
            "library": {"items": sounds},
            "control": {"runs": self.member_runs},
            "programs": {"programs": self.member_programs},
            "attention": {"chains": self.member_chains},
        }
        try:
            projection = project(parts)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            self.problems.append(
                {
                    "locator": "observatory projection",
                    "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            )
            return {"reached": None}
        self.add(graph_events(projection, basis=basis, fallback_at=fallback_at))
        return {
            "memories": [len(records), 80],
            "sounds": [len(sounds), 100],
            "runs": [len(self.member_runs), 30],
            "attention_paths": [len(self.member_chains), 24],
            "programs": [len(self.member_programs), 24],
            "reached": any(
                count > limit
                for count, limit in (
                    (len(records), 80),
                    (len(sounds), 100),
                    (len(self.member_runs), 30),
                    (len(self.member_chains), 24),
                    (len(self.member_programs), 24),
                )
            ),
        }


FAILED = {"failed", "refused", "interrupted", "exhausted"}


def is_failure(item: dict) -> bool:
    """A terminal failure, counted once: never the start event of a failed execution."""
    kind = item["kind"]
    return kind.endswith((".failed", ".refused", "_failed")) or (
        kind.endswith(".ended") and item.get("status") in FAILED
    )


def ordered(events: list[dict]) -> list[dict]:
    """Native order where clocks exist; a stable, stated tie-break otherwise."""
    return sorted(
        events,
        key=lambda e: (
            e.get("order_at") or "",
            e["evidence"]["store"],
            e["evidence"]["locator"],
            e["id"],
        ),
    )


def finalize_timeline(value: dict) -> dict:
    """Finalize the returned view after enrichment and current-policy filtering."""
    events = ordered(list({event["id"]: event for event in value["events"]}.values()))
    for position, item in enumerate(events):
        item["position"] = position
    value["events"] = events
    value.setdefault("session_totals", dict(value["counts"]))
    counts = {family: sum(e["family"] == family for e in events) for family in FAMILIES}
    counts.update(
        events=len(events),
        records=sum(e["kind"] == "memory.record_retained" for e in events),
        sounds=sum(e["kind"] == "sounding.rendered" for e in events),
        failures=sum(is_failure(e) for e in events),
    )
    for name, ref in (
        ("runs", "run"),
        ("programs", "program"),
        ("attention_paths", "chain"),
        ("discoveries", "discovery"),
    ):
        counts[name] = len(
            {e.get("refs", {}).get(ref) for e in events if e.get("refs", {}).get(ref)}
        )
    value["counts"] = counts
    value["counts_scope"] = "returned_view"
    return value


def timeline(receipts: Receipts, key: str, *, basis: str = "reconstructed_from_receipt") -> dict:
    """One execution's complete reconstructed timeline."""
    kind, _, identifier = key.partition(":")
    if kind not in SESSION_KINDS or not identifier:
        raise ValueError(f"unknown session {key!r}")
    b = _Builder(receipts)
    status = started = ended = None
    if kind == "run":
        run = b.runs.get(identifier)
        if run is None:
            raise KeyError(key)
        b.run(identifier, lane=b.lane("listener-1", role="listener"), basis=basis)
        status, started, ended = run.get("status"), run.get("created_at"), run.get("updated_at")
    elif kind in {"loop", "chain"}:
        program = b.programs.get(identifier)
        if program is None or _program_kind(program) != kind:
            raise KeyError(key)
        b.program(
            identifier,
            lane=b.lane("listener-1", role="listener", program=identifier),
            basis=basis,
            swarm=_str(program.get("swarm_id"), 100),
        )
        status, started, ended = (
            program.get("status"),
            program.get("created_at"),
            program.get("updated_at"),
        )
    elif kind == "swarm":
        swarm = b.swarms.get(identifier)
        if swarm is None:
            raise KeyError(key)
        agents = [a for a in swarm.get("agent_ids") or [] if isinstance(a, str)]
        lanes = {
            agent: b.lane(f"listener-{index + 1}", role="listener", program=agent, swarm=identifier)
            for index, agent in enumerate(agents)
        }
        b.add(b.safe(f"swarms[id={identifier}]", swarm_events, swarm, basis=basis, lanes=lanes))
        for agent in agents:
            b.program(agent, lane=lanes[agent], basis=basis, swarm=identifier)
        status = _swarm_status([b.programs[a] for a in agents if a in b.programs])
        started = swarm.get("created_at")
    elif kind == "attention":
        chain = b.chains.get(identifier)
        if chain is None:
            raise KeyError(key)
        b.chain(identifier, lane=b.lane("listener-1", role="reasoner"), basis=basis, forks=True)
        status, started, ended = (
            chain.get("status"),
            chain.get("created_at"),
            chain.get("updated_at"),
        )
    elif kind == "session":
        session = receipts.by_id("listening_sessions").get(identifier)
        if session is None:
            raise KeyError(key)
        lane = b.lane("listener-1", role="listener", session=identifier)
        b.add(
            b.safe(
                f"sessions[id={identifier}]",
                listening_session_events,
                session,
                receipts.reports,
                basis=basis,
                lane=lane,
            )
        )
        for rid in session.get("runs") or []:
            if isinstance(rid, str):
                b.run(rid, lane=lane, basis=basis)
        status, started, ended = (
            session.get("state"),
            session.get("started_at"),
            session.get("ended_at"),
        )
    elif kind == "discovery":
        discovery = b.discoveries.get(identifier)
        if discovery is None:
            raise KeyError(key)
        b.discovery(discovery, lane=b.lane("listener-1", role="listener"), basis=basis)
        status, started, ended = (
            discovery.get("status"),
            discovery.get("created_at"),
            discovery.get("updated_at"),
        )
    b.operations(basis)
    b.records(basis)
    limits = b.graph(basis, clock_value(started))
    events = ordered(b.events)
    for position, item in enumerate(events):
        item["position"] = position
    first, last = _span(events)
    counts = {family: sum(e["family"] == family for e in events) for family in FAMILIES}
    counts.update(
        events=len(events),
        runs=len(b.member_runs),
        programs=len(b.member_programs),
        attention_paths=len(b.member_chains),
        discoveries=len(b.member_discoveries),
        records=sum(e["kind"] == "memory.record_retained" for e in events),
        sounds=sum(e["kind"] == "sounding.rendered" for e in events),
        failures=sum(is_failure(e) for e in events),
    )
    return {
        "contract": CONTRACT_TIMELINE,
        "session": _compact(
            {
                "key": key,
                "kind": kind,
                "id": identifier,
                "status": status,
                "started_at": clock_value(started) or first,
                "ended_at": clock_value(ended) or last,
            }
        ),
        "basis": basis,
        "lanes": list(b.lanes.values()),
        "counts": counts,
        "events": events,
        "boundaries": [
            {"kind": k, "id": i, "reason": reason}
            for (k, i), reason in sorted(b.boundaries.items())
        ],
        "problems": b.problems,
        "limits": {
            "graph_window": limits,
            "note": "The graph reuses the Observatory projection and its windows; past a window, nodes are omitted and this says so.",
        },
        "cannot_establish": CANNOT_ESTABLISH,
    }


# ── reading frozen stores ────────────────────────────────────────────────────


def read_payloads(conn, table: str, label: str, problems: list[dict]) -> list[dict]:
    """One JSON document per row; a malformed row is a stated problem, not a crash."""
    import sqlite3

    try:
        rows = conn.execute(f'SELECT payload FROM "{table}"').fetchall()
    except sqlite3.Error as exc:
        problems.append({"locator": label, "reason": f"unreadable: {type(exc).__name__}"})
        return []
    out = []
    for index, (payload,) in enumerate(rows):
        try:
            value = json.loads(payload)
        except (TypeError, ValueError):
            value = None
        if not isinstance(value, dict) or not isinstance(value.get("id"), str):
            problems.append({"locator": f"{label}[{index}]", "reason": "malformed receipt"})
            continue
        out.append(value)
    return out
