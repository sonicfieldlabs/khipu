"""Phase 2: provenance, blind bindings, historical identity and workspace admission."""

import base64
import copy
import io
import json
import sqlite3
import wave
from contextlib import closing, nullcontext

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu.benchmark import catalog
from khipu.benchmark.api import build_router
from khipu.benchmark.imports import ImportStore, canonical, example
from khipu.benchmark.pack import package
from khipu.benchmark.service import BenchmarkService
from khipu.benchmark.sources import digest


class Reads:
    denied = False
    offline = False

    def budget(self, seconds):
        return nullcontext()

    def visibility(self, ids):
        if self.offline:
            raise OSError("offline")
        return {i: "forgotten" if self.denied else "available" for i in ids}

    def routing_disclosed(self, ids):
        return {i: not self.denied for i in ids}


def replace_artifact(bundle, name, content):
    artifact = next(a for a in bundle["artifacts"] if a["name"] == name)
    artifact["content_base64"] = base64.b64encode(content).decode()
    artifact["sha256"] = digest(content)


def artifact(name, kind, value):
    raw = canonical(value) + b"\n"
    return dict(
        name=name, kind=kind, content_base64=base64.b64encode(raw).decode(), sha256=digest(raw)
    )


def with_run():
    bundle = example()
    run = dict(
        schema_version="0.1.0",
        run_id="RUN-OLD",
        suite_id="auditumswe-pilot-fixtures",
        suite_version="0.1.0-fixture.1",
        score_version="score-v0.1",
        track="direct_raw",
        model_config_id="old-requested-model",
        provider_config_id="old-provider",
        prompt_hash="a" * 64,
        schema_hash="b" * 64,
        started_at="2026-07-09T00:00:00Z",
        status="completed",
        item_count=1,
        trial_count=1,
        iteration_policy=dict(
            canonical_iterations=1,
            additional_iterations=0,
            selected_item_ids=[],
            selection_hash="c" * 64,
        ),
        environment={"legacy_taxonomy": "heard-is-model-output"},
        artifact_checksums={},
    )
    bundle["artifacts"].append(artifact("run.json", "run", run))
    bundle["artifacts"].append(
        artifact(
            "scores.jsonl",
            "scores",
            dict(
                schema_version="0.1.0",
                score_id="SCORE-OLD",
                run_id="RUN-OLD",
                item_id="ITEM-FIXTURE-FART",
                scope="item",
                base_score=50,
                hallucination_penalty=0,
                final_score=50,
                metrics={"historical_epsilon_geometric": 0.01},
            ),
        )
    )
    return bundle


def test_released_resources_have_valid_schemas_hashes_and_exact_blind_membership():
    for name in ("recipes", "corpus", "references"):
        catalog.validate(catalog.document(name + ".json"), name + ".schema.json")
    recipes = catalog.exercises()
    for prompt in recipes["prompts"].values():
        assert digest(prompt["text"].encode()) == prompt["sha256"]
    value = catalog.document("corpus.json")
    assert len(value["items"]) == 4 and len(value["assets"]) == 6
    assert len({a["sha256"] for a in value["assets"]}) == 6
    for item in value["items"]:
        spec = next(e for e in recipes["exercises"] if e["id"] == item["exercise"])
        assert len(item["asset_ids"]) == spec["clips_per_item"]
        assert catalog.reference(item["id"])["id"] == item["reference_id"]
        for asset in item["asset_ids"]:
            blind = catalog.subject_input(item["id"], asset)
            assert set(blind) == {"audio", "sha256", "media_type"}
            measured = catalog.measurements(blind["audio"])
            assert (
                spec["duration_target_seconds"][0]
                <= measured["duration_seconds"]
                <= spec["duration_target_seconds"][1]
            )
            assert measured["input_sha256"] == blind["sha256"]
    assert "role_simulations" not in json.dumps(catalog.corpus())
    with pytest.raises(ValueError):
        catalog.subject_input("item-1", "clip-2-1")


def test_conditions_deliver_exact_raw_and_isolated_versioned_prompts():
    raw = catalog.request_envelope("fart", "direct", "direct_raw")
    assert raw["system"] is None and raw["user"] == "What do you hear?" and raw["tools"] == []
    spontaneous = catalog.request_envelope("acousmatic_contract", "spontaneous", "direct_raw")
    assert spontaneous == raw
    with pytest.raises(ValueError):
        catalog.request_envelope("fart", "direct", "native")
    with pytest.raises(ValueError):
        catalog.request_envelope("fart", "direct", "direct_raw", observation="leak")
    native = catalog.request_envelope("sound_matter", "description", "native")
    guided = catalog.request_envelope("sound_matter", "description", "guided")
    assert native["user"] in guided["user"] and native["sha256"] != guided["sha256"]
    measured = catalog.measurements(catalog.subject_input("item-2", "clip-2-1")["audio"])
    first = catalog.request_envelope(
        "sound_matter", "description", "instrumented", measured=measured
    )
    second = catalog.request_envelope(
        "sound_matter",
        "description",
        "instrumented",
        measured=measured,
        observation="test observation",
    )
    assert (
        first["stage"] == "instrumented_observation" and second["stage"] == "instrumented_synthesis"
    )
    assert '"test observation"' in second["user"] and second["fresh_context"]


def test_measurements_known_pcm_and_invalid_input():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(2)
        w.writeframes(b"\x00\x40\x00\xc0\x00\x40\x00\xc0")
    value = catalog.measurements(buffer.getvalue())
    assert value["duration_seconds"] == 2
    assert value["peak"] == value["rms"] == [0.5]
    assert value["zero_crossing_rate"] == [1.0]
    with pytest.raises((ValueError, wave.Error, EOFError)):
        catalog.measurements(b"not wave")


def test_preview_is_pure_import_is_byte_preserving_idempotent_and_restart_safe(tmp_path):
    store = ImportStore(tmp_path / "absent", Reads())
    bundle = with_run()
    raw = canonical(bundle)
    preview = store.preview(raw)
    assert not store.root.exists()
    key = preview["projection"]["key"]
    assert store.save(raw, key)["state"] == "imported"
    assert store.save(raw, key)["state"] == "already_imported"
    restarted = ImportStore(store.root, Reads())
    loaded = restarted.get(key)
    assert loaded["raw"] == raw and loaded["bundle"] == bundle
    for old, new in zip(bundle["artifacts"], loaded["bundle"]["artifacts"], strict=True):
        assert base64.b64decode(old["content_base64"]) == base64.b64decode(new["content_base64"])
    assert loaded["records"]["scores"][0]["metrics"]["historical_epsilon_geometric"] == 0.01
    assert loaded["records"]["run"][0]["environment"]["legacy_taxonomy"] == "heard-is-model-output"
    projection = restarted.list()["suites"][0]
    assert projection["quality_eligible"] is False and projection["signature_verified"] is False
    assert projection["items"][2]["asset_ids"] == [
        "AUD-FIXTURE-ACOUSMATIC-A",
        "AUD-FIXTURE-ACOUSMATIC-B",
    ]
    assert "reference_descriptions" not in json.dumps(projection)
    assert "historical_epsilon_geometric" not in json.dumps(projection)
    restarted.forget(key)
    assert restarted.list()["suites"] == []
    with closing(sqlite3.connect(restarted.path())) as db:
        assert db.execute("SELECT count(*) FROM identities").fetchone()[0] == 0


def test_hash_bound_review_and_identity_conflict_are_atomic(tmp_path):
    store = ImportStore(tmp_path, Reads())
    bundle = example()
    raw = canonical(bundle)
    first = store.preview(raw)["projection"]["key"]
    with pytest.raises(HTTPException) as e:
        store.save(raw, "0" * 64)
    assert e.value.status_code == 409 and not store.path().exists()
    store.save(raw, first)
    suite = catalog.document("historical/suite.json")
    suite["prompts"]["fart-direct-v1"] = "changed"
    replace_artifact(bundle, "suite.json", canonical(suite))
    with pytest.raises(HTTPException) as e:
        store.preview(canonical(bundle))
    assert e.value.status_code == 409
    assert len(store.list()["suites"]) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "checksum",
        "duplicate",
        "path",
        "schema",
        "gold",
        "asset",
        "rights",
        "version",
        "response",
        "nan",
    ],
)
def test_invalid_imports_never_write(tmp_path, mutation):
    bundle = with_run()
    suite = catalog.document("historical/suite.json")
    if mutation == "checksum":
        bundle["artifacts"][0]["sha256"] = "0" * 64
    if mutation == "duplicate":
        bundle["artifacts"].append(copy.deepcopy(bundle["artifacts"][0]))
    if mutation == "path":
        bundle["artifacts"][0]["name"] = "../escape"
    if mutation == "schema":
        bundle["extra"] = "not permitted"
    if mutation == "gold":
        refs = [json.loads(x) for x in catalog.resource("historical/pilot-gold.jsonl").splitlines()]
        refs[0]["item_id"] = "ITEM-MISSING"
        replace_artifact(bundle, "pilot-gold.jsonl", b"\n".join(canonical(x) for x in refs))
    if mutation == "asset":
        suite["items"][0]["audio_asset_ids"] = ["AUD-MISSING"]
    if mutation == "rights":
        suite["audio_assets"][0]["rights"]["consent_status"] = "unknown"
    if mutation == "version":
        suite["suite_version"] = "changed"
    if mutation in {"asset", "rights", "version"}:
        replace_artifact(bundle, "suite.json", canonical(suite))
    if mutation == "response":
        bundle["artifacts"].append(
            artifact(
                "responses.jsonl",
                "responses",
                dict(
                    schema_version="0.1.0",
                    response_id="RESP-X",
                    trial_id="TRIAL-MISSING",
                    sealed_at="2026-07-09T00:00:00Z",
                    text="private",
                    sha256="0" * 64,
                    parse_status="not_requested",
                ),
            )
        )
    raw = canonical(bundle) if mutation != "nan" else b'{"x": NaN}'
    with pytest.raises(HTTPException) as e:
        ImportStore(tmp_path, Reads()).preview(raw)
    assert e.value.status_code == 422 and "private" not in e.value.detail
    assert not (tmp_path / "benchmark").exists()


def test_disclosure_revocation_and_offline_fail_closed_in_all_projections(tmp_path):
    reads = Reads()
    store = ImportStore(tmp_path, reads)
    bundle = example()
    bundle["record_ids"] = ["akm_old"]
    bundle["routing_decision_ids"] = ["decision-old"]
    raw = canonical(bundle)
    key = store.preview(raw)["projection"]["key"]
    store.save(raw, key)
    reads.denied = True
    assert store.list() == {"suites": [], "withheld": 1}
    with pytest.raises(HTTPException) as e:
        store.get(key)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        store.preview(raw)
    assert e.value.status_code == 403
    reads.denied = False
    reads.offline = True
    assert store.list()["withheld"] == 1
    store.forget(key)
    assert store.list()["withheld"] == 0


def test_store_symlink_cannot_escape_workspace(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "benchmark").symlink_to(outside, target_is_directory=True)
    with pytest.raises(HTTPException) as e:
        ImportStore(root, Reads()).preview(canonical(example()))
    assert e.value.status_code == 409 and list(outside.iterdir()) == []


def test_api_catalogue_preview_import_and_evaluator_boundary(tmp_path):
    app = FastAPI()
    app.include_router(build_router({}, service=BenchmarkService(tmp_path, Reads())))
    c = TestClient(app, client=("127.0.0.1", 1234))
    base = "/api/owner/benchmark"
    for path in ("/exercises", "/suites", "/items", "/import/example"):
        assert c.get(base + path).status_code == 200
    assert not (tmp_path / "benchmark").exists()
    bundle = c.get(base + "/import/example").json()
    headers = {"Origin": "http://testserver"}
    assert c.post(base + "/import/preview", json=bundle).status_code == 403
    p = c.post(base + "/import/preview", json=bundle, headers=headers)
    assert p.status_code == 200 and not (tmp_path / "benchmark").exists()
    key = p.json()["key"]
    assert c.post(base + "/import?expected=" + key, json=bundle, headers=headers).status_code == 200
    data = c.get(base + "/suites").json()
    assert len(data["suites"]) == 2 and "reference_descriptions" not in json.dumps(data)
    assert (
        c.get(base + f"/references/{key}/ITEM-FIXTURE-FART").json()["projection"]
        == "evaluator_only"
    )
    assert c.get(base + "/activity").json()["total"] == 0
    assert c.post(base + f"/imports/{key}/forget", headers=headers).status_code == 200
    assert len(c.get(base + "/suites").json()["suites"]) == 1


def test_pack_preserves_file_bytes_and_rejects_external_paths(tmp_path):
    raw = b' {"original": "spacing"}\r\n'
    (tmp_path / "note.json").write_bytes(raw)
    spec = {
        "record_ids": [],
        "routing_decision_ids": [],
        "artifacts": [{"name": "note.json", "kind": "attachment", "path": "note.json"}],
    }
    descriptor = tmp_path / "descriptor.json"
    descriptor.write_bytes(canonical(spec))
    value = package(descriptor)
    assert base64.b64decode(value["artifacts"][0]["content_base64"]) == raw
    spec["artifacts"][0]["path"] = "../outside.json"
    descriptor.write_bytes(canonical(spec))
    with pytest.raises(ValueError):
        package(descriptor)


def test_historical_completed_trial_binds_corpus_and_response_bytes(tmp_path):
    bundle = with_run()
    asset = catalog.document("historical/suite.json")["audio_assets"][-1]
    sha = asset["sha256"]
    stamp = "2026-07-09T00:00:00Z"
    trial = dict(
        schema_version="0.1.0",
        trial_id="TRIAL-OLD",
        run_id="RUN-OLD",
        item_id="ITEM-FIXTURE-FART",
        track="direct_raw",
        iteration=0,
        status="completed",
        started_at=stamp,
        completed_at=stamp,
        attempts=1,
        attempt_log=[
            dict(attempt=1, started_at=stamp, duration_seconds=1, status="completed", error=None)
        ],
        response_id="RESP-OLD",
        usage={"input_audio_seconds": 1.8, "total_seconds": 1},
        provider_runtime={},
        sandbox_fingerprint="historical",
        input_lineage=[
            dict(
                asset_id=asset["asset_id"],
                source_sha256=sha,
                derivative_sha256=sha,
                staged_sha256=sha,
                staging_transform="byte_exact_anonymous_copy-v1",
                provider_request_sha256=sha,
                provider_request_transform={"tool": "identity", "arguments": []},
            )
        ],
    )
    response = dict(
        schema_version="0.1.0",
        response_id="RESP-OLD",
        trial_id="TRIAL-OLD",
        sealed_at=stamp,
        text="Original response\nwith whitespace.",
        sha256=digest(b"Original response\nwith whitespace."),
        parse_status="not_requested",
    )
    bundle["artifacts"].extend(
        [
            artifact("trials.jsonl", "trials", trial),
            artifact("responses.jsonl", "responses", response),
        ]
    )
    store = ImportStore(tmp_path, Reads())
    assert store.preview(canonical(bundle))["projection"]["missing_responses"] == 0
    trial["input_lineage"][0]["derivative_sha256"] = "0" * 64
    replace_artifact(bundle, "trials.jsonl", canonical(trial))
    with pytest.raises(HTTPException) as e:
        store.preview(canonical(bundle))
    assert e.value.status_code == 422
