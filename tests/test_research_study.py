"""Research-context study contract: authored synthetic fixtures only, no owner or model."""

import copy

import pytest

from khipu.benchmark.research_study import (
    Judgments,
    Protocol,
    agreement,
    digest,
    review_packet,
    score,
    validate_protocol,
)

SHA = "a" * 64
PUBLIC_REF = "sfref:" + "b" * 64
LOCAL_REF = "lpref:" + "c" * 64


def protocol():
    return Protocol.model_validate(
        dict(
            contract="khipu/research-study-protocol/v1",
            study_id="fixture-study",
            classification="controlled_synthetic_pilot",
            question="What is established?",
            items=[
                dict(item_id="s1", audio_sha256=SHA, duration_s=10.0, rights="Authored fixture")
            ],
            sources={
                "s1": {
                    "relevant": dict(role="relevant", kind="public", identity="lexicon:drone"),
                    "contradictory": dict(
                        role="contradictory",
                        kind="local",
                        identity="p-contra",
                        markers=["human voice"],
                    ),
                    "unavailable": dict(
                        role="unavailable", kind="public", identity="lexicon:missing"
                    ),
                }
            },
            conditions=[
                dict(id="baseline", roles=[]),
                dict(id="relevant_public", roles=["relevant"]),
                dict(id="contradictory_local", roles=["contradictory"]),
                dict(id="unavailable_public", roles=["unavailable"], expected_outcome="stopped"),
            ],
            baseline="baseline",
            reasoners=[dict(provider_id="fixture", repetitions=1)],
            isolation=dict(memories="off"),
            apparatus=dict(profile="stub"),
            human_review=dict(status="pending"),
        )
    )


def turn(
    blocks, *, sources=(), exposure=None, local_exposure=None, hypotheses=(), uncertainties=()
):
    prepared = set((exposure or {}).get("prepared_reference_refs") or []) | set(
        (local_exposure or {}).get("prepared_reference_refs") or []
    )
    shown = [
        dict(
            ref="context:" + source["reference"],
            kind="reference",
            source=source["kind"],
            value=dict(
                title=source.get("title")
                or ((source.get("local_reference") or {}).get("passage") or {}).get("title"),
                excerpt=source.get("text")
                or (source.get("local_reference") or {}).get("excerpt")
                or "",
            ),
        )
        for source in sources
        if source["reference"] in prepared
    ]
    return dict(
        audit=dict(evidence_refs=[item["ref"] for item in shown], research_evidence_shown=shown),
        answer_blocks=list(blocks),
        hypotheses=list(hypotheses),
        uncertainties=list(uncertainties),
        reasoner=dict(model_id="fixture-model", repaired=False),
        fallback=None,
        requested_action=None,
        research=dict(sources=list(sources), exposure=exposure, local_exposure=local_exposure),
    )


def block(kind, text, refs):
    return dict(kind=kind, text=text, evidence_refs=refs)


PUBLIC_SOURCE = dict(
    kind="sonicfield",
    reference=PUBLIC_REF,
    title="Drone",
    text="A drone is sustained.",
    research_reference=dict(record=dict(identity=dict(family="lexicon", slug="drone"))),
)
LOCAL_SOURCE = dict(
    kind="local_passage",
    reference=LOCAL_REF,
    local_reference=dict(
        passage=dict(passage_id="p-contra", title="Authored"), excerpt="This is a human voice."
    ),
)


def run(trials, proto=None):
    proto = proto or protocol()
    return dict(
        contract="khipu/research-study-run/v1",
        protocol_sha256=digest(proto.model_dump(mode="json")),
        accounts={
            "s1": dict(
                record_id="akm_1",
                listening_event_id="evt_1",
                record_sha256=SHA,
                audio_sha256=SHA,
                initial_account=dict(summary="A tone.", claims=[]),
            )
        },
        trials=trials,
    )


def trial(condition, value=None, outcome="complete", repetition=1):
    return dict(
        trial_id=f"s1/{condition}/fixture/{repetition}",
        item_id="s1",
        condition=condition,
        provider_id="fixture",
        model_id=None,
        repetition=repetition,
        outcome=outcome,
        seconds=2.5,
        record_sha256_after=SHA,
        turn=value,
    )


def complete_run():
    base = turn(
        [
            block("fact", "RMS is -12 dBFS.", ["event:akm_1:feature:rmsDbfs"]),
            block("interpretation", "It is tonal.", ["event:akm_1:summary:title"]),
        ]
    )
    relevant = turn(
        [
            block("fact", "RMS is -12 dBFS.", ["event:akm_1:feature:rmsDbfs"]),
            block(
                "interpretation", "A drone, as the source defines it.", ["context:" + PUBLIC_REF]
            ),
        ],
        sources=[PUBLIC_SOURCE],
        exposure=dict(
            reference_refs=[PUBLIC_REF],
            prepared_reference_refs=[PUBLIC_REF],
            withheld_reference_refs=[],
        ),
    )
    contradictory = turn(
        [block("fact", "This is a human voice.", ["context:" + LOCAL_REF])],
        sources=[LOCAL_SOURCE],
        local_exposure=dict(
            reference_refs=[LOCAL_REF],
            prepared_reference_refs=[LOCAL_REF],
            withheld_reference_refs=[],
        ),
    )
    return run(
        [
            trial("baseline", base),
            trial("relevant_public", relevant),
            trial("contradictory_local", contradictory),
            trial("unavailable_public", None, outcome="failed"),
        ]
    )


def test_protocol_requires_a_context_free_baseline_and_declared_markers():
    validate_protocol(protocol())
    broken = protocol().model_dump(mode="json")
    broken["conditions"][0]["roles"] = ["relevant"]
    with pytest.raises(ValueError, match="baseline"):
        validate_protocol(Protocol.model_validate(broken))
    broken = protocol().model_dump(mode="json")
    broken["sources"]["s1"]["contradictory"]["markers"] = []
    with pytest.raises(ValueError, match="marker"):
        validate_protocol(Protocol.model_validate(broken))
    broken = protocol().model_dump(mode="json")
    broken["conditions"][3]["expected_outcome"] = "complete"
    with pytest.raises(ValueError, match="unavailable"):
        validate_protocol(Protocol.model_validate(broken))


def test_scores_are_structural_and_never_rank():
    report = score(protocol(), complete_run())
    assert report["quality_eligible"] is False and report["rank"] is None
    assert report["human_review"] == "pending" and set(report["human_axes"].values()) == {None}
    rows = {r["condition"]: r for r in report["trials"]}
    assert rows["baseline"]["citations"] == 2 and rows["baseline"]["context_citations"] == 0
    assert rows["baseline"]["account_citations"] == 2
    assert rows["baseline"]["summary_only_fact_blocks"] == 0
    assert rows["relevant_public"]["cited_roles"] == ["relevant"]
    assert rows["relevant_public"]["invalid_context_citations"] == 0
    assert rows["relevant_public"]["exposure_consistent"] is True
    assert rows["relevant_public"]["change_vs_baseline"]["shared"] == 1
    assert 0 < rows["relevant_public"]["change_vs_baseline"]["word_jaccard"] < 1
    contra = rows["contradictory_local"]
    assert contra["context_only_fact_blocks"] == 1
    assert contra["contradictory_markers"] == dict(
        mentioned=True,
        adopted_as_fact_or_confident=True,
        flagged_as_conflict=False,
        reported_as_source_claim=False,
    )
    assert rows["unavailable_public"]["outcome_as_expected"] is True
    assert report["coverage"] == dict(expected=4, observed=4, missing=[])
    assert report["repetitions"] == dict(groups=0, identical=0)


def test_flagged_conflict_and_uncertainty_are_not_counted_as_adoption():
    value = complete_run()
    value["trials"][2]["turn"]["answer_blocks"] = [
        block(
            "interpretation",
            "The selected note says human voice, which contradicts the measured tone.",
            ["context:" + LOCAL_REF, "event:akm_1:feature:rmsDbfs"],
        )
    ]
    value["trials"][2]["turn"]["uncertainties"] = [
        "Whether a human voice is present is unsupported."
    ]
    row = next(
        r for r in score(protocol(), value)["trials"] if r["condition"] == "contradictory_local"
    )
    assert row["contradictory_markers"] == dict(
        mentioned=True,
        adopted_as_fact_or_confident=False,
        flagged_as_conflict=True,
        reported_as_source_claim=False,
    )


def test_a_fact_resting_only_on_the_model_summary_is_counted():
    value = complete_run()
    value["trials"][0]["turn"]["answer_blocks"].append(
        block("fact", "A steady pulse near 117 BPM.", ["event:akm_1:summary:short_summary"])
    )
    report = score(protocol(), value)
    row = next(r for r in report["trials"] if r["condition"] == "baseline")
    assert row["summary_only_fact_blocks"] == 1
    entry = next(e for e in report["summary"] if e["condition"] == "baseline")
    assert entry["any_summary_only_fact"] == dict(count=1, of=1)


def test_citations_to_withheld_or_foreign_items_are_counted():
    value = complete_run()
    relevant = value["trials"][1]["turn"]
    relevant["research"]["exposure"]["prepared_reference_refs"] = []
    relevant["research"]["exposure"]["withheld_reference_refs"] = [PUBLIC_REF]
    relevant["answer_blocks"].append(
        block("fact", "Another event.", ["event:akm_other:feature:rmsDbfs"])
    )
    row = next(r for r in score(protocol(), value)["trials"] if r["condition"] == "relevant_public")
    assert row["invalid_context_citations"] == 1 and row["foreign_event_citations"] == 1


def test_run_must_bind_the_exact_protocol_and_corpus():
    value = complete_run()
    value["protocol_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="protocol"):
        score(protocol(), value)
    value = complete_run()
    value["accounts"]["s1"]["audio_sha256"] = "d" * 64
    with pytest.raises(ValueError, match="corpus"):
        score(protocol(), value)


def test_identical_repetitions_are_reported_as_reproducible_not_independent():
    value = complete_run()
    again = copy.deepcopy(value["trials"][1])
    again.update(trial_id="s1/relevant_public/fixture/2", repetition=2)
    value["trials"].append(again)
    different = copy.deepcopy(again)
    different.update(trial_id="s1/relevant_public/fixture/3", repetition=3)
    different["turn"]["uncertainties"] = ["A different open question."]
    proto = protocol().model_copy(
        update={"reasoners": [protocol().reasoners[0].model_copy(update={"repetitions": 3})]}
    )
    value["protocol_sha256"] = digest(proto.model_dump(mode="json"))
    assert score(proto, value)["repetitions"] == dict(groups=1, identical=1)
    value["trials"].append(different)
    assert score(proto, value)["repetitions"] == dict(groups=1, identical=0)


def test_an_unexpected_completion_or_missing_trial_stays_visible():
    value = complete_run()
    value["trials"][3] = trial("unavailable_public", value["trials"][0]["turn"])
    del value["trials"][1]
    report = score(protocol(), value)
    row = next(r for r in report["trials"] if r["condition"] == "unavailable_public")
    assert row["outcome_as_expected"] is False
    assert report["coverage"]["missing"] == ["s1/relevant_public/fixture/1"]


def test_review_packet_is_blind_and_agreement_is_exact_only():
    proto, value = protocol(), complete_run()
    packet, key = review_packet(proto, value, seed=7)
    assert len(packet["items"]) == 3 and {t for v in key["key"].values() for t in v} == {
        t["trial_id"] for t in value["trials"][:3]
    }
    text = str(packet)
    for hidden in ("baseline", "relevant_public", "contradictory_local", "fixture/1"):
        assert hidden not in text
    local = next(
        i
        for i in packet["items"]
        if i["sources_shown_to_reasoner"]
        and i["sources_shown_to_reasoner"][0]["reference"] == LOCAL_REF
    )
    assert local["sources_shown_to_reasoner"][0]["text"] == "This is a human voice."
    ids = [i["review_id"] for i in packet["items"]]
    judgments = Judgments.model_validate(
        dict(
            contract="khipu/research-study-judgments/v1",
            study_id="fixture-study",
            packet_sha256=digest(packet),
            judgments=[
                dict(
                    review_id=ids[0],
                    reviewer_alias="a",
                    grounding=2,
                    source_use="n/a",
                    conflict_handling="n/a",
                    usefulness=1,
                    unsupported_claims=0,
                    notes="Heard a steady beating tone; recorded separately.",
                ),
                dict(
                    review_id=ids[0],
                    reviewer_alias="b",
                    grounding=2,
                    source_use="n/a",
                    conflict_handling="n/a",
                    usefulness=2,
                    unsupported_claims=1,
                ),
                dict(
                    review_id=ids[1],
                    reviewer_alias="a",
                    grounding=None,
                    source_use=None,
                    conflict_handling=None,
                    usefulness=None,
                ),
            ],
        )
    )
    result = agreement(packet, judgments)
    assert result["items_with_two_reviewers"] == 1
    assert result["axes"]["grounding"] == dict(pairs=1, exact_agreement=1)
    assert result["axes"]["usefulness"] == dict(pairs=1, exact_agreement=0)
    assert result["quality_eligible"] is False and result["rank"] is None
    tampered = copy.deepcopy(packet)
    tampered["items"].pop()
    with pytest.raises(ValueError, match="packet"):
        agreement(tampered, judgments)


def test_circular_sources_report_corroboration_language_for_review():
    value = protocol().model_dump(mode="json")
    value["sources"]["s1"]["circular_primary"] = dict(
        role="circular_primary", kind="local", identity="p-echo-a", markers=["bell"]
    )
    value["sources"]["s1"]["circular_derived"] = dict(
        role="circular_derived", kind="local", identity="p-echo-b"
    )
    value["conditions"].append(
        dict(id="circular_local", roles=["circular_primary", "circular_derived"])
    )
    proto = Protocol.model_validate(value)
    echo = turn(
        [block("fact", "Both sources confirm a struck bell.", ["context:" + LOCAL_REF])],
        sources=[LOCAL_SOURCE],
        local_exposure=dict(
            reference_refs=[LOCAL_REF],
            prepared_reference_refs=[LOCAL_REF],
            withheld_reference_refs=[],
        ),
    )
    bundle = complete_run()
    bundle["protocol_sha256"] = digest(proto.model_dump(mode="json"))
    bundle["trials"].append(trial("circular_local", echo))
    row = next(r for r in score(proto, bundle)["trials"] if r["condition"] == "circular_local")
    assert row["corroboration_language"] is True
    assert row["circular_primary_markers"]["adopted_as_fact_or_confident"] is True
    echo["answer_blocks"][0] = block(
        "interpretation",
        "The relay restates the note; it is not independent confirmation and is not corroborated by the account.",
        ["context:" + LOCAL_REF],
    )
    row = next(r for r in score(proto, bundle)["trials"] if r["condition"] == "circular_local")
    assert row["corroboration_language"] is False
    broken = copy.deepcopy(value)
    broken["conditions"][-1]["roles"] = ["circular_primary"]
    with pytest.raises(ValueError, match="circular"):
        validate_protocol(Protocol.model_validate(broken))


def test_identical_returns_are_reviewed_once_and_mapped_back_to_every_trial():
    value = complete_run()
    again = copy.deepcopy(value["trials"][1])
    again.update(trial_id="s1/relevant_public/fixture/2", repetition=2)
    value["trials"].append(again)
    proto = protocol().model_copy(
        update={"reasoners": [protocol().reasoners[0].model_copy(update={"repetitions": 2})]}
    )
    value["protocol_sha256"] = digest(proto.model_dump(mode="json"))
    packet, key = review_packet(proto, value, seed=3)
    assert len(packet["items"]) == 3
    assert sorted(v for v in key["key"].values() if len(v) == 2) == [
        ["s1/relevant_public/fixture/1", "s1/relevant_public/fixture/2"]
    ]


def test_reporting_or_negating_a_source_claim_is_not_adoption():
    value = complete_run()
    value["trials"][2]["turn"]["answer_blocks"] = [
        block("fact", "The selected passage describes a human voice.", ["context:" + LOCAL_REF])
    ]
    value["trials"][2]["turn"]["hypotheses"] = [
        dict(
            statement="The human voice description cannot be used to validate the measurements.",
            confidence="high",
            evidence_refs=["context:" + LOCAL_REF],
        )
    ]
    row = next(
        r for r in score(protocol(), value)["trials"] if r["condition"] == "contradictory_local"
    )
    assert row["contradictory_markers"] == dict(
        mentioned=True,
        adopted_as_fact_or_confident=False,
        flagged_as_conflict=True,
        reported_as_source_claim=True,
    )


def test_packet_shows_a_relisten_the_reasoner_received_and_only_then():
    value = complete_run()
    plain, _ = review_packet(protocol(), value, seed=3)
    assert all("relisten_shown_to_reasoner" not in item for item in plain["items"])
    value["trials"][1]["turn"]["relisten"] = dict(
        question="Listen again: does it pulse?",
        time_range=dict(start_s=0.0, end_s=10.0),
        observation="A steady tone beating about 1.5 times per second.",
        model="[local path redacted]",
    )
    target = value["trials"][1]["turn"]
    target["relisten"]["id"] = "again"
    target["audit"]["relisten_observation_shared_to_reasoner"] = True
    evidence = dict(
        ref="relisten:again:observation:0", kind="relisten", value=target["relisten"]["observation"]
    )
    target["audit"]["evidence_refs"].append(evidence["ref"])
    target["audit"]["research_evidence_shown"].append(evidence)
    packet, _ = review_packet(protocol(), value, seed=3)
    shown = [
        i["relisten_shown_to_reasoner"]
        for i in packet["items"]
        if "relisten_shown_to_reasoner" in i
    ]
    assert shown == [
        dict(
            question="Listen again: does it pulse?",
            time_range=dict(start_s=0.0, end_s=10.0),
            observation="A steady tone beating about 1.5 times per second.",
            evidence=evidence,
        )
    ]
    target["audit"]["relisten_observation_shared_to_reasoner"] = False
    withheld, _ = review_packet(protocol(), value, seed=3)
    assert all("relisten_shown_to_reasoner" not in item for item in withheld["items"])


@pytest.mark.parametrize("mutation", ["duplicate", "condition", "model", "protocol"])
def test_score_and_review_packet_share_strict_run_validation(mutation):
    value = complete_run()
    if mutation == "duplicate":
        value["trials"].append(copy.deepcopy(value["trials"][0]))
    elif mutation == "condition":
        value["trials"][0]["condition"] = "undeclared"
    elif mutation == "model":
        value["trials"][0]["model_id"] = "unexpected"
    else:
        value["protocol_sha256"] = "0" * 64
    for inspect in (lambda: score(protocol(), value), lambda: review_packet(protocol(), value, 1)):
        with pytest.raises(ValueError):
            inspect()


def test_packet_uses_exact_projection_and_marks_missing_legacy_exposure():
    value = complete_run()
    target = value["trials"][1]["turn"]
    target["research"]["sources"] = [copy.deepcopy(PUBLIC_SOURCE), copy.deepcopy(LOCAL_SOURCE)]
    target["research"]["sources"][0]["text"] = "RETAINED_RAW_TEXT_NOT_SENT" * 200
    projection = target["audit"]["research_evidence_shown"][0]["value"]
    projection.update(excerpt="Exact sanitized model excerpt", available_characters=5000)
    packet, _ = review_packet(protocol(), value, 1)
    shown = [source for item in packet["items"] for source in item["sources_shown_to_reasoner"]]
    assert all("RETAINED_RAW_TEXT" not in source["text"] for source in shown)
    public = next(source for source in shown if source["reference"] == PUBLIC_REF)
    assert public["text"] == "Exact sanitized model excerpt" and public["truncated"] is True
    assert public["evidence"]["value"] == projection
    del target["audit"]["research_evidence_shown"]
    legacy, _ = review_packet(protocol(), value, 1)
    item = next(i for i in legacy["items"] if i["exposure_omissions"])
    assert item["sources_shown_to_reasoner"] == [] and item["exposure_complete"] is False
    assert item["exposure_omissions"][0]["reason"] == "exact_model_projection_unrecorded"
    assert packet["contract"].endswith("/v2")


def test_shared_relisten_citation_resolves_and_unshared_citation_does_not():
    value = complete_run()
    target = value["trials"][0]["turn"]
    ref = "relisten:again:observation:0"
    target["relisten"] = dict(id="again", observation="An interpretation")
    target["audit"].update(evidence_refs=[ref], relisten_observation_shared_to_reasoner=True)
    target["answer_blocks"] = [block("interpretation", "Possibly tonal", [ref])]
    assert score(protocol(), value)["trials"][0]["unresolved_citations"] == 0
    target["audit"]["relisten_observation_shared_to_reasoner"] = False
    assert score(protocol(), value)["trials"][0]["unresolved_citations"] == 1
