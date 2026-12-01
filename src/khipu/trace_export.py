"""The complete trace for a publication case (`centaur/publication-case/v2`).

Finding P0-03. Version 1 carried accounts, claims, assets and limited lineage —
what Akousmata holds. It did not carry the run that admitted the source, the
decision a reasoner reached, the authority under which a branch ran, the job that
generated a sound, or the review that listened to it afterwards. Those receipts
exist; they live in Khipu's own control and program stores, and nothing
joined them.

So a case exported at v1 could show that several accounts of a sound existed, but
not that a reasoner had stopped and a separately authorised branch had run
anyway — which is the argument the paper actually makes.

Version 2 is **additive**. Every v1 section keeps its name, shape and meaning, and
a v1 reader is still correct about what it reads. The trace arrives beside them.

Three rules this module does not bend:

* **An edge names its receipt.** Every relation carries the field it was read
  from, or is declared `deterministic_derived` and says what it was derived from.
  Nothing is joined because two things sit near each other.
* **Clocks keep their own names.** A run's `created_at`, a step's `at` and a
  record's `created_at` are three different clocks and never collapse into one
  ordering.
* **Absence is a state.** A store that could not be read, a run that failed, a
  reasoner that stopped — each is exported as what it is. A failed run is not
  omitted to make the case look clean.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from . import lineage_attestation
from .export_safety import digest

CONTRACT = "centaur/publication-case/v2"

#: Where Khipu keeps the receipts v1 never reached.
CONTROL_STORES = {
    "runs": "station/control/control.sqlite3",
    "programs": "station/control/programs.sqlite3",
    "situated": "station/situated/chains.sqlite3",
    "oida": "oida/owner-journal.sqlite3",
}

#: Field origins, per plan §3.3. A value is exactly one of these.
ORIGINS = ("imported", "deterministic_derived", "editorial", "constructed", "unavailable")


def _origin(value, origin: str, basis: str) -> dict:
    """Wrap a value with where it came from, so a reader never has to guess."""
    if origin not in ORIGINS:
        raise ValueError(f"unknown field origin {origin!r}")
    return {"value": value, "origin": origin, "basis": basis}


@dataclass
class TraceSources:
    """The control stores, already frozen, plus whatever could not be opened."""

    connections: dict[str, sqlite3.Connection] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)

    def owner_record_reference(self, identifier: str) -> dict | None:
        conn = self.connections.get("oida")
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT payload FROM snapshots WHERE kind=? AND subject=?",
                ("record_reference", identifier),
            ).fetchone()
        except sqlite3.Error as exc:
            self.unavailable["oida.record_references"] = f"{type(exc).__name__}: {exc}"
            return None
        if row is None:
            return None
        value = json.loads(row[0])
        if not isinstance(value, dict) or value.get("akousma_id") != identifier:
            raise ValueError("Malformed Oída record reference; export refused")
        return value

    def owner_operation(self, identifier: str) -> dict | None:
        """Exact operation snapshot from the frozen Oída journal, never a stage alias."""
        conn = self.connections.get("oida")
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT payload FROM snapshots WHERE kind=? AND subject=?",
                ("operation", identifier),
            ).fetchone()
        except sqlite3.Error as exc:
            self.unavailable["oida.snapshots"] = f"{type(exc).__name__}: {exc}"
            return None
        if row is None:
            return None
        value = json.loads(row[0])
        if (
            not isinstance(value, dict)
            or value.get("id") != identifier
            or value.get("contract") != "oida/operation-receipt/v1"
        ):
            raise ValueError("Malformed Oída operation receipt; export refused")
        return value

    def rows(self, store: str, table: str) -> list[dict]:
        conn = self.connections.get(store)
        if conn is None:
            return []
        try:
            raw = conn.execute(f'SELECT payload FROM "{table}"').fetchall()
        except sqlite3.Error as exc:
            self.unavailable[f"{store}.{table}"] = f"{type(exc).__name__}: {exc}"
            return []
        out = []
        for (payload,) in raw:
            try:
                document = json.loads(payload)
                if not isinstance(document, dict):
                    raise ValueError("receipt is not an object")
                out.append(document)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Malformed trace receipt in {store}.{table}; export refused"
                ) from exc
        return out


def open_sources(snapshots: dict[str, object], unavailable: dict[str, str]) -> TraceSources:
    """Build a TraceSources from already-frozen snapshots.

    Snapshots are taken by the caller so that the trace is read from the same
    frozen moment as the records, and so this module never touches a live store.
    """
    connections = {name: snap.connect() for name, snap in snapshots.items()}
    return TraceSources(connections=connections, unavailable=dict(unavailable))


#: Result fields that make a run the *producer* of a record, rather than merely a
#: receipt that mentions it. A reasoning chain quoting an earlier record is a real
#: relationship, but it is not the same relationship, and the two must not be
#: filed under one word.
# Only the result identity establishes this relation. A parent/context ID inside
# a review, or a retention receipt about an existing record, does not.
PRODUCING_PATHS = (("record_id",), ("generation_review", "record_id"))


def _contains_reference(value, identifiers: set[str]) -> bool:
    """Only exact scalar values are references; prose and ID prefixes are not."""
    if isinstance(value, str):
        return value in identifiers
    if isinstance(value, dict):
        return any(_contains_reference(item, identifiers) for item in value.values())
    if isinstance(value, list):
        return any(_contains_reference(item, identifiers) for item in value)
    return False


def _ids(value, label: str) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"Malformed native membership: {label}")
    return set(value)


def _program_runs(program: dict) -> set[str]:
    references = _ids(program.get("run_ids"), "program.run_ids")
    events = program.get("events")
    if events is None:
        events = []
    if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
        raise ValueError("Malformed native membership: program.events")
    for event in events:
        run = event.get("run_id")
        if run is not None:
            if not isinstance(run, str) or not run:
                raise ValueError("Malformed native membership: event.run_id")
            references.add(run)
    return references


def _unique_native_ids(rows: list[dict], label: str) -> None:
    identifiers = [row.get("id") for row in rows]
    if any(not isinstance(item, str) or not item for item in identifiers):
        raise ValueError(f"Missing native identity in {label}")
    if len(identifiers) != len(set(identifiers)):
        raise ValueError(f"Duplicate native identity in {label}")


def _match(run: dict, record_ids: set[str]) -> dict | None:
    """How this run relates to the case's records, or None.

    An earlier version answered yes/no by testing whether any record id appeared
    anywhere in the serialised receipt. That over-matched: a later run carries
    earlier record ids inside its `reasoning_chain` as context, so one record
    pulled in three runs and each looked equally like "the run for this case".

    Co-occurrence in one document is not membership — the same rule applied to
    edges in P1-16. The match is now classified and the matching field named, so
    a reader can see why a run is here and contest it.
    """
    if not record_ids:
        return None

    results = run.get("results") or {}
    sharing = results.get("analysis_receipt")
    if sharing is not None and (
        not isinstance(sharing, dict)
        or ("reused" in sharing and not isinstance(sharing["reused"], bool))
    ):
        raise ValueError("Malformed analysis reuse receipt")
    reused = isinstance(sharing, dict) and sharing.get("reused") is True
    produced: list[str] = []
    reuse_fields: list[str] = []
    initial, initial_locator = _listening_account(run)
    if initial in record_ids and initial != results.get("record_id"):
        (reuse_fields if reused else produced).append(initial_locator)
    for index, move in _relistening_moves(run):
        if move.get("status") == "complete" and move.get("record_id") in record_ids:
            produced.append(f"results.reasoning_chain.moves[{index}].record_id")
    for field_path in PRODUCING_PATHS:
        value = results
        for part in field_path:
            value = value.get(part) if isinstance(value, dict) else None
        if isinstance(value, str) and value in record_ids:
            destination = (
                reuse_fields
                if reused and field_path == ("record_id",) and value == initial
                else produced
            )
            destination.append("results." + ".".join(field_path))

    mentioned: list[str] = []
    for key, value in results.items():
        if key == "record_id":
            continue
        if key == "generation_review" and isinstance(value, dict):
            # Preserve the distinction within a single nested receipt: the
            # parent is mentioned, while record_id names the resulting review.
            for nested, reference in value.items():
                if nested != "record_id" and _contains_reference(reference, record_ids):
                    mentioned.append(f"results.generation_review.{nested}")
            continue
        if _contains_reference(value, record_ids):
            mentioned.append(f"results.{key}")

    if not produced and not mentioned and not reuse_fields:
        return None
    return {
        "relation_to_case": "produced"
        if produced
        else "reused_analysis"
        if reuse_fields
        else "mentions_only",
        "producing_fields": sorted(set(produced)),
        "reusing_fields": reuse_fields,
        "mentioning_fields": sorted(set(mentioned)),
        "note": (
            "This run wrote one of the case's records."
            if produced
            else "This run consumed a named producer's analysis; it did not newly produce the reused account."
            if reuse_fields
            else "This run names one of the case's records as context — most often "
            "inside a reasoning chain — but did not write it. It is included so "
            "the relationship is visible, and labelled so it is not mistaken for "
            "the run that produced the case."
        ),
    }


def _clock(kind: str, timestamp, note: str) -> dict | None:
    if not timestamp:
        return None
    return {"kind": kind, "timestamp": timestamp, "note": note}


def _run_operations(run: dict) -> list[dict]:
    """One operation per recorded stage, with the stage's own clock."""
    operations = []
    run_id = run.get("id")
    for index, step in enumerate(run.get("steps") or []):
        stage = step.get("stage")
        operations.append(
            {
                "operation_id": f"{run_id}#step{index}",
                "kind": stage,
                "run_id": run_id,
                "detail": step.get("detail"),
                "latency_ms": step.get("latency_ms"),
                "clocks": [
                    c
                    for c in [
                        _clock("execution", step.get("at"), f"run step {index}, stage {stage}")
                    ]
                    if c
                ],
                "evidence": {"locator": f"runs[{run_id}].steps[{index}]", "origin": "imported"},
            }
        )
    return operations


def _listening_reference(run: dict) -> tuple[str | None, str]:
    results = run.get("results") or {}
    sharing = results.get("analysis_receipt") or {}
    field = (
        "analysis_receipt.operation_id"
        if sharing.get("reused") is True
        else "listening_operation_id"
    )
    identifier = (
        sharing.get("operation_id")
        if sharing.get("reused") is True
        else results.get("listening_operation_id")
    )
    if identifier is not None and (not isinstance(identifier, str) or not identifier.strip()):
        raise ValueError("Malformed listening operation identity")
    return identifier, f"runs[{run.get('id')}].results.{field}"


def _listening_account(run: dict) -> tuple[str | None, str]:
    """Initial account, not the final subject after situated re-listening.

    Older runs lack listening_record_id. Their ordered chain starts with the
    admitted account, but is evidence only when its contract, parent and final
    subject bind it to this run. Arbitrary nested record lists are not evidence.
    """
    results = run.get("results") or {}
    explicit = results.get("listening_record_id")
    if explicit is not None and (not isinstance(explicit, str) or not explicit.strip()):
        raise ValueError("Malformed initial listening account")
    chain = results.get("reasoning_chain")
    initial = None
    if (
        isinstance(chain, dict)
        and chain.get("contract") == "listening-swarm/reasoning-chain/v1"
        and "record_ids" in chain
    ):
        ids = chain["record_ids"]
        if (
            chain.get("parent_id") != run.get("id")
            or not run.get("id")
            or not isinstance(ids, list)
            or not ids
            or any(not isinstance(i, str) or not i.strip() for i in ids)
            or chain.get("record_id") != results.get("record_id")
            or chain.get("record_id") not in ids
        ):
            raise ValueError("Unbound or malformed initial listening chain")
        initial = ids[0]
        if explicit is not None and explicit != initial:
            raise ValueError("Initial listening account and chain disagree")
    if explicit is not None:
        return explicit, "results.listening_record_id"
    if initial is not None:
        return initial, "results.reasoning_chain.record_ids[0]"
    return results.get("record_id"), "results.record_id"


def _relistening_moves(run: dict) -> list[tuple[int, dict]]:
    chain = (run.get("results") or {}).get("reasoning_chain")
    if not isinstance(chain, dict) or chain.get("contract") != "listening-swarm/reasoning-chain/v1":
        return []
    _listening_account(run)  # validates run binding, initial and final references
    moves = chain.get("moves", [])
    if not isinstance(moves, list) or any(not isinstance(m, dict) for m in moves):
        raise ValueError("Malformed re-listening moves")
    result = []
    for index, move in enumerate(moves):
        if move.get("action") != "relisten":
            continue
        if chain.get("parent_id") != run.get("id") or not isinstance(chain.get("record_ids"), list):
            raise ValueError("Unbound re-listening moves")
        parent, child = move.get("from_record_id"), move.get("record_id")
        if not isinstance(parent, str) or parent not in chain["record_ids"]:
            raise ValueError("Re-listening parent outside bound chain")
        if child is not None and (
            not isinstance(child, str) or child not in chain["record_ids"] or child == parent
        ):
            raise ValueError("Re-listening child outside bound chain")
        if move.get("status") == "complete" and not child:
            raise ValueError("Completed re-listening lacks an account")
        result.append((index, move))
    return result


def _decisions(run: dict) -> list[dict]:
    """Proposal, decision and authority kept apart (plan §3.2).

    The reasoner's answer, the decision id and the authority under which a branch
    ran are three records. Collapsing them is how a proposal comes to look like a
    permission.
    """
    results = run.get("results") or {}
    out = []

    decision_id = results.get("reasoning_decision_id")
    if decision_id:
        chain = results.get("reasoning_chain") or {}
        out.append(
            {
                "kind": "reasoning_decision",
                "decision_id": decision_id,
                "chain_id": chain.get("id"),
                "chain_contract": chain.get("contract"),
                "status": chain.get("status"),
                "answer": results.get("reasoning_answer"),
                "reasoner": results.get("reasoner"),
                "clocks": [
                    c
                    for c in [
                        _clock("execution", chain.get("created_at"), "reasoning chain created")
                    ]
                    if c
                ],
                "evidence": {
                    "locator": f"runs[{run.get('id')}].results.reasoning_decision_id",
                    "origin": "imported",
                },
            }
        )

    for name in ("initial_authority", "action_authority", "generation_authority"):
        authority = results.get(name)
        if not isinstance(authority, dict):
            continue
        out.append(
            {
                "kind": "authority",
                "authority_id": f"{run.get('id')}#{name}",
                "authority_role": name,
                "contract": authority.get("contract"),
                "operation_type": authority.get("operation_type"),
                "initiator_class": authority.get("initiator_class"),
                "authority_source": authority.get("authority_source"),
                "execution_state": authority.get("execution_state"),
                "context_linkage": authority.get("context_linkage"),
                # The distinction the paper turns on: a branch that ran under its
                # own authority rather than because a reasoner permitted it.
                "independent_branch": authority.get("independent_branch"),
                "is_authorizing": authority.get("is_authorizing"),
                "evidence": {
                    "locator": f"runs[{run.get('id')}].results.{name}",
                    "origin": "imported",
                },
            }
        )

    for index, branch in enumerate(results.get("independent_branches") or []):
        out.append(
            {
                "kind": "independent_branch",
                "branch_id": f"{run.get('id')}#branch{index}",
                "branch": branch.get("branch"),
                "initiator_class": branch.get("initiator_class"),
                # What the reasoner actually did. "stop" here is the whole point:
                # the branch ran after a stop, under separate authority.
                "reasoning_action": branch.get("reasoning_action"),
                "authority_source": branch.get("authority_source"),
                "context_linkage": branch.get("context_linkage"),
                "evidence": {
                    "locator": f"runs[{run.get('id')}].results.independent_branches[{index}]",
                    "origin": "imported",
                },
            }
        )
    return out


def _jobs_and_outputs(run: dict) -> list[dict]:
    results = run.get("results") or {}
    out = []
    for index, job in enumerate(results.get("generation_jobs") or []):
        out.append(
            {
                "kind": "generation_job",
                "job_id": job.get("job_id"),
                "status": job.get("status"),
                "mode": job.get("mode"),
                "provider": job.get("provider"),
                "model": job.get("model"),
                "evidence": {
                    "locator": f"runs[{run.get('id')}].results.generation_jobs[{index}]",
                    "origin": "imported",
                },
            }
        )
    for index, sound in enumerate(results.get("sounds") or []):
        out.append(
            {
                "kind": "generated_output",
                "sound_key": sound.get("key"),
                "sound_id": sound.get("sound_id"),
                "title": sound.get("title"),
                "duration_seconds": sound.get("duration"),
                "provider": sound.get("provider"),
                "clocks": [
                    c
                    for c in [
                        _clock("execution", sound.get("created_at"), "generated sound created")
                    ]
                    if c
                ],
                "evidence": {
                    "locator": f"runs[{run.get('id')}].results.sounds[{index}]",
                    "origin": "imported",
                },
            }
        )
    return out


def _edges(run: dict, record_ids: set[str]) -> list[dict]:
    """Typed edges, each naming the receipt field that establishes it."""
    results = run.get("results") or {}
    run_id = run.get("id")
    edges: list[dict] = []

    def edge(frm, to, relation, traffic, locator, origin, note):
        edges.append(
            {
                "from": frm,
                "to": to,
                "relation": relation,
                "traffic": traffic,
                "basis": {"locator": locator, "origin": origin, "note": note},
                "both_ends_in_case": (frm in record_ids or frm is None)
                and (to in record_ids or to is None),
            }
        )

    # The join P1-02 says Akousmata cannot express: a generated sound reviewed as
    # a new subject, whose parent is the listening it was made from. Akousmata's
    # lineage_edges table is empty, so this edge exists only here, and says so.
    review = results.get("generation_review")
    if isinstance(review, dict) and review.get("parent_record_id") and review.get("record_id"):
        edge(
            review["parent_record_id"],
            review["record_id"],
            "generated_descendant_review",
            "audio",
            f"runs[{run_id}].results.generation_review",
            "imported",
            "The run receipt records the generated sound's parent account and the "
            "record that reviewed it. The owner's lineage table carries no edge "
            "for this, so the join lives here and nowhere else.",
        )
        edges[-1]["independent_corroboration"] = review.get("independent_corroboration")
        edges[-1]["limitation"] = review.get("limitation")

    # The listening that produced the case's account.
    record_id, account_locator = _listening_account(run)
    operation_id, operation_locator = _listening_reference(run)
    if record_id and operation_id:
        edge(
            operation_id,
            record_id,
            "listening_produced_account",
            "context",
            operation_locator,
            "deterministic_derived",
            f"The native operation is joined to {account_locator}; a later final subject is not the initial operation's output.",
        )

    # A stop followed by a separately authorised branch.
    for index, branch in enumerate(results.get("independent_branches") or []):
        if branch.get("reasoning_action") == "stop":
            edge(
                results.get("reasoning_decision_id"),
                f"{run_id}#branch{index}",
                "ran_under_separate_authority",
                "control",
                f"runs[{run_id}].results.independent_branches[{index}]",
                "imported",
                "The reasoner stopped. This branch ran anyway, under the "
                "authority named in the receipt. A stop is not a prohibition on "
                "an independently authorised action.",
            )
    return edges


def build_trace(sources: TraceSources, record_ids: set[str], *, case_id: str) -> dict:
    """The case's runs, programs and Swarms, joined to its records."""
    all_runs = sources.rows("runs", "runs")
    _unique_native_ids(all_runs, "runs")
    matched = [(r, _match(r, record_ids)) for r in all_runs]
    matched = [(r, m) for r, m in matched if m is not None]
    runs = [r for r, _ in matched]
    match_by_run = {r.get("id"): m for r, m in matched}
    run_ids = {r.get("id") for r in runs}
    all_programs = sources.rows("programs", "programs")
    _unique_native_ids(all_programs, "programs")
    references = {p.get("id"): _program_runs(p) for p in all_programs}
    seeded_programs = [
        p
        for p in all_programs
        if p.get("parent_id") in run_ids
        or _match(p, record_ids) is not None
        or references[p.get("id")] & run_ids
    ]
    seeded_ids = {p.get("id") for p in seeded_programs}
    all_swarms = sources.rows("programs", "swarms")
    _unique_native_ids(all_swarms, "swarms")
    swarm_members = {s.get("id"): _ids(s.get("agent_ids"), "swarm.agent_ids") for s in all_swarms}
    swarm_ids = {p.get("swarm_id") for p in seeded_programs if p.get("swarm_id")}
    swarm_ids.update(s.get("id") for s in all_swarms if swarm_members[s.get("id")] & seeded_ids)
    swarms = [s for s in all_swarms if s.get("id") in swarm_ids]
    agent_ids = set().union(*(swarm_members[s.get("id")] for s in swarms))
    programs = [
        p
        for p in all_programs
        if p.get("id") in seeded_ids | agent_ids or p.get("swarm_id") in swarm_ids
    ]
    # Include recordless failed/stopped members through explicit scheduler links.
    # Their membership is not reclassified as production of a selected record.
    program_run_ids = set().union(*(references[p.get("id")] for p in programs))
    for identifier in program_run_ids & match_by_run.keys():
        if match_by_run[identifier]["relation_to_case"] == "mentions_only":
            match_by_run[identifier] = {
                **match_by_run[identifier],
                "relation_to_case": "program_member",
                "program_ids": sorted(
                    p["id"] for p in programs if identifier in references[p.get("id")]
                ),
                "note": "Explicit selected-program membership; the record is mentioned as context, not produced.",
            }
    for run in all_runs:
        identifier = run.get("id")
        if identifier in program_run_ids and identifier not in match_by_run:
            match_by_run[identifier] = {
                "relation_to_case": "program_member",
                "producing_fields": [],
                "mentioning_fields": [],
                "program_ids": sorted(
                    p["id"] for p in programs if identifier in references[p.get("id")]
                ),
                "note": "Explicit run_ids/event run_id membership in a selected program; not proof of record production.",
            }
    runs = [r for r in all_runs if r.get("id") in match_by_run]
    run_ids = {r.get("id") for r in runs}
    producing = [r for r in runs if match_by_run[r.get("id")]["relation_to_case"] == "produced"]

    operations: list[dict] = []
    decisions: list[dict] = []
    jobs: list[dict] = []
    edges: list[dict] = []
    failures: list[dict] = []
    owner_operations: dict[str, dict] = {}

    for run in runs:
        if match_by_run.get(run.get("id"), {}).get("relation_to_case") not in {
            "produced",
            "program_member",
            "reused_analysis",
        }:
            # A run that only mentions a record contributes its identity and its
            # relationship, not its operations: attributing another run's stages
            # to this case would be the co-occurrence error again, one level up.
            continue
        operations.extend(_run_operations(run))
        identifier, operation_locator = _listening_reference(run)
        if identifier:
            if not isinstance(identifier, str):
                raise ValueError("Malformed listening operation identity")
            receipt = sources.owner_operation(identifier)
            if receipt is not None:
                initial_account, _ = _listening_account(run)
                if receipt.get("akousma_id") != initial_account:
                    raise ValueError("Owner operation and Khipu record reference disagree")
                projected = {
                    "operation_id": identifier,
                    "kind": "owner_operation",
                    "owner": "oida",
                    "actor_id": "oida",
                    "owner_receipt": receipt,
                    "source_sha256": digest(receipt),
                    "clocks": [
                        c
                        for c in [
                            _clock(
                                "execution",
                                receipt.get("updated_at"),
                                "owner operation last updated, not source time",
                            )
                        ]
                        if c
                    ],
                    "evidence": {
                        "locator": f"oida.snapshots[operation:{identifier}]",
                        "origin": "imported",
                    },
                }
                if identifier not in owner_operations:
                    owner_operations[identifier] = projected
                    operations.append(projected)
                edges.append(
                    {
                        "from": run["id"],
                        "to": identifier,
                        "relation": "receipt_membership",
                        "traffic": "unknown",
                        "basis": {
                            "locator": operation_locator,
                            "origin": "deterministic_derived",
                            "note": "Explicit native owner operation reference; not a stage alias, chronology or permission.",
                        },
                        "both_ends_in_case": True,
                    }
                )
        for index, move in _relistening_moves(run):
            locator = f"runs[{run['id']}].results.reasoning_chain.moves[{index}]"
            move_id = f"{run['id']}#relisten{index}"
            operations.append(
                {
                    "operation_id": move_id,
                    "kind": "relistening",
                    "run_id": run["id"],
                    "status": move.get("status"),
                    "move_receipt": move,
                    "clocks": [
                        c
                        for c in [
                            _clock("execution", move.get("at"), "recorded re-listening move time")
                        ]
                        if c
                    ],
                    "evidence": {"locator": locator, "origin": "imported"},
                    "detail": "Recorded re-listening move; distinct from its owner operation receipt",
                }
            )
            edges.append(
                {
                    "from": run["id"],
                    "to": move_id,
                    "relation": "receipt_membership",
                    "traffic": "unknown",
                    "basis": {"locator": locator, "origin": "deterministic_derived"},
                    "both_ends_in_case": True,
                }
            )
            child = move.get("record_id")
            if move.get("status") != "complete" or not child:
                continue
            reference = sources.owner_record_reference(child)
            owner_id = reference.get("operation_id") if reference else None
            if owner_id is not None and (not isinstance(owner_id, str) or not owner_id.strip()):
                raise ValueError("Malformed re-listening owner operation identity")
            receipt = sources.owner_operation(owner_id) if owner_id else None
            if not receipt:
                sources.unavailable[f"relistening:{move_id}"] = (
                    "Exact owner record/operation receipt unavailable; no inferred operation identity"
                )
                continue
            if (
                receipt.get("status") != "complete"
                or receipt.get("akousma_id") != child
                or receipt.get("event_id") != reference.get("event_id")
            ):
                raise ValueError("Re-listening owner record and operation disagree")
            if owner_id not in owner_operations:
                projected = {
                    "operation_id": owner_id,
                    "kind": "owner_operation",
                    "owner": "oida",
                    "actor_id": "oida",
                    "owner_receipt": receipt,
                    "source_sha256": digest(receipt),
                    "record_reference_receipt": reference,
                    "clocks": [
                        c
                        for c in [
                            _clock(
                                "execution",
                                receipt.get("updated_at"),
                                "owner operation last updated",
                            )
                        ]
                        if c
                    ],
                    "evidence": {
                        "locator": f"oida.snapshots[operation:{owner_id}]",
                        "origin": "imported",
                    },
                }
                owner_operations[owner_id] = projected
                operations.append(projected)
            edges.append(
                {
                    "from": move_id,
                    "to": owner_id,
                    "relation": "receipt_membership",
                    "traffic": "unknown",
                    "basis": {
                        "locator": locator,
                        "origin": "deterministic_derived",
                        "note": "Exact owner record_reference and operation receipts agree; not an inferred ID.",
                    },
                    "both_ends_in_case": True,
                }
            )
            edges.append(
                {
                    "from": owner_id,
                    "to": child,
                    "relation": "listening_produced_account",
                    "traffic": "context",
                    "basis": {
                        "locator": locator + ".record_id",
                        "origin": "deterministic_derived",
                        "note": "Completed run-bound move joined through the exact Oída record and operation receipts.",
                    },
                    "both_ends_in_case": child in record_ids,
                }
            )
        decisions.extend(_decisions(run))
        jobs.extend(_jobs_and_outputs(run))
        edges.extend(_edges(run, record_ids))
        # P2-05: a failed or needs_review run stays visible, with its reason.
        if run.get("status") != "complete":
            failures.append(
                {
                    "run_id": run.get("id"),
                    "status": run.get("status"),
                    "stage_reached": run.get("stage"),
                    "error": run.get("error"),
                    "evidence": {"locator": f"runs[{run.get('id')}].status", "origin": "imported"},
                    "note": (
                        "Retained as it settled. A run that failed or needs review "
                        "is evidence; omitting it would make the case look cleaner "
                        "than it was."
                    ),
                }
            )

    # Verify projected references without manufacturing missing identities. The
    # later Station identity-registry phase will materialize boundary objects.
    known = (
        record_ids
        | run_ids
        | {p.get("id") for p in programs}
        | {s.get("id") for s in swarms}
        | {o.get("operation_id") for o in operations}
        | {d.get(k) for d in decisions for k in ("decision_id", "authority_id", "branch_id")}
        | {j.get(k) for j in jobs for k in ("job_id", "sound_id", "sound_key")}
    ) - {None}
    unresolved = [
        {
            "edge_index": i,
            "endpoint": side,
            "identity": edge.get(side),
            "status": "unresolved_or_outside_selection",
        }
        for i, edge in enumerate(edges)
        for side in ("from", "to")
        if edge.get(side) not in known
    ]
    missing_swarms = sorted(swarm_ids - {s.get("id") for s in swarms})
    missing_parents = sorted(
        {p["parent_id"] for p in programs if p.get("parent_id") and p["parent_id"] not in known}
    )
    missing_program_runs = sorted(program_run_ids - run_ids)
    missing_swarm_programs = sorted(agent_ids - {p.get("id") for p in programs})

    return {
        "contract": CONTRACT,
        "case_id": case_id,
        "runs": [
            {
                "run_id": run.get("id"),
                "source_sha256": digest(run),
                "relation_to_case": match_by_run.get(run.get("id")),
                "status": run.get("status"),
                "initiator_class": run.get("initiator_class"),
                "stage": run.get("stage"),
                "clocks": [
                    c
                    for c in [
                        _clock("execution", run.get("created_at"), "run created"),
                        _clock("execution", run.get("updated_at"), "run last updated"),
                    ]
                    if c
                ],
                "effective_retention": run.get("effective_retention"),
                "retention_receipt": (run.get("results") or {}).get("retention_receipt"),
                "pass_provenance": (run.get("results") or {}).get("pass_provenance"),
                "analysis_receipt": (run.get("results") or {}).get("analysis_receipt"),
                "listening_count": (run.get("results") or {}).get("listening_count"),
                "absence_count": (run.get("results") or {}).get("absence_count"),
            }
            for run in runs
        ],
        "programs": [
            {
                "program_id": p.get("id"),
                "swarm_id": p.get("swarm_id"),
                "role": p.get("role") or (p.get("plan") or {}).get("role"),
                "status": p.get("status"),
                "cycle": p.get("cycle"),
                "step": p.get("step"),
                "stopping_reason": p.get("stopping_reason"),
                "parent_id": p.get("parent_id"),
                "plan": p.get("plan"),
                "events": p.get("events"),
                "run_ids": p.get("run_ids"),
                "source_sha256": digest(p),
            }
            for p in programs
        ],
        "swarms": [
            {
                "swarm_id": s.get("id"),
                "status": s.get("status"),
                "agent_ids": s.get("agent_ids"),
                "source_sha256": digest(s),
            }
            for s in swarms
        ],
        "operations": operations,
        "decisions": decisions,
        "jobs_and_outputs": jobs,
        "edges": edges,
        "failures": failures,
        # P1-02, second half. The records in this case were written with an empty
        # parent_akousma_ids, and rule 7 forbids rewriting them. So the join is
        # attested separately, in Khipu's own voice, and marked as
        # deterministic_derived rather than posing as owner-native lineage.
        "lineage_attestations": lineage_attestation.attest_all(
            [
                r
                for r, m in [(r, match_by_run.get(r.get("id"), {})) for r in runs]
                if m.get("relation_to_case") == "produced"
            ]
        ),
        "completeness": {
            "status": "partial"
            if unresolved
            or missing_swarms
            or missing_parents
            or missing_program_runs
            or missing_swarm_programs
            or sources.unavailable
            else "selected_references_resolved",
            "reference_checks": {
                "unresolved_edge_endpoints": unresolved,
                "missing_swarm_ids": missing_swarms,
                "missing_parent_ids": missing_parents,
                "missing_program_run_ids": missing_program_runs,
                "missing_swarm_program_ids": missing_swarm_programs,
                "scope": "projected references only; no global atomicity or complete native-trace claim",
            },
            "runs_considered": len(all_runs),
            "runs_selected": len(runs),
            "runs_producing": len(producing),
            "runs_reusing_analysis": sum(
                bool(m.get("reusing_fields")) for m in match_by_run.values()
            ),
            "reuse_count_scope": "Runs reusing a selected account; may overlap runs producing a different selected review. Not distinct inference or independent-witness counts.",
            "runs_mentioning_only": sum(
                m["relation_to_case"] == "mentions_only" for m in match_by_run.values()
            ),
            "runs_program_members": sum(
                m["relation_to_case"] == "program_member" for m in match_by_run.values()
            ),
            "selection_rule": (
                "a run is selected when its receipt names one of this case's record "
                "ids. Each run states whether it produced a record, reused analysis, or only "
                "mentions one as context, with the matching fields named. "
                "Selected scheduler programs are joined by parent_id, run_ids or event run_id; "
                "their explicit Swarm siblings and run members remain visible, including "
                "recordless failures. Co-occurrence or an ID substring is not membership."
            ),
            "unavailable_stores": sources.unavailable,
            "note": (
                "Selected from the stores frozen for this export. This is the explicit "
                "record/program/Swarm selection, not every run in the workspace. "
                "Expanded contents require a fresh exact-content disclosure approval."
            ),
        },
        "not_carried": {
            "owner_lineage_edges": (
                "Akousmata's lineage_edges table is empty in this workspace, so the "
                "generated-descendant join is exported from Khipu's run "
                "receipt and is attributed to it. This is a projection join over an "
                "owner receipt, not an owner-native lineage edge."
            ),
        },
    }
