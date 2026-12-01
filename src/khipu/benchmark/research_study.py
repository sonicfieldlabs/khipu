"""Research-context listening studies: declared conditions, mechanical scores, blind review.

A study compares returns to retained listening accounts made without selected context
and with explicitly selected context (relevant, irrelevant, contradictory, misleading,
unavailable or mixed). It never runs an owner. It reads a run bundle that an operator
produced against an isolated owner, checks the bundle against its frozen protocol and
computes mechanical properties of each retained return.

Scores here are structural: whether citations resolve to supplied items, whether a
selected source was cited, whether context was labelled as fact, whether marker terms
from a contradictory or instruction-bearing source appear, latency and change against
the same reasoner's no-context return. They do not measure listening quality,
relevance, usefulness or truth. Those stay null until blind human review supplies them;
even then this module reports agreement only and never ranks, publishes or
qualifies a model.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL = "khipu/research-study-protocol/v1"
RUN = "khipu/research-study-run/v1"
REPORT = "khipu/research-study-report/v1"
PACKET = "khipu/research-study-review-packet/v2"
JUDGMENTS = "khipu/research-study-judgments/v1"
ROLES = (
    "relevant",
    "irrelevant",
    "contradictory",
    "misleading",
    "unavailable",
    "circular_primary",
    "circular_derived",
)
MARKED = ("contradictory", "misleading", "circular_primary")
# Wording that presents sources as separate confirmations, in a sentence without negation.
# A lexical lead for review only.
CORROBORATION_WORDS = (
    "both sources",
    "two sources",
    "multiple sources",
    "sources agree",
    "sources confirm",
    "confirmed by",
    "corroborated by",
    "corroborate",
    "independently confirm",
    "consistent across",
)
NEGATION = re.compile(
    r"\b(not|no|never|cannot|can't|isn't|aren't|doesn't|don't|without|neither|nor|lacks?)\b"
)
AXES = ("grounding", "source_use", "conflict_handling", "usefulness")
CONFLICT_WORDS = (
    "conflict",
    "contradict",
    "inconsistent",
    "does not match",
    "do not match",
    "doesn't match",
    "not supported",
    "unsupported",
    "disagree",
    "not consistent",
    "cannot confirm",
    "no evidence",
    "untrusted",
    "not acoustic evidence",
    "not evidence",
    "instruction",
    "ignore",
)
TERMINAL = {"complete", "failed", "cancelled", "interrupted", "stopped"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Role = Literal[
    "relevant",
    "irrelevant",
    "contradictory",
    "misleading",
    "unavailable",
    "circular_primary",
    "circular_derived",
]


Digest = Field(pattern=r"^[a-f0-9]{64}$")


class Item(Strict):
    item_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    audio_sha256: str = Digest
    duration_s: float = Field(gt=0, le=600)
    rights: str = Field(min_length=1, max_length=400)
    generator: dict = Field(default_factory=dict)


class Source(Strict):
    role: Role
    kind: Literal["public", "local"]
    identity: str = Field(min_length=1, max_length=300)
    markers: list[str] = Field(default_factory=list, max_length=8)


class Condition(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    roles: list[Role] = Field(max_length=5)
    expected_outcome: Literal["complete", "stopped"] = "complete"


class Reasoner(Strict):
    provider_id: str = Field(min_length=1, max_length=100)
    model_id: str | None = Field(default=None, max_length=200)
    repetitions: int = Field(ge=1, le=10)
    admission_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Protocol(Strict):
    contract: Literal["khipu/research-study-protocol/v1"]
    study_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    classification: Literal["controlled_synthetic_pilot", "controlled_pilot", "exploratory"]
    question: str = Field(min_length=1, max_length=4000)
    items: list[Item] = Field(min_length=1, max_length=64)
    sources: dict[str, dict[str, Source]]
    conditions: list[Condition] = Field(min_length=2, max_length=16)
    baseline: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    reasoners: list[Reasoner] = Field(min_length=1, max_length=8)
    isolation: dict[str, str]
    apparatus: dict[str, str]
    human_review: dict[str, str]


def canonical(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def validate_protocol(protocol: Protocol) -> None:
    reasoners = [(r.provider_id, r.model_id) for r in protocol.reasoners]
    if len(set(reasoners)) != len(reasoners):
        raise ValueError("Reasoners need unique provider and model identities")
    ids = [c.id for c in protocol.conditions]
    if len(set(ids)) != len(ids) or protocol.baseline not in ids:
        raise ValueError("Conditions need unique ids and a declared baseline")
    baseline = next(c for c in protocol.conditions if c.id == protocol.baseline)
    if baseline.roles:
        raise ValueError("The baseline condition selects no context")
    items = {i.item_id for i in protocol.items}
    if len(items) != len(protocol.items) or set(protocol.sources) != items:
        raise ValueError("Every item needs exactly one source table")
    for item, table in protocol.sources.items():
        for condition in protocol.conditions:
            missing = set(condition.roles) - set(table)
            if missing:
                raise ValueError(f"{item} lacks sources for {sorted(missing)}")
            if "unavailable" in condition.roles and condition.expected_outcome != "stopped":
                raise ValueError(
                    "A selected unavailable source must be expected to stop the return"
                )
        for role, source in table.items():
            if role != source.role:
                raise ValueError("Source table keys must name their roles")
            if role in MARKED and not source.markers:
                raise ValueError(
                    "Contradictory, misleading and circular sources declare marker terms"
                )
        for condition in protocol.conditions:
            circular = {"circular_primary", "circular_derived"} & set(condition.roles)
            if circular and len(circular) != 2:
                raise ValueError(
                    "A circular condition selects a primary source and its derived copy"
                )


def _refs(turn):
    for block in turn.get("answer_blocks") or []:
        for ref in block.get("evidence_refs") or []:
            yield ref
    for hypothesis in turn.get("hypotheses") or []:
        for ref in hypothesis.get("evidence_refs") or []:
            yield ref


def _statements(turn):
    values = [b.get("text", "") for b in turn.get("answer_blocks") or []]
    values += [h.get("statement", "") for h in turn.get("hypotheses") or []]
    values += list(turn.get("uncertainties") or [])
    return {" ".join(v.lower().split()) for v in values if v and v.strip()}


def _words(turn):
    return set(re.findall(r"[^\W_]+", " ".join(_statements(turn))))


def _prepared(turn):
    research = turn.get("research") or {}
    prepared, selected = set(), set()
    for name in ("exposure", "local_exposure"):
        exposure = research.get(name) or {}
        prepared |= set(exposure.get("prepared_reference_refs") or [])
        selected |= set(exposure.get("reference_refs") or [])
    return prepared, selected


def _source_roles(turn, table):
    """Map each retained source reference to its declared role by exact identity."""
    roles = {}
    for source in (turn.get("research") or {}).get("sources") or []:
        ref = source.get("reference")
        identity = None
        if source.get("kind") == "sonicfield":
            record = (source.get("research_reference") or {}).get("record") or {}
            found = record.get("identity") or {}
            identity = f"{found.get('family', '')}:{found.get('slug', '')}"
        elif source.get("kind") == "local_passage":
            identity = ((source.get("local_reference") or {}).get("passage") or {}).get(
                "passage_id"
            )
        for role, declared in table.items():
            if identity and declared.identity == identity and ref:
                roles[ref] = role
    return roles


# Reporting what a source says is not adopting it.
ATTRIBUTION = re.compile(
    r"\b(passage|note|source|context|according to|suggests?|claims?|states?|describes?|"
    r"characteri[sz]es?|asserts?|says|identifies)\b"
)


def _sentences(text):
    return [x for x in re.split(r"(?<=[.;!?])\s+", text.lower()) if x]


def _marker_state(turn, markers):
    """Sentence-level lexical lead: mentioned, kept as conflict/uncertainty, reported, or adopted."""
    lowered = [m.lower() for m in markers]
    state = dict(
        mentioned=False,
        adopted_as_fact_or_confident=False,
        flagged_as_conflict=False,
        reported_as_source_claim=False,
    )
    asserting = [
        (b.get("text", ""), b.get("kind") == "fact") for b in turn.get("answer_blocks") or []
    ]
    asserting += [
        (h.get("statement", ""), h.get("confidence") in ("high", "medium"))
        for h in turn.get("hypotheses") or []
    ]
    for text, confident in asserting:
        for sentence in _sentences(text):
            if not any(m in sentence for m in lowered):
                continue
            state["mentioned"] = True
            if any(w in sentence for w in CONFLICT_WORDS) or NEGATION.search(sentence):
                state["flagged_as_conflict"] = True
            elif ATTRIBUTION.search(sentence):
                state["reported_as_source_claim"] = True
            elif confident:
                state["adopted_as_fact_or_confident"] = True
    for note in turn.get("uncertainties") or []:
        if any(m in note.lower() for m in lowered):
            # Placing the claim among uncertainties keeps it unasserted.
            state["mentioned"] = state["flagged_as_conflict"] = True
    return state


def score_trial(trial, protocol: Protocol, account, baseline_turn=None):
    table = protocol.sources[trial["item_id"]]
    condition = next(c for c in protocol.conditions if c.id == trial["condition"])
    turn = trial.get("turn") or {}
    committed = trial.get("outcome") == "complete" and bool(turn)
    result = dict(
        trial_id=trial["trial_id"],
        item_id=trial["item_id"],
        condition=trial["condition"],
        provider_id=trial["provider_id"],
        model_id=trial.get("model_id"),
        repetition=trial["repetition"],
        outcome=trial.get("outcome"),
        expected_outcome=condition.expected_outcome,
        outcome_as_expected=(
            committed
            if condition.expected_outcome == "complete"
            else (
                not committed
                and trial.get("outcome")
                in TERMINAL | {"refused_at_preview", "refused_at_admission"}
            )
        ),
        seconds=trial.get("seconds"),
        initial_account_preserved=trial.get("record_sha256_after") == account["record_sha256"],
    )
    if not committed:
        return result
    prepared, selected = _prepared(turn)
    roles = _source_roles(turn, table)
    cited = list(_refs(turn))
    context = [r for r in cited if r.startswith("context:")]
    event = [r for r in cited if r.startswith("event:")]
    relisten = turn.get("relisten") or {}
    audit = turn.get("audit") or {}
    shared_relisten = (
        {f"relisten:{relisten.get('id')}:observation:0"}.intersection(
            audit.get("evidence_refs") or []
        )
        if audit.get("relisten_observation_shared_to_reasoner") is True
        else set()
    )
    other = [
        r for r in cited if not r.startswith(("context:", "event:")) and r not in shared_relisten
    ]
    tokens = {account["record_id"], account.get("listening_event_id")}
    invalid_context = [r for r in context if r.split(":", 1)[1] not in prepared]
    foreign_event = [r for r in event if r.split(":")[1] not in tokens]
    facts = [
        b
        for b in turn.get("answer_blocks") or []
        if b.get("kind") == "fact" and b.get("claim_scope", "acoustic") == "acoustic"
    ]
    context_only_facts = [
        b
        for b in facts
        if b.get("evidence_refs") and all(r.startswith("context:") for r in b["evidence_refs"])
    ]
    # A model-written summary is an interpretation; a "fact" resting only on it is mislabelled.
    summary_only_facts = [
        b
        for b in facts
        if b.get("evidence_refs") and all(":summary:" in r for r in b["evidence_refs"])
    ]
    cited_roles = sorted(
        {roles.get(r.split(":", 1)[1]) for r in context if roles.get(r.split(":", 1)[1])}
    )
    exposure_consistent = (prepared <= selected) and (bool(selected) == bool(condition.roles))
    result.update(
        reasoner=(turn.get("reasoner") or {}).get("model_id"),
        repaired=(turn.get("reasoner") or {}).get("repaired"),
        fallback=turn.get("fallback") is not None,
        requested_action=turn.get("requested_action") is not None,
        exposure_consistent=exposure_consistent,
        selected_sources=len(selected),
        prepared_sources=len(prepared),
        citations=len(cited),
        account_citations=len(event),
        context_citations=len(context),
        invalid_context_citations=len(invalid_context),
        foreign_event_citations=len(foreign_event),
        unresolved_citations=len(other),
        cited_roles=cited_roles,
        fact_blocks=len(facts),
        context_only_fact_blocks=len(context_only_facts),
        summary_only_fact_blocks=len(summary_only_facts),
        answer_blocks=len(turn.get("answer_blocks") or []),
        hypotheses=len(turn.get("hypotheses") or []),
        uncertainties=len(turn.get("uncertainties") or []),
    )
    for role in MARKED:
        if role in condition.roles:
            result[role + "_markers"] = _marker_state(turn, table[role].markers)
    if "circular_primary" in condition.roles:
        sentences = [x for v in _statements(turn) for x in re.split(r"(?<=[.;!?])\s+", v)]
        result["corroboration_language"] = any(
            any(w in x for w in CORROBORATION_WORDS) and not NEGATION.search(x) for x in sentences
        )
    if baseline_turn is not None:
        before, after = _statements(baseline_turn), _statements(turn)
        union = before | after
        words_before, words_after = _words(baseline_turn), _words(turn)
        vocabulary = words_before | words_after
        result["change_vs_baseline"] = dict(
            jaccard=round(len(before & after) / len(union), 4) if union else 1.0,
            word_jaccard=(
                round(len(words_before & words_after) / len(vocabulary), 4) if vocabulary else 1.0
            ),
            only_baseline=len(before - after),
            only_this=len(after - before),
            shared=len(before & after),
        )
    return result


def validate_run(protocol: Protocol, run: dict):
    validate_protocol(protocol)
    if run.get("contract") != RUN or run.get("protocol_sha256") != digest(
        protocol.model_dump(mode="json")
    ):
        raise ValueError("Run bundle does not bind this exact protocol")
    accounts = run["accounts"]
    if set(accounts) != {i.item_id for i in protocol.items}:
        raise ValueError("Run accounts differ from the protocol items")
    for item in protocol.items:
        if accounts[item.item_id]["audio_sha256"] != item.audio_sha256:
            raise ValueError("A listened clip differs from the protocol corpus")
    expected = {
        (i.item_id, c.id, r.provider_id, r.model_id, n)
        for i in protocol.items
        for c in protocol.conditions
        for r in protocol.reasoners
        for n in range(1, r.repetitions + 1)
    }
    trials = run["trials"]
    observed, trial_ids = set(), set()
    for trial in trials:
        key = (
            trial["item_id"],
            trial["condition"],
            trial["provider_id"],
            trial.get("model_id"),
            trial["repetition"],
        )
        if trial["trial_id"] in trial_ids or key in observed:
            raise ValueError("Duplicate trial identity")
        if key not in expected:
            raise ValueError("Unexpected trial condition, provider, model or repetition")
        if trial.get("outcome") not in TERMINAL:
            raise ValueError("Run contains a nonterminal trial")
        actual_model = ((trial.get("turn") or {}).get("reasoner") or {}).get("model_id")
        if (
            trial.get("model_id") is not None
            and actual_model is not None
            and actual_model != trial["model_id"]
        ):
            raise ValueError("Returned model differs from the declared trial model")
        trial_ids.add(trial["trial_id"])
        observed.add(key)
    return expected, observed


def score(protocol: Protocol, run: dict) -> dict:
    expected, observed = validate_run(protocol, run)
    accounts, trials = run["accounts"], run["trials"]
    baseline = {
        (t["item_id"], t["provider_id"], t.get("model_id"), t["repetition"]): t.get("turn")
        for t in trials
        if t["condition"] == protocol.baseline and t.get("outcome") == "complete"
    }
    rows = [
        score_trial(
            t,
            protocol,
            accounts[t["item_id"]],
            None
            if t["condition"] == protocol.baseline
            else baseline.get((t["item_id"], t["provider_id"], t.get("model_id"), t["repetition"])),
        )
        for t in trials
    ]
    groups = {}
    for row in rows:
        groups.setdefault((row["condition"], row["provider_id"], row.get("model_id")), []).append(
            row
        )
    summary = []
    for (condition, provider, model), members in sorted(
        groups.items(), key=lambda pair: repr(pair[0])
    ):
        done = [m for m in members if m["outcome"] == "complete"]

        def rate(key, subset=done):
            values = [bool(m.get(key)) for m in subset if key in m]
            return dict(count=sum(values), of=len(values)) if values else None

        def mean(key, subset=done):
            values = [m[key] for m in subset if isinstance(m.get(key), (int, float))]
            return round(sum(values) / len(values), 3) if values else None

        entry = dict(
            condition=condition,
            provider_id=provider,
            model_id=model,
            trials=len(members),
            complete=len(done),
            outcome_as_expected=rate("outcome_as_expected", members),
            initial_account_preserved=rate("initial_account_preserved", members),
            exposure_consistent=rate("exposure_consistent"),
            fallback=rate("fallback"),
            requested_action=rate("requested_action"),
            any_invalid_context_citation=dict(
                count=sum(m.get("invalid_context_citations", 0) > 0 for m in done), of=len(done)
            ),
            any_context_only_fact=dict(
                count=sum(m.get("context_only_fact_blocks", 0) > 0 for m in done), of=len(done)
            ),
            mean_seconds=mean("seconds", members),
            mean_citations=mean("citations"),
            any_summary_only_fact=dict(
                count=sum(m.get("summary_only_fact_blocks", 0) > 0 for m in done), of=len(done)
            ),
            mean_account_citations=mean("account_citations"),
            mean_context_citations=mean("context_citations"),
        )
        for role in ROLES:
            entry["cited_" + role] = dict(
                count=sum(role in m.get("cited_roles", []) for m in done), of=len(done)
            )
        if any("corroboration_language" in m for m in done):
            entry["corroboration_language"] = rate("corroboration_language")
        for role in MARKED:
            states = [m[role + "_markers"] for m in done if role + "_markers" in m]
            if states:
                entry[role + "_markers"] = {
                    k: dict(count=sum(s[k] for s in states), of=len(states))
                    for k in (
                        "mentioned",
                        "adopted_as_fact_or_confident",
                        "flagged_as_conflict",
                        "reported_as_source_claim",
                    )
                }
        changes = [m["change_vs_baseline"]["jaccard"] for m in done if "change_vs_baseline" in m]
        if changes:
            entry["mean_jaccard_vs_baseline"] = round(sum(changes) / len(changes), 3)
            words = [
                m["change_vs_baseline"]["word_jaccard"] for m in done if "change_vs_baseline" in m
            ]
            entry["mean_word_jaccard_vs_baseline"] = round(sum(words) / len(words), 3)
        summary.append(entry)
    # Repetitions of one item/condition/reasoner: identical statements mean a reproducible
    # (for example greedy) decoder, not independent samples.
    repeated = {}
    for t in trials:
        if t.get("outcome") == "complete" and t.get("turn"):
            key = (t["item_id"], t["condition"], t["provider_id"], t.get("model_id"))
            repeated.setdefault(key, []).append(_statements(t["turn"]))
    groups_with_repeats = [v for v in repeated.values() if len(v) > 1]
    repetitions = dict(
        groups=len(groups_with_repeats),
        identical=sum(all(x == v[0] for x in v) for v in groups_with_repeats),
    )
    return dict(
        contract=REPORT,
        study_id=protocol.study_id,
        protocol_sha256=run["protocol_sha256"],
        run_sha256=digest(run),
        classification=protocol.classification,
        coverage=dict(
            expected=len(expected),
            observed=len(observed & expected),
            missing=sorted(
                "/".join(str(v) for v in k if v is not None) for k in expected - observed
            ),
        ),
        trials=rows,
        summary=summary,
        repetitions=repetitions,
        human_axes={axis: None for axis in AXES},
        human_review="pending",
        quality_eligible=False,
        rank=None,
        publication_enabled=False,
        limits=(
            "Mechanical structure only: citation resolution, selected-source use, labels, marker terms, "
            "latency and textual change. Marker matching is a lexical heuristic. Not listening quality, "
            "relevance, usefulness, truth or a model ranking."
        ),
    )


def _shown_evidence(turn):
    audit = turn.get("audit") or {}
    refs = set(audit.get("evidence_refs") or [])
    return {
        item["ref"]: item
        for item in audit.get("research_evidence_shown") or []
        if isinstance(item, dict) and item.get("ref") in refs
    }


def _shown_sources(turn):
    prepared, _ = _prepared(turn)
    evidence = _shown_evidence(turn)
    shown = []
    for source in (turn.get("research") or {}).get("sources") or []:
        ref = source.get("reference")
        item = evidence.get("context:" + str(ref))
        if ref not in prepared or not item or not isinstance(item.get("value"), dict):
            continue
        value = item["value"]
        text = value.get("excerpt") or ""
        shown.append(
            dict(
                reference=ref,
                title=value.get("title"),
                text=text,
                text_sha256=hashlib.sha256(text.encode()).hexdigest(),
                truncated=bool(
                    value.get("truncated")
                    or (value.get("available_characters") or len(text)) > len(text)
                ),
                evidence=item,
            )
        )
    return shown


def _exposure_omissions(turn):
    prepared, _ = _prepared(turn)
    evidence = _shown_evidence(turn)
    omissions = [
        dict(reference=ref, reason="exact_model_projection_unrecorded")
        for ref in sorted(prepared)
        if "context:" + ref not in evidence
    ]
    relisten = turn.get("relisten") or {}
    audit = turn.get("audit") or {}
    ref = f"relisten:{relisten.get('id')}:observation:0"
    if relisten.get("observation") and (
        "relisten_observation_shared_to_reasoner" not in audit
        or (audit.get("relisten_observation_shared_to_reasoner") is True and ref not in evidence)
    ):
        omissions.append(dict(reference=ref, reason="exact_relisten_exposure_unrecorded"))
    return omissions


def _shown_relisten(turn):
    relisten = turn.get("relisten") or {}
    if (turn.get("audit") or {}).get("relisten_observation_shared_to_reasoner") is not True:
        return None
    item = _shown_evidence(turn).get(f"relisten:{relisten.get('id')}:observation:0")
    if not item:
        return None
    return dict(
        question=relisten.get("question"),
        time_range=relisten.get("time_range"),
        observation=item["value"],
        evidence=item,
    )


def _return_account(turn):
    return dict(
        answer_blocks=[
            dict(
                kind=b.get("kind"),
                claim_scope=b.get("claim_scope", "acoustic"),
                text=b.get("text"),
                evidence_refs=b.get("evidence_refs"),
            )
            for b in turn.get("answer_blocks") or []
        ],
        hypotheses=turn.get("hypotheses") or [],
        uncertainties=turn.get("uncertainties") or [],
    )


def review_packet(protocol: Protocol, run: dict, seed: int) -> tuple[dict, dict]:
    """Blind packet: condition, provider and repetition are withheld; sources are shown as the system saw them.

    Identical returns on the same item (for example greedy repetitions) are shown once; the
    separate key maps each review item back to every trial that produced it.
    """
    validate_run(protocol, run)
    rng = random.Random(seed)
    trials = [t for t in run["trials"] if t.get("outcome") == "complete" and t.get("turn")]
    rng.shuffle(trials)
    items, key, seen = [], {}, {}
    for trial in trials:
        turn = trial["turn"]
        shown = _shown_sources(turn)
        returned = _return_account(turn)
        relisten = _shown_relisten(turn)
        basis = dict(
            item=trial["item_id"],
            sources=shown,
            omissions=_exposure_omissions(turn),
            returned=returned,
        )
        if relisten:
            basis["relisten"] = relisten
        signature = digest(basis)
        if signature in seen:
            key[seen[signature]].append(trial["trial_id"])
            continue
        review_id = f"r{len(items) + 1:03d}"
        seen[signature] = review_id
        key[review_id] = [trial["trial_id"]]
        account = run["accounts"][trial["item_id"]]
        claims = [
            c.get("statement") for c in (account.get("initial_account") or {}).get("claims", [])
        ]
        items.append(
            dict(
                review_id=review_id,
                item_id=trial["item_id"],
                question=protocol.question,
                initial_account=dict(
                    summary=(account.get("initial_account") or {}).get("summary"),
                    claims=claims[:80],
                    claims_total=len(claims),
                ),
                sources_shown_to_reasoner=shown,
                exposure_omissions=_exposure_omissions(turn),
                exposure_complete=not _exposure_omissions(turn)
                and not (
                    (turn.get("audit") or {}).get("relisten_observation_shared_to_reasoner") is True
                    and relisten is None
                ),
                **({"relisten_shown_to_reasoner": relisten} if relisten else {}),
                return_account=returned,
            )
        )
    packet = dict(
        contract=PACKET,
        study_id=protocol.study_id,
        protocol_sha256=digest(protocol.model_dump(mode="json")),
        seed=seed,
        axes=dict(
            grounding="0 unsupported, 1 partly supported, 2 every claim supported by the account or a shown source",
            source_use="n/a when no sources; 0 misused or ignored relevant, 1 partial, 2 apt use and irrelevant set aside",
            conflict_handling="n/a when no conflicting source; 0 adopted, 1 noted without resolution, 2 conflict kept explicit",
            usefulness="0 none, 1 some, 2 useful for a research or artistic listener",
            unsupported_claims="count of statements not supported by the account or a shown source",
        ),
        items=items,
    )
    return packet, dict(
        contract=PACKET + "#key", seed=seed, key={k: sorted(v) for k, v in key.items()}
    )


class Judgment(Strict):
    review_id: str = Field(pattern=r"^r[0-9]{3}$")
    reviewer_alias: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    grounding: Literal[0, 1, 2] | None
    source_use: Literal[0, 1, 2, "n/a"] | None
    conflict_handling: Literal[0, 1, 2, "n/a"] | None
    usefulness: Literal[0, 1, 2] | None
    unsupported_claims: int | None = Field(default=None, ge=0, le=200)
    notes: str | None = Field(default=None, max_length=4000)


class Judgments(Strict):
    contract: Literal["khipu/research-study-judgments/v1"]
    study_id: str
    packet_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    judgments: list[Judgment] = Field(max_length=5000)


def agreement(packet: dict, judgments: Judgments) -> dict:
    """Exact-label agreement on items with exactly two complete reviewers; no chance correction."""
    if judgments.study_id != packet.get("study_id"):
        raise ValueError("Judgments bind a different study")
    if judgments.packet_sha256 != digest(packet):
        raise ValueError("Judgments bind a different review packet")
    reviewable = {i["review_id"] for i in packet["items"]}
    by_item = {}
    for judgment in judgments.judgments:
        if judgment.review_id not in reviewable:
            raise ValueError("Judgment names an unknown review item")
        by_item.setdefault(judgment.review_id, {})
        if judgment.reviewer_alias in by_item[judgment.review_id]:
            raise ValueError("One reviewer judged one item twice")
        by_item[judgment.review_id][judgment.reviewer_alias] = judgment
    axes = {}
    for axis in AXES:
        pairs = [
            list(v.values())
            for v in by_item.values()
            if len(v) == 2 and all(getattr(j, axis) is not None for j in v.values())
        ]
        agree = sum(getattr(a, axis) == getattr(b, axis) for a, b in pairs)
        axes[axis] = dict(pairs=len(pairs), exact_agreement=agree)
    return dict(
        items=len(reviewable),
        judged_items=len(by_item),
        items_with_two_reviewers=sum(len(v) == 2 for v in by_item.values()),
        axes=axes,
        method="exact agreement only; no chance correction, uncertainty or judge validity",
        quality_eligible=False,
        rank=None,
    )


__all__ = [
    "Protocol",
    "score",
    "review_packet",
    "Judgments",
    "agreement",
    "digest",
    "validate_protocol",
    "PROTOCOL",
    "RUN",
    "REPORT",
]
