"""Review workflow and source-authorized audio using generated fixtures only."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_eval_evaluations import annotate, campaign, evaluation, review, selected

from khipu.benchmark import catalog
from khipu.benchmark.api import build_router
from khipu.benchmark.evaluations import Evaluations
from khipu.benchmark.service import BenchmarkService
from khipu.playback import install_playback_gate

BASE = "/api/owner/benchmark"
HEADERS = {"Origin": "http://testserver"}


def client_for(c, root):
    app = FastAPI()
    install_playback_gate(app, "/api/owner")
    app.include_router(build_router({}, service=BenchmarkService(root, None), campaigns=c))
    return TestClient(app, client=("127.0.0.1", 1))


@pytest.mark.parametrize(
    "exercise", ["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
)
def test_audio_and_review_fields_for_each_exercise(tmp_path, exercise, monkeypatch):
    c, cid = campaign(tmp_path, {"exercises": [exercise], "conditions": ["native"]})
    e = Evaluations(c)
    selection = selected(c, cid, exercise)
    ref = annotate(e, selection)
    selection.reference_id = ref["id"]
    ev = evaluation(e, selection)
    before = e.store.path("evaluations", ev["id"]).read_bytes()
    client = client_for(c, tmp_path)
    task = client.get(f"{BASE}/evaluations/{ev['id']}/task").json()
    audio_url = f"{BASE}/audio/tasks/{ev['id']}?expected={task['sha256']}"
    assert client.get(audio_url).status_code == 403
    assert client.post("/api/owner/playback-session", headers=HEADERS).status_code == 200
    response = client.get(audio_url)
    spec = ev["body"]["spec"]
    assert response.status_code == 200
    assert response.content == catalog.subject_input(spec["item_id"], spec["clip_id"])["audio"]
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"] == 'inline; filename="eval-audition.wav"'
    assert cid not in str(response.headers) and spec["clip_id"] not in str(response.headers)
    assert client.get(audio_url.replace(task["sha256"], "0" * 64)).status_code == 409
    corpus = catalog.corpus()
    ref_url = (
        f"{BASE}/audio/references/{spec['item_id']}/{spec['clip_id']}?expected={corpus['sha256']}"
    )
    assert client.get(ref_url).content == response.content
    assert client.get(ref_url.replace(spec["clip_id"], "unknown-clip")).status_code == 409
    assert client.get(ref_url.replace(corpus["sha256"], "0" * 64)).status_code == 409
    assert client.get(audio_url, headers={"Origin": "https://foreign.example"}).status_code == 403
    client.delete("/api/owner/playback-session", headers=HEADERS)
    assert client.get(audio_url).status_code == 403

    # Submit every optional field supported by this rubric through the public request parser.
    a = review(e, ev["id"], value=4)
    payload = {
        k: a["body"][k] for k in ("evaluation_id", "task_sha256", "blind_attestation", "grades")
    }
    assertion = next(iter(task["rubric"]["criteria"]))
    payload.update(
        reviewer="second",
        idempotency_key="second",
        claims=[
            {
                "quote": "conformance",
                "kind": kind,
                "support": support,
                "reference_assertions": [] if support == "undetermined" else [assertion],
            }
            for kind, support in zip(
                [
                    "acoustic_description",
                    "source_hypothesis",
                    "evocation",
                    "measurement",
                    "unknown",
                ],
                ["supported", "contradicted", "undetermined", "supported", "undetermined"],
                strict=True,
            )
        ],
        penalties=[],
        prediction="target" if exercise == "fart" else "undetermined",
        refusal=exercise == "fart",
    )
    if task["rubric"]["penalty"]["maximum"]:
        payload["penalties"] = [
            dict(
                severity="minor",
                quote="test",
                rationale="Software test",
                reference_assertion=assertion,
            ),
            dict(
                severity="major",
                quote="output",
                rationale="Software test",
                reference_assertion=assertion,
            ),
        ]
    r = client.post(BASE + "/reviews", json=payload, headers=HEADERS)
    assert r.status_code == 200, r.text
    saved = client.get(f"{BASE}/reviews/{r.json()['id']}").json()["body"]
    assert saved["claims"] == payload["claims"] and saved["penalties"] == payload["penalties"]
    assert saved["result"]["penalty"] == (
        min(15, task["rubric"]["penalty"]["maximum"]) if payload["penalties"] else 0
    )
    parents = [a["id"], r.json()["id"]]
    adjudication = client.post(
        f"{BASE}/evaluations/{ev['id']}/adjudication-preview",
        json={"evaluation_id": ev["id"], "review_ids": parents},
        headers=HEADERS,
    )
    assert adjudication.status_code == 200
    assert adjudication.json()["adjudication_reviews"][1]["claims"] == payload["claims"]
    payload.update(
        reviewer="third",
        parents=parents,
        prior_score_exposure=True,
        adjudication="Resolved fixture difference",
        idempotency_key="third",
    )
    resolved = client.post(BASE + "/reviews", json=payload, headers=HEADERS)
    assert resolved.status_code == 200, resolved.text
    assert e.resolution(ev["id"], [resolved.json()["id"]])["status"] == "reviewed"
    assert e.store.path("evaluations", ev["id"]).read_bytes() == before

    # Corrupt/withdrawn packaged bytes must fail closed with a usable route error.
    client.post("/api/owner/playback-session", headers=HEADERS)
    with monkeypatch.context() as changed:

        def unavailable_corpus():
            raise ValueError("Private corrupt resource contents must not be echoed")

        changed.setattr(catalog, "corpus", unavailable_corpus)
        unavailable_audio = client.get(audio_url)
        assert unavailable_audio.status_code == 409
        assert "Private corrupt" not in unavailable_audio.text

    # Revoking the campaign invalidates both audition and individual result projections.
    c.store.path(cid, "events.jsonl").unlink()
    client.post("/api/owner/playback-session", headers=HEADERS)
    assert client.get(audio_url).status_code == 404
    missing_campaign = client.get(BASE + "/campaigns").json()
    assert missing_campaign["unavailable_details"][0]["id"] == cid
    unavailable = client.get(BASE + "/evaluations").json()
    assert unavailable["evaluations"] == [] and unavailable["unavailable"] == 1
    assert unavailable["unavailable_details"][0]["id"] == ev["id"]
    assert "missing" in unavailable["unavailable_details"][0]["reason"]
    assert "test conformance" not in json.dumps(unavailable)


def test_unavailable_store_rows_never_echo_private_contents_or_filenames(tmp_path):
    c, cid = campaign(tmp_path)
    e = Evaluations(c)
    ev = evaluation(e, selected(c, cid))
    e.store.path("evaluations", ev["id"]).write_text('{"secret": "do not echo"}')
    (e.store.path("evaluations") / "personal-name.json").write_text("private")
    result = client_for(c, tmp_path).get(BASE + "/evaluations").json()
    assert result["unavailable"] == 2 and len(result["unavailable_details"]) == 2
    assert {r["id"] for r in result["unavailable_details"]} == {None, ev["id"]}
    assert "do not echo" not in json.dumps(result) and "personal-name" not in json.dumps(result)
