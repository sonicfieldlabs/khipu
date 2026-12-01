"""T1 model-routing contracts: role independence, strict selection, parity.

Covers the model-routing plan §5–§6 acceptance for T1: Python/TS contract
parity, legacy settings and receipts still read, roles stay independent,
unknown or incompatible choices fail with useful reasons, and selecting a
model performs no inference, load, download or spending (these functions take
data; they never fetch).
"""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from khipu.model_contracts import (
    DECISION_CONTEXT_CONTRACT,
    DECISION_PROPOSAL_CONTRACT,
    DECISION_SETTINGS_CONTRACT,
    AudioModel,
    DecisionContext,
    DecisionProposal,
    DecisionSettings,
    FederatedCatalog,
    ModelSelection,
    RoleSelection,
    RunRoleSelections,
    resolve_selection,
    selection_identity,
)

ROOT = Path(__file__).resolve().parents[1] / "docs/contracts/model-routing"

DEPLOYMENT = {
    "provider_id": "oida_moss",
    "model_id": "OpenMOSS-Team/MOSS-Audio-4B-Instruct",
    "deployment_id": "audio-064365413ede3092471ca974",
}
CATALOG = [
    {
        "id": "instruct",
        "name": "MOSS 4B Instruct",
        "available": True,
        "audio_model": DEPLOYMENT,
        "qualification_level": "local_runtime_detected",
    },
    {
        "id": "uninstalled",
        "name": "8B pair",
        "available": False,
        "audio_model": {**DEPLOYMENT, "deployment_id": "audio-52ad301636305b8ca2d8da7c"},
        "unavailable_reason": "Requires dedicated Linux/CUDA host",
    },
]


def example(name):
    return (ROOT / f"{name}.example.json").read_text()


def canonical(name):
    return (ROOT / f"{name}.canonical.json").read_text()


# --- contract parity ---------------------------------------------------------


@pytest.mark.parametrize(
    "name,cls",
    [
        ("role-selections", RunRoleSelections),
        ("decision-settings", DecisionSettings),
        ("decision-context", DecisionContext),
        ("decision-proposal", DecisionProposal),
    ],
)
def test_examples_round_trip_to_canonical_bytes(name, cls):
    """The shared fixture validates and re-serializes to the recorded bytes.

    The canonical form is defined identically on both sides: sorted keys, no
    whitespace. The TypeScript suite re-serializes the parsed fixture the same
    way; equal output on both sides is the parity guarantee.
    """
    value = cls.model_validate_json(example(name))
    assert json.dumps(
        value.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ) == canonical(name)


def test_decision_contract_versions():
    settings = DecisionSettings.model_validate_json(example("decision-settings"))
    assert settings.contract == DECISION_SETTINGS_CONTRACT
    assert (
        DecisionContext.model_validate_json(example("decision-context")).contract
        == DECISION_CONTEXT_CONTRACT
    )
    assert (
        DecisionProposal.model_validate_json(example("decision-proposal")).contract
        == DECISION_PROPOSAL_CONTRACT
    )
    assert settings.enabled is True and settings.revision == "settings-rev-1"


def test_context_rejects_unbounded_segments_and_reserved_candidates():
    base = json.loads(example("decision-context"))
    for context in (
        {**base, "source_segment": {"seconds": 10}},
        {**base, "source_segment": {"start_seconds": 0, "seconds": 61}},
        {**base, "candidates": [{"id": "abstain", "action": "stop", "description": "no"}]},
        {**base, "remaining": {"steps": -1}},
    ):
        with pytest.raises(ValidationError):
            DecisionContext.model_validate(context)


def test_settings_validation_refuses_incoherent_states():
    base = json.loads(example("decision-settings"))
    for change, message in [
        ({"enabled": True, "provider_id": None}, "provider"),
        ({"fallback": "provider", "fallback_provider_id": None}, "fallback_provider_id"),
        ({"fallback_provider_id": "typesafe"}, "differ"),
        ({"allowed_actions": ["stop", "stop"]}, "Duplicate"),
        ({"allowed_actions": ["conquer"]}, "Unknown allowed action"),
    ]:
        with pytest.raises(ValidationError) as excinfo:
            DecisionSettings.model_validate({**base, **change})
        assert message in str(excinfo.value)


def test_proposal_probabilities_and_abstention_are_bounded():
    value = json.loads(example("decision-proposal"))
    with pytest.raises(ValidationError):
        DecisionProposal.model_validate({**value, "probabilities": {"stop": 1.5}})
    with pytest.raises(ValidationError):
        DecisionProposal.model_validate({**value, "abstained": True})
    abstained = DecisionProposal.model_validate(
        {**value, "abstained": True, "candidate_id": None, "action": "abstain"}
    )
    assert abstained.candidate_id is None and abstained.probabilities is not None
    # A provider that reports no probabilities keeps absent as absent.
    bare = DecisionProposal.model_validate(
        {**value, "probabilities": None, "requested_model": None, "actual_model": None}
    )
    assert bare.probabilities is None


def test_legacy_disabled_settings_stay_disabled():
    """A stored payload from before the decision contract must read as off."""
    legacy = json.loads(example("decision-settings"))
    for field in (
        "contract",
        "enabled",
        "provider_id",
        "model_id",
        "revision",
        "fallback",
        "fallback_provider_id",
        "allowed_actions",
        "allow_external_text",
        "limits",
    ):
        legacy.pop(field)
    migrated = DecisionSettings.model_validate(legacy)
    assert migrated.enabled is False and migrated.provider_id is None
    assert migrated.limits.max_steps == 12 and migrated.fallback == "stop"


# --- role independence -------------------------------------------------------


def test_roles_are_declared_once_and_stay_independent():
    value = json.loads(example("role-selections"))
    selections = RunRoleSelections.model_validate(value)
    # Changing the reasoning provider does not touch the decision selection.
    changed = selections.model_copy(
        update={"reasoning": selections.reasoning.model_copy(update={"provider_id": "claude"})}
    )
    assert changed.decision.provider_id == "rules"
    assert changed.reasoning.provider_id == "claude"
    # The reasoning field must declare role="reasoning"; a listening selection
    # pasted into it is a shape error, not a silent role swap.
    mismatch = {**value["listening"]}
    with pytest.raises(ValidationError) as excinfo:
        RunRoleSelections.model_validate({**value, "reasoning": mismatch})
    assert "must declare role='reasoning'" in str(excinfo.value)


def test_role_selectors_are_role_shaped():
    with pytest.raises(ValidationError) as exc:
        RoleSelection(role="listening", provider_id="google")
    assert "audio deployment" in str(exc.value)
    with pytest.raises(ValidationError) as exc:
        RoleSelection(role="decision", deployment=AudioModel.model_validate(DEPLOYMENT))
    assert "text provider" in str(exc.value)
    with pytest.raises(ValidationError) as exc:
        RoleSelection(
            role="sounding",
            enabled=False,
            deployment=AudioModel.model_validate(DEPLOYMENT),
        )
    assert "explicitly disabled" in str(exc.value)
    inherit = RoleSelection(role="reasoning", provider_id="claude")
    assert inherit.enabled is None  # inherits the run default


def test_contradictory_role_selectors_are_rejected():
    with pytest.raises(ValidationError):
        RoleSelection(
            role="listening", deployment=AudioModel.model_validate(DEPLOYMENT), provider_id="google"
        )


# --- strict selection resolution ---------------------------------------------


def test_alias_resolves_to_the_deployment_the_catalog_names():
    resolved = resolve_selection(ModelSelection(model_id="instruct"), CATALOG)
    assert resolved.resolved_from == "alias"
    assert resolved.audio_model == AudioModel.model_validate(DEPLOYMENT)
    assert resolved.qualification == "local_runtime_detected"


def test_legacy_identity_selection_passes_through_strictly():
    legacy = CATALOG + [{"id": "bare", "name": "Bare profile", "available": True}]
    resolved = resolve_selection(ModelSelection(model_id="bare"), legacy)
    assert resolved.resolved_from == "identity" and resolved.model_id == "bare"


def test_unknown_model_fails_with_the_available_choices():
    with pytest.raises(ValueError) as exc:
        resolve_selection(ModelSelection(model_id="missing"), CATALOG)
    message = str(exc.value)
    assert "Unknown audio model 'missing'" in message
    assert "available choices" in message and "instruct" in message
    # The refusal says what the owner catalog actually offered.
    assert "uninstalled" in message


def test_unavailable_selection_is_refused_with_the_owner_reason():
    with pytest.raises(ValueError) as exc:
        resolve_selection(ModelSelection(model_id="uninstalled"), CATALOG)
    assert "unavailable" in str(exc.value) and "CUDA" in str(exc.value)


def test_deployment_selection_and_ambiguity():
    resolved = resolve_selection(ModelSelection(audio_model=DEPLOYMENT), CATALOG)
    assert resolved.resolved_from == "deployment" and resolved.available is True
    with pytest.raises(ValueError) as exc:
        resolve_selection(
            ModelSelection(audio_model={**DEPLOYMENT, "deployment_id": "audio-none"}), CATALOG
        )
    assert "Unknown audio deployment 'audio-none'" in str(exc.value)
    ambiguous = CATALOG + [
        {
            "id": "other",
            "available": True,
            "audio_model": {**DEPLOYMENT, "provider_id": "someone_else"},
        }
    ]
    with pytest.raises(ValueError) as exc:
        resolve_selection(ModelSelection(audio_model=DEPLOYMENT), ambiguous)
    assert "Ambiguous deployment" in str(exc.value)


def test_conflicting_selectors_never_resolve():
    with pytest.raises(ValidationError):
        ModelSelection(model_id="instruct", audio_model=AudioModel.model_validate(DEPLOYMENT))


def test_resolution_makes_no_owner_calls():
    """Selection resolution takes the catalog as data and never fetches."""
    from khipu import model_contracts

    original = getattr(model_contracts, "owner_request", None)
    assert original is None, "the contracts module must not reach the network"


# --- selection identity -------------------------------------------------------


def test_selection_identity_is_stable_and_binds_configuration():
    one = selection_identity(
        route_preset="basic",
        listening_mode=None,
        model_id="instruct",
        specialist_tasks=["tag_events"],
        seconds=10,
    )
    two = selection_identity(
        route_preset="basic",
        listening_mode=None,
        model_id="instruct",
        specialist_tasks=["tag_events"],
        seconds=10,
    )
    assert one["sha256"] == two["sha256"] and len(one["sha256"]) == 64
    other = selection_identity(
        route_preset="deep",
        listening_mode=None,
        model_id="instruct",
        specialist_tasks=["tag_events"],
        seconds=10,
    )
    assert other["sha256"] != one["sha256"]
    audio = selection_identity(
        route_preset="basic",
        listening_mode=None,
        audio_model=AudioModel.model_validate(DEPLOYMENT),
    )
    assert audio["identity"]["audio_model"]["deployment_id"] == DEPLOYMENT["deployment_id"]
    assert audio["identity"]["audio_model"] == DEPLOYMENT


def test_selection_identity_keeps_source_bytes_outside_it():
    """Source hashes identify the audio bytes and are never part of this digest."""
    value = selection_identity(route_preset="basic", listening_mode=None, seconds=12.5)
    assert "source_sha256" not in json.dumps(value["identity"])
    identity = value["identity"]
    assert (
        value["sha256"]
        == hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
    )


# --- saved presets and receipts still read ------------------------------------


def test_legacy_run_options_still_validate_with_decision_absent():
    from khipu.control import RunOptions

    legacy = dict(
        source=dict(kind="library", ref="a" * 64, label="Rain"),
        reasoning=False,
        provider_id="local_structured",
        reasoning_context="memory",
        generation="off",
        generation_model="sm-sfx",
        duration=10,
    )
    value = RunOptions.model_validate(legacy)
    assert value.decision is None and value.reasoning is False
    with_decision = RunOptions.model_validate(
        {**legacy, "decision": json.loads(example("decision-settings"))}
    )
    assert with_decision.decision is not None
    assert with_decision.decision.enabled is True
    assert with_decision.decision.provider_id == "typesafe"


def test_old_decision_receipts_read_and_new_fields_are_additive():
    from khipu.authority import create_decision_receipt

    old = create_decision_receipt(decision_id="d1", action="stop")
    assert "provider_id" not in old and "routing_basis" not in old
    new = create_decision_receipt(
        decision_id="d2",
        action="relisten",
        provider_id="typesafe",
        requested_model_id="jev-1.13.0",
        actual_model_id="jev-1.13.0",
        proposal_ref="telar/decision-routing/proposal/v1",
        routing_basis="jev",
    )
    assert new["routing_basis"] == "jev" and new["provider_id"] == "typesafe"
    assert json.dumps(new)


# --- federated catalog --------------------------------------------------------


def test_federated_rows_validate_and_mark_failed_sources():
    from khipu.model_contracts import FederatedModelRow

    rows = [
        FederatedModelRow(
            owner="oida",
            roles=["listening"],
            id="instruct",
            label="MOSS 4B Instruct",
            kind="model",
            deployment=AudioModel.model_validate(DEPLOYMENT),
            available=True,
        ),
        FederatedModelRow(
            owner="akousmata",
            roles=["retrieval"],
            id="clap-local",
            label="CLAP acoustic retrieval",
            kind="space",
            available=False,
            unavailable_reason="CLAP has not been provisioned",
        ),
    ]
    catalog = FederatedCatalog(
        observed_at="2026-09-20T23:00:00+00:00",
        sources={"oida": "ok", "akousmata": "ok"},
        rows=rows,
    )
    assert catalog.rows[0].catalog_status == "ok"
    with pytest.raises(ValidationError):
        FederatedModelRow(
            owner="oida",
            roles=["listening"],
            id="stale",
            label="Stale row",
            kind="model",
            available=True,
            catalog_status="unavailable",
        )


def test_federation_builder_reports_failures_without_stale_executable_rows():
    from khipu.federation import federated_catalog

    catalog = federated_catalog({"oida": "http://127.0.0.1:1", "germ": "http://127.0.0.1:1"})
    assert catalog["sources"]["oida"].startswith("unavailable:")
    assert catalog["contract"] == "telar/model-federation/v1"
    unavailable = [row for row in catalog["rows"] if row["catalog_status"] == "unavailable"]
    assert unavailable and all(row["available"] is False for row in unavailable)


def test_selection_identity_binds_specialist_deployments():
    one = selection_identity(
        route_preset="basic",
        listening_mode=None,
        specialist_tasks=["tag_events"],
        specialist_deployments={"tag_events": "efficientat-mn04"},
        seconds=10,
    )
    other = selection_identity(
        route_preset="basic",
        listening_mode=None,
        specialist_tasks=["tag_events"],
        specialist_deployments={"tag_events": "efficientat-mn10"},
        seconds=10,
    )
    assert one["sha256"] != other["sha256"]
    assert one["identity"]["specialist_deployments"] == {"tag_events": "efficientat-mn04"}
    # Unset deployments stay absent, not null-laden.
    plain = selection_identity(route_preset="basic", listening_mode=None)
    assert plain["identity"]["specialist_deployments"] == {}
