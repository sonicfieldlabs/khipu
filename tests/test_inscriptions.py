"""Coupled Khipu/Oída text path with synthetic providers and real owner stores."""

import base64
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import owner_binding
from khipu.owner_operations import identity, outcome, routes, settlement
from khipu.server import create_app


@pytest.fixture
def coupled(tmp_path, monkeypatch):
    from akousma.material_terms import MATERIAL_ACTIONS

    # Coupled with a real Oída owner in this process. Khipu's own environment
    # does not install Oída, so these cases skip there and run in the cohort
    # qualification prefix, where the owner wheels are installed together.
    pytest.importorskip("oida", reason="Oída is not importable from this environment")
    from oida.reasoning.contracts import ModelDescriptor, ProviderDescriptor, ProviderResult
    from oida.reasoning.registry import ProviderRegistry
    from oida.representation_api import build_router

    class Provider:
        provider_id = "fixture-text"
        calls = 0

        def probe(self):
            return ProviderDescriptor(
                id=self.provider_id,
                name="Synthetic text fixture",
                kind="openai_compatible",
                locality="local",
                enabled=True,
                available=True,
                authenticated=True,
                capabilities=["text"],
            )

        def list_models(self):
            return [
                ModelDescriptor(
                    id="fixture-model",
                    provider_id=self.provider_id,
                    name="fixture",
                    locality="local",
                    capabilities=["text"],
                )
            ]

        def complete(self, request):
            self.calls += 1
            packet = json.loads(request.user_prompt)
            primary = packet["material"][0]["representation_ref"]
            claims = (
                []
                if packet["intent"] == "sound"
                else [
                    dict(
                        category="undetermined",
                        statement="The supplied inscription establishes no acoustic event.",
                        representation_ref=primary,
                        evidence_refs=[primary],
                        measurement_ref="",
                    )
                ]
            )
            return ProviderResult(
                provider_id=self.provider_id,
                model_id=request.model_id,
                status="ok",
                parsed=dict(
                    status="completed",
                    text="<script>window.fixture=true</script>\n\nhum\n",
                    reason="",
                    claims=claims,
                ),
                raw_metadata=dict(classification="synthetic_fixture"),
            )

    provider = Provider()
    registry = ProviderRegistry()
    registry.register(provider)
    owner = FastAPI()

    def admin(request):
        if request.headers.get("X-Owner") != "fixture":
            raise HTTPException(403, "fixture owner required")

    owner.include_router(
        build_router(
            data_dir=tmp_path / "oida",
            memory_root=lambda: tmp_path / "memory",
            workspace_ref="fixture:workspace",
            actor_ref="owner:fixture",
            registry_factory=lambda: registry,
            require_admin=admin,
        )
    )

    @owner.get("/reasoning/providers")
    def providers():
        return dict(providers=[provider.probe().model_dump(mode="json")])

    @owner.get("/reasoning/models")
    def models(provider_id: str):
        assert provider_id == provider.provider_id
        return dict(models=[m.model_dump(mode="json") for m in provider.list_models()])

    inner = TestClient(owner)
    calls = []

    def send(origin, path, **kwargs):
        assert origin == "http://127.0.0.1:19991", "text reached another owner"
        calls.append((path, kwargs))
        response = inner.request(
            kwargs.get("method") or ("POST" if kwargs.get("data") is not None else "GET"),
            path,
            content=kwargs.get("data"),
            headers={"X-Owner": "fixture", "Content-Type": "application/json"},
        )
        if response.status_code >= 400:
            raise HTTPException(response.status_code, response.json()["detail"])
        return response.json()

    monkeypatch.setattr("khipu.source_inputs._owner_request", send)
    monkeypatch.setenv("AKOUSMATA_PATH", str(tmp_path / "memory"))
    owner_binding.configure({}, None)
    client = TestClient(
        create_app(owner_urls={"oida": "http://127.0.0.1:19991"}), client=("127.0.0.1", 55000)
    )
    scope = [dict(kind="workspace", ref="fixture:workspace")]
    uses = sorted(MATERIAL_ACTIONS - {"export_public", "disclose_external"})
    yield client, inner, provider, calls, scope, uses
    owner_binding.configure({}, None)


def execution(scope, **updates):
    return dict(
        source=dict(
            material_base64=base64.b64encode(b"hum\r\n  hum\r\n").decode(),
            terms_ref="fixture:source",
        ),
        intent="sound",
        provider_id="fixture-text",
        model_id="fixture-model",
        scope_path=scope,
        remember=True,
        **updates,
    )


def permit(client, uses, terms="fixture:source"):
    response = client.put(
        "/api/owner/inscriptions/terms/" + terms,
        json=dict(actions=uses, basis="Synthetic owned inscription"),
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("unsupported", ["swarm", "run", "invocation"])
def test_caller_scope_cannot_supply_coordinator_or_invocation_facts(coupled, unsupported):
    client, inner, provider, calls, scope, uses = coupled
    permit(client, uses)
    requested = [*scope, dict(kind=unsupported, ref="caller-invented")]
    assert (
        client.post("/api/owner/inscriptions/execute", json=execution(requested)).status_code == 422
    )
    assert (
        inner.post(
            "/representations/execute", headers={"X-Owner": "fixture"}, json=execution(requested)
        ).status_code
        == 422
    )
    assert provider.calls == 0
    assert not any(path == "/representations/execute" for path, _ in calls)


def test_inspected_adoption_generation_and_participants_are_enforced(coupled):
    client, inner, provider, _calls, scope, uses = coupled
    permit(client, uses)
    stale = execution(scope, expected_profile_generation=3)
    assert client.post("/api/owner/inscriptions/execute", json=stale).status_code == 409
    authority = dict(
        scope_path=scope,
        party_refs=["unverified:other"],
        actions=["apply"],
        basis="Unverified party label",
    )
    assert (
        client.post("/api/owner/listening-profiles/authorities", json=authority).status_code == 403
    )
    assert (
        inner.post(
            "/listening/profiles/authorities", headers={"X-Owner": "fixture"}, json=authority
        ).status_code
        == 403
    )
    assert provider.calls == 0
    supported = [*scope, dict(kind="workflow", ref="owner-declared-study")]
    accepted = client.post(
        "/api/owner/inscriptions/execute", json=execution(supported, expected_profile_generation=0)
    )
    assert accepted.status_code == 200, accepted.text
    assert provider.calls == 1


@pytest.mark.parametrize("basis", ["informed", "shared_analysis", "unknown"])
def test_explicit_return_preserves_source_and_selected_prior_account_bytes(coupled, basis):
    client, _inner, provider, _calls, scope, uses = coupled
    permit(client, uses)
    first = client.post(
        "/api/owner/inscriptions/execute", json=execution(scope) | {"intent": "listen"}
    ).json()
    detail = client.get(
        "/api/owner/history/inscriptions/" + first["execution"]["record_ref"]
    ).json()
    account = detail["outputs"][0]["representation_ref"]
    source = detail["primary_representation_ref"]
    prepared = client.post(
        "/api/owner/history/inscriptions/" + detail["record"]["akousma_id"] + "/revisit",
        json=dict(representation_ref=source, context_basis=basis, account_refs=[account]),
    ).json()
    request = dict(
        **prepared["request"],
        provider_id="fixture-text",
        model_id="fixture-model",
        scope_path=scope,
        selection=[dict(start=0, end=5)],
        expected_profile_generation=0,
    )
    request["context_inputs"] = [
        dict(representation_ref=account, role="account", selection=[dict(start=0, end=8)])
    ]
    result = client.post("/api/owner/inscriptions/execute", json=request)
    assert result.status_code == 200, result.text
    block = result.json()["record"]
    assert block["return"]["context_basis"] == basis and block["return"]["kind"] == "original"
    accesses = block["accesses"]
    assert (
        accesses[0]["representation_ref"] == source and accesses[0]["coverage"]["kind"] == "partial"
    )
    prior = next(access for access in accesses if access["role"] == "account")
    assert prior["representation_ref"] == account and prior["coverage"]["ranges"] == [
        dict(start=0, end=8)
    ]
    assert provider.calls == 2
    request["context_inputs"][0]["selection"] = [dict(start=0, end=1000000)]
    rejected = client.post("/api/owner/inscriptions/execute", json=request)
    assert rejected.status_code == 422 and provider.calls == 2


def test_http_continuation_and_station_disclosure_cross_many_withheld_records(coupled):
    import os
    from copy import deepcopy

    from akousma import AkousmataStore
    from akousma.material_terms import MaterialTerms
    from akousma.representation_store import RepresentationStore
    from akousma.representations import REPRESENTATION_CONTRACTS

    client, _inner, _provider, _calls, scope, uses = coupled
    permit(client, uses)
    first = client.post("/api/owner/inscriptions/execute", json=execution(scope)).json()
    root = AkousmataStore(os.environ["AKOUSMATA_PATH"])
    try:
        terms = MaterialTerms(root, actor_ref="owner:fixture")
        terms.set("fixture:hidden", actions=uses, basis="Synthetic navigation test")
        memory = RepresentationStore(root, authorize=terms.permit)
        original = memory.get(first["execution"]["record_ref"])
        block = original["extensions"]["earworm_representation"]
        artifacts = {
            rep["artifact"]["sha256"]: memory.read_bytes(rep["representation_id"])
            for rep in block["representations"]
        }
        for number in range(780):
            mapping = {
                r["representation_id"]: f"fixture:rep:{number}:{i}"
                for i, r in enumerate(block["representations"])
            }
            mapping.update(
                {
                    original["akousma_id"]: f"fixture:page:{number:04d}",
                    block["operation_ref"]: f"fixture:op:{number:04d}",
                }
            )
            if number >= 230:
                mapping["fixture:source"] = "fixture:hidden"

            def replace(value, mapping=mapping):
                if isinstance(value, str):
                    return mapping.get(value, value)
                if isinstance(value, list):
                    return [replace(item) for item in value]
                if isinstance(value, dict):
                    return {k: replace(v) for k, v in value.items()}
                return value

            record = replace(deepcopy(original))
            memory.put(
                record,
                supported_contracts=REPRESENTATION_CONTRACTS,
                resolve_artifact=lambda rep: artifacts[rep["artifact"]["sha256"]],
            )
        old = terms.get("fixture:hidden")
        terms.set(
            "fixture:hidden",
            actions=[a for a in uses if a != "disclose_local"],
            basis="Local disclosure withheld",
            expected_revision=old["revision"],
        )
        general = client.get("/api/owner/station/settings").json()
        assert (
            client.put(
                "/api/owner/station/settings",
                json=dict(changes={"enabled": True}, expected_revision=general["revision"]),
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/owner/station/inscriptions/settings",
                json=dict(enabled=True, expected_revision=0),
            ).status_code
            == 200
        )

        def browse(path):
            cursor, found, empty = None, [], False
            for _ in range(30):
                params = dict(
                    limit=200, query="fixture:page:", **({"cursor": cursor} if cursor else {})
                )
                response = client.get(path, params=params)
                assert response.status_code == 200, response.text
                page = response.json()
                found.extend(row["akousma_id"] for row in page["records"])
                empty |= not page["records"] and bool(page["next_cursor"])
                cursor = page["next_cursor"]
                if not cursor:
                    return found, empty
            pytest.fail("Continuation did not reach the end")

        owner, _ = browse("/api/owner/history/inscriptions")
        station, empty = browse("/api/station/v2/inscriptions")
        assert len(owner) == 780 and len(set(owner)) == 780
        assert station == [f"fixture:page:{n:04d}" for n in range(229, -1, -1)] and empty
        old = terms.get("fixture:hidden")
        terms.set(
            "fixture:hidden",
            actions=[],
            basis="Metadata withheld",
            expected_revision=old["revision"],
        )
        owner, empty = browse("/api/owner/history/inscriptions")
        assert owner == station and empty
    finally:
        root.close()


def test_file_work_history_station_and_return_keep_exact_provenance(coupled):
    client, inner, provider, calls, scope, uses = coupled
    permit(client, uses)
    options = client.get("/api/owner/inscriptions/providers")
    assert options.status_code == 200 and options.json()["providers"][0]["id"] == "fixture-text"
    assert client.get("/api/owner/inscriptions/providers/fixture-text/models").status_code == 200
    result = client.post("/api/owner/inscriptions/execute", json=execution(scope))
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["execution"]["acoustic_execution"] is False and provider.calls == 1
    rid = value["execution"]["record_ref"]
    detail = client.get("/api/owner/history/inscriptions/" + rid).json()
    assert any(item["text"] == "hum\r\n  hum\r\n" for item in detail["artifacts"])
    assert any(item["text"] == value["text"] for item in detail["artifacts"])
    work = detail["outputs"][0]["representation_ref"]
    prepared = client.post(
        "/api/owner/history/inscriptions/" + rid + "/revisit", json=dict(representation_ref=work)
    )
    assert prepared.status_code == 200 and prepared.json()["status"] == "prepared_not_executed"
    assert provider.calls == 1 and prepared.json()["request"]["remember"] is False
    returned = client.post(
        "/api/owner/inscriptions/execute",
        json=dict(
            **prepared.json()["request"],
            provider_id="fixture-text",
            model_id="fixture-model",
            scope_path=scope,
        ),
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["record"]["return"]["kind"] == "descendant" and provider.calls == 2
    # The owner projection independently checks local disclosure.
    station = inner.get("/representations/station/" + rid, headers={"X-Owner": "fixture"})
    assert (
        station.status_code == 200 and station.json()["contract"] == "khipu/station-inscription/v2"
    )
    previous = client.get("/api/owner/inscriptions/terms/fixture:source").json()
    assert client.get("/api/station/v2/inscriptions").status_code == 403
    general = client.get("/api/owner/station/settings").json()
    shared = client.put(
        "/api/owner/station/settings",
        json=dict(changes={"enabled": True}, expected_revision=general["revision"]),
    )
    assert shared.status_code == 200, shared.text
    text_share = client.put(
        "/api/owner/station/inscriptions/settings", json=dict(enabled=True, expected_revision=0)
    )
    assert text_share.status_code == 200
    assert client.get("/api/station/v2/inscriptions/" + rid).status_code == 200
    client.put(
        "/api/owner/inscriptions/terms/fixture:source",
        json=dict(
            actions=["read", "read_metadata"],
            basis="Withdraw other uses",
            expected_revision=previous["revision"],
        ),
    )
    assert (
        inner.get("/representations/station/" + rid, headers={"X-Owner": "fixture"}).status_code
        == 403
    )
    assert client.get("/api/station/v2/inscriptions/" + rid).status_code == 403
    assert (
        client.post(
            "/api/owner/history/inscriptions/" + rid + "/revisit",
            json=dict(representation_ref=work),
        ).status_code
        == 403
    )
    assert not any("germ" in path or "/gateway/listen" in path for path, _ in calls)


def test_scoped_revision_import_is_distinct_from_adoption_and_editing(coupled):
    client, _, _, _, scope, uses = coupled
    imported = client.post("/api/owner/listening-profiles/presets/minimal", json={}).json()
    assert imported["adoption"] == "not_adopted"
    state = client.get("/api/owner/listening-profiles").json()
    assert state["active_adoptions"] == []
    authority = client.post(
        "/api/owner/listening-profiles/authorities",
        json=dict(
            scope_path=scope,
            party_refs=["owner:fixture"],
            actions=["adopt", "apply", "replace", "revoke"],
            basis="Fixture scope",
        ),
    ).json()
    adopted = client.post(
        "/api/owner/listening-profiles/adoptions",
        json=dict(
            revision_ref=imported["document"]["revision_ref"],
            scope_path=scope,
            party_refs=["owner:fixture"],
            authority_ref=authority["authority_ref"],
            expected_generation=0,
        ),
    )
    assert adopted.status_code == 200, adopted.text
    client.put(
        "/api/owner/listening-profiles/drafts",
        json=dict(document_id="fixture:draft", text="# Changed\n", expected_sha256=None),
    )
    active = client.get("/api/owner/listening-profiles").json()
    assert active["active_adoptions"][0]["document_sha256"] == imported["document"]["sha256"]
    permit(client, uses)
    permit(client, uses, imported["document"]["terms_ref"])
    request = execution(scope, authority_ref=authority["authority_ref"])
    result = client.post("/api/owner/inscriptions/execute", json=request)
    assert result.status_code == 200, result.text
    assert result.json()["execution"]["applications"]
    changed = dict(request, scope_path=[dict(kind="workspace", ref="other")])
    assert client.post("/api/owner/inscriptions/execute", json=changed).status_code == 409


def test_owner_boundary_and_transport_close_before_execution(coupled):
    client, _, provider, calls, scope, uses = coupled
    permit(client, uses)
    for state in ("pause", "stop"):
        client.post("/api/owner/transport/" + state, json={})
        calls.clear()
        assert (
            client.post("/api/owner/inscriptions/execute", json=execution(scope)).status_code == 409
        )
        assert calls == [] and provider.calls == 0
        client.post("/api/owner/transport/resume", json={})
    assert (
        client.put(
            "/api/owner/inscriptions/terms/fixture:source",
            headers={"Origin": "https://other.test"},
            json={},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/owner/inscriptions/execute", json=dict(execution(scope), fallback="audio")
        ).status_code
        == 422
    )


def test_inscription_transport_uses_precall_identity_and_never_guesses_cancel():
    action = dict(
        owner="oida",
        path="/representations/execute",
        **identity("oida", "/representations/execute", dict(operation_ref="opr_fixture")),
    )
    assert routes(action) == ("/representations/executions/opr_fixture", None)
    receipt = dict(
        contract="oida/representation-execution/v1",
        operation_ref="opr_fixture",
        status="completed",
        finished_at="2026-10-12T00:00:00Z",
    )
    assert outcome(action, dict(execution=receipt)) == "complete"
    assert settlement(action, dict(receipt, operation_ref="other")) == "needs_review"
    assert outcome(action, dict(status="complete")) == "needs_review"
