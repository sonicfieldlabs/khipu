import copy
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_eval_campaigns import engine, freeze, settle
from test_eval_evaluations import annotate, evaluation, review, selected

from khipu.benchmark import presets
from khipu.benchmark.api import build_router
from khipu.benchmark.comparison_view import evidence
from khipu.benchmark.evaluations import Choice, Comparison, Evaluations
from khipu.workspace import WorkspaceRegistry


def test_shared_presets_resolve_exact_campaigns_without_writes(tmp_path):
    c = engine(tmp_path / "absent")
    rows = presets.catalogue()["presets"]
    assert len(rows) == 4
    for row in rows:
        assert presets.resolve_saved(presets.saved_binding(row)) == row
        config = row["configuration"]
        plan = c.preview(config)["plan"]
        assert plan["recipe_sha256"] == row["recipe_sha256"]
        assert plan["corpus_sha256"] == row["corpus_sha256"]
        assert {t["exercise"] for t in plan["trials"]} == set(config["exercises"])
        assert {t["clip_id"] for t in plan["trials"]} == {a["id"] for a in row["assets"]}
        for t in plan["trials"]:
            assert t["input_sha256"] == next(
                a["sha256"] for a in row["assets"] if a["id"] == t["clip_id"]
            )
        assert plan["physical_model_calls"] == plan["maximum_cost_usd"] == 0
    assert not (tmp_path / "absent").exists()


def test_template_binding_uses_existing_project_lifecycle_and_no_autostart(tmp_path):
    registry = WorkspaceRegistry(tmp_path / "registry", tmp_path / "trial")
    value = presets.Template(preset_id="sound_matter-v1", slug="eval-matter", name="Matter")
    preview = presets.preview_template(value)
    assert not registry.workspaces.exists()
    request = presets.CreateTemplate(**value.model_dump(), expected=preview["sha256"])
    made = presets.create_template(registry, request)
    manifest = registry.load(value.slug)
    assert made["workspace"] == manifest and manifest["kind"] == "project"
    assert presets.resolve_saved(manifest["eval_preset"]) == preview["preset"]
    assert not registry.active() and not registry.pending()
    assert not list(registry.workspaces.rglob("benchmark"))
    registry.rename(value.slug, name="Renamed", description="Retained recipe")
    assert registry.load(value.slug)["eval_preset"] == manifest["eval_preset"]
    with pytest.raises(HTTPException):
        presets.create_template(registry, request)
    assert registry.load(value.slug)["name"] == "Renamed"


def test_stale_template_and_recipe_cannot_create_or_silently_rebind(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "registry", tmp_path / "trial")
    value = presets.Template(preset_id="fart-v1", slug="eval-fart", name="Fart")
    p = presets.preview_template(value)
    request = presets.CreateTemplate(**value.model_dump(), expected=p["sha256"])
    with pytest.raises(HTTPException):
        presets.create_template(registry, request.model_copy(update={"name": "Changed"}))
    assert not registry.workspaces.exists()
    original = presets.catalogue()
    changed = copy.deepcopy(original)
    changed["presets"][-1]["sha256"] = "0" * 64
    monkeypatch.setattr(presets, "catalogue", lambda: changed)
    with pytest.raises(HTTPException):
        presets.resolve_saved(presets.saved_binding(p["preset"]))
    with pytest.raises(HTTPException):
        presets.create_template(registry, request)
    assert not registry.workspaces.exists()


def test_preset_template_api_owner_boundary_and_active_handoff(tmp_path):
    registry = WorkspaceRegistry(tmp_path / "registry", tmp_path / "trial")
    registry.create(slug="current", name="Current", kind="project")
    context = registry.context("current")
    c = engine(context.paths["station"], workspace=context.public())
    app = FastAPI()
    app.include_router(
        build_router(
            {},
            context,
            campaigns=c,
            workspace_registry=registry,
        )
    )
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        base = "/api/owner/benchmark"
        assert client.get(base + "/presets").status_code == 200
        assert client.get(base + "/presets/current").json() == {"preset": None}
        payload = {"preset_id": "soundscape_to_text-v1", "name": "Scene", "slug": "eval-scene"}
        assert client.post(base + "/templates/preview", json=payload).status_code == 403
        assert (
            client.post(
                base + "/templates", json=payload, headers={"Origin": "https://elsewhere.invalid"}
            ).status_code
            == 403
        )
        headers = {"Origin": "http://localhost"}
        p = client.post(base + "/templates/preview", json=payload, headers=headers)
        assert p.status_code == 200
        assert not (registry.workspaces / "eval-scene").exists()
        result = client.post(
            base + "/templates", json={**payload, "expected": p.json()["sha256"]}, headers=headers
        )
        assert result.status_code == 200
        assert client.get(base + "/presets/current").json() == {"preset": None}
        assert client.get(base + "/presets/not-a-preset").status_code == 404
    new_context = registry.context("eval-scene")
    new_app = FastAPI()
    new_app.include_router(
        build_router(
            {},
            new_context,
            campaigns=engine(new_context.paths["station"], workspace=new_context.public()),
            workspace_registry=registry,
        )
    )
    with TestClient(new_app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        assert client.get(base + "/presets/current").json()["preset"] == p.json()["preset"]


def test_comparison_evidence_is_bound_read_only_and_rejects_changed_campaign(tmp_path):
    c = engine(tmp_path)
    # Canonical JSON sorts object keys; A/B must follow configuration, not hash-map order.
    a, b = sorted(
        [freeze(c, {"exercises": ["soundscape_to_text"]}, key=k) for k in ("a", "b")],
        reverse=True,
    )
    for cid in (a, b):
        c.start(cid)
        settle(c)
    e = Evaluations(c)
    reference = annotate(e, selected(c, a))
    choices = []
    for cid in (a, b):
        sel = selected(c, cid).model_copy(update={"reference_id": reference["id"]})
        ev = evaluation(e, sel, key=cid)
        rs = [review(e, ev["id"], reviewer=who, value=0) for who in ("one", "two")]
        choices.append(Choice(evaluation_id=ev["id"], review_ids=[r["id"] for r in rs]))
    comparison = e.compare(
        Comparison(
            campaign_a=a, campaign_b=b, condition="native", choices=choices, idempotency_key="pair"
        )
    )
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    view = evidence(e, comparison["id"])
    assert [v["id"] for v in view["campaigns"]] == [a, b]
    assert {v["selection"]["reference_id"] for v in view["evaluations"]} == {reference["id"]}
    assert comparison["body"]["result"]["exercises"]["soundscape_to_text"]["a"] == 0
    assert not comparison["body"]["quality_eligible"]
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    with c.store.edit(a) as (_, append):
        append("changed", {"campaign": {"status": "partial"}})
    with pytest.raises(HTTPException):
        evidence(e, comparison["id"])


def test_workspace_preset_does_not_contain_subject_memory_or_secrets(tmp_path):
    registry = WorkspaceRegistry(tmp_path / "registry", tmp_path / "trial")
    p = presets.resolve("acousmatic_contract-v1")
    made = registry.create(
        slug="acousmatic", name="Acousmatic", kind="project", eval_preset=presets.saved_binding(p)
    )
    assert set(made["eval_preset"]) == {"id", "sha256"}
    assert "reference_id" not in json.dumps(made["eval_preset"])
