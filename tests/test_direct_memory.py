"""Direct listeners retain qualitative accounts only on a local operator's request."""

import hashlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from akouo_contract.agent_report import agent_report_errors
from akousma import AkousmataStore, validation_errors
from akousma.listening_context import listening_context_errors
from akousma.retained_policy import blocks_untyped_prose, retained_covenant
from akousmata_app.records import card, list_records
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_antigravity_harness import body as google_body
from test_antigravity_harness import station as google_station  # noqa: F401
from test_codex_harness import body as openai_body
from test_codex_harness import sound
from test_codex_harness import station as openai_station  # noqa: F401

from khipu import direct_memory as dm
from khipu import evidence, history, memory, observatory
from khipu.accounts import listening_accounts
from khipu.compatibility import workspace_headers
from khipu.server import create_app

BASE = "/api/owner/"
LISTEN = BASE + "harnesses/"
ORIGINS = {"oida": "http://127.0.0.1:19991", "akousmata": "http://127.0.0.1:19992"}
COVENANT = dict(id="bounded", sha256="b" * 64)


@pytest.fixture(params=["openai_station", "google_station"])
def host(request, monkeypatch):
    s = request.getfixturevalue(request.param)
    ctx = s.ctx
    path = ctx.paths["akousmata"]
    monkeypatch.setenv("AKOUSMATA_PATH", str(path))
    state = SimpleNamespace(
        policies=[], deny=False, offline=False, bad_digest=False, change_on=0, refuse_on=0
    )

    def ask(origin, path_, **kwargs):
        url = urlsplit(path_)
        params = parse_qs(url.query)
        if url.path == "/policy/external-file-memory":
            assert not kwargs.get("data") and set(params) == {"audio_ms"}
            ms = int(params["audio_ms"][0])
            state.policies.append(ms)
            if state.deny or len(state.policies) == state.refuse_on:
                raise HTTPException(423, "Current policy refuses retention")
            return dict(
                contract="oida/external-file-memory/v1",
                audio_ms=ms,
                allowed=True,
                covenant=COVENANT if len(state.policies) != state.change_on else None,
            )
        with AkousmataStore(path) as store:
            if url.path == "/api/records":
                items = list_records(
                    store,
                    app=params["app_filter"][0],
                    has_auditum=True,
                    text=params.get("text", [None])[0],
                    limit=int(params["limit"][0]),
                    offset=int(params.get("offset", [0])[0]),
                    oldest_first=params.get("oldest_first", ["false"])[0] == "true",
                )
                return {"records": [card(r) for r in items]}
            if url.path.startswith("/api/records/"):
                return dict(record=store.get(url.path.split("/")[-1]))
            assert url.path.startswith(dm.ARCHIVE), url.path
            if state.offline:
                raise HTTPException(503, "Archive unavailable")

            def view(rid):
                record = store.get(rid)
                if not record:
                    return dict(state="forgotten" if store.forgotten(rid) else "unavailable")
                if state.deny or blocks_untyped_prose(retained_covenant(record)):
                    return dict(state="withheld")
                return dict(
                    state="available",
                    record_sha256="0" * 64 if state.bad_digest else dm.digest(record),
                )

            key = url.path.split("/")[-1]
            if key in {"visibility", "digests"}:
                views = {rid: view(rid) for rid in json.loads(kwargs["data"])["ids"]}
                return dict(
                    contract="oida/archive-digests/v1",
                    views=views,
                    states={k: v["state"] for k, v in views.items()},
                )
            info = view(key)
            return dict(view=info, record=store.get(key) if info["state"] == "available" else None)

    for module in (dm, evidence, memory, history, observatory):
        monkeypatch.setattr(module, "owner_request", ask)

    def client():
        app = create_app(owner_urls=ORIGINS, workspace_registry=s.registry, workspace_context=ctx)
        return TestClient(
            app,
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 5599),
            headers=workspace_headers(ctx.id, ctx.generation),
        )

    c = client()
    name = s.target["harness_id"]
    payload = (openai_body if name == "codex" else google_body)(
        s.target,
        sound() + b"private tag",
        remember=True,
        operation="matched",
        focus_question="Unretained focus",
    )
    payload["external"]["text"] = True
    endpoint = LISTEN + name + "/listen"
    job = LISTEN + "jobs/matched"
    return SimpleNamespace(**locals())


def submit(host):
    r = host.c.post(host.endpoint, json=host.payload)
    assert r.status_code == 200, r.text[:500]
    return r.json()


def test_explicit_remember_recovers_one_record_without_a_worker(host):
    h = host
    result = submit(h)
    assert h.state.policies == [2000] * 3
    rid = result["record_id"]
    assert rid == dm.identifier(h.ctx.id, "matched")
    assert h.c.post(h.endpoint, json=h.payload).status_code == 409
    h.s.config.unlink()
    c = h.client()
    assert c.get(h.job).json()["record_id"] == rid
    with AkousmataStore(h.path) as store:
        [record] = store.query()
        assert not validation_errors(record)
        assert not listening_context_errors(
            record["extensions"]["earworm_listening_context"], record
        )
        assert "audio" not in record and record["provenance"]["originating_app"] == "khipu"
        assert record["covenant"] == COVENANT
        assert record["auditum"]["honest_absences"][0]["subject"] == "raw audio"
        assert record["auditum"]["listenings"][0]["listener_id"] == result["report"]["listener_id"]
        assert record["listening"][dm.REPORT]["payload"] == result["report"]
        assert not agent_report_errors(result["report"])
        proof = record["listening"][dm.PASS]["payload"]
        assert proof["requested"] == h.s.target
        assert (
            proof["audio"]["source_sha256"] == hashlib.sha256(sound() + b"private tag").hexdigest()
        )
        assert proof["audio"]["submitted_sha256"] == hashlib.sha256(sound()).hexdigest()
        assert (
            proof["context"]["focus_question_sha256"]
            == hashlib.sha256(b"Unretained focus").hexdigest()
        )
        assert proof["source_interval_samples"] == [0, 16000]
        assert proof["usage"] == result["receipt"]["usage"]
        assert all(
            v not in json.dumps(record)
            for v in (
                "Unretained focus",
                "private tag",
                "thread_id",
                "session_id",
                h.payload["wav_base64"],
            )
        )
        assert not list((h.path / "objects").rglob("*.wav"))
        assert (
            result["report"]["features"][0]["claim"]["statement"].encode()
            not in (h.s.folder / "usage.sqlite3").read_bytes()
        )
        proof["audio"]["frames"] = 1
        with pytest.raises(ValueError, match="existing listening account"):
            store.put(record)
    detail = c.get(BASE + "memory/" + rid).json()
    assert detail["record_sha256"] == dm.digest(detail["record"])
    assert detail["accounts"][0]["harness_id"] == h.name
    stack = c.get(BASE + "memory/" + rid + "/stack").json()
    assert stack["accounts"] == detail["accounts"]
    assert stack["accounts"][0]["claims"][0]["category"] == "interpreted"
    assert stack["accounts"][0]["limitations"] == result["report"]["limitations"]
    assert stack["quantitative"] == []
    assert stack["layers"][0]["context_policy"] == "independent"
    assert c.get(BASE + "memory/" + rid, headers={"x-khipu-agent": "test"}).status_code == 403


@pytest.mark.parametrize(
    "condition", ["restricted", "forgotten", "covenant", "offline", "different"]
)
def test_all_projections_fail_closed_after_restart(host, condition):
    h = host
    result = submit(h)
    rid = result["record_id"]
    statement = result["report"]["features"][0]["claim"]["statement"]
    c = h.client()
    mem = BASE + "memory/"
    snapshot = c.post(BASE + "history")
    assert snapshot.status_code == 200, snapshot.text[:400]
    snapshot = snapshot.json()
    assert snapshot["chains"][0]["record"]["akousma_id"] == rid
    assert (
        statement.encode()
        not in (h.ctx.paths["station_history"] / "snapshots.sqlite3").read_bytes()
    )
    paths = [
        BASE + "history/" + snapshot["id"],
        BASE + "observatory",
        BASE + "memory",
        BASE + "monitoring/state",
        h.job,
    ]
    for path in paths:
        response = c.get(path)
        assert response.status_code == 200 and rid in response.text, (path, response.text[:300])
        assert h.name in response.text
    activity = c.get(BASE + "monitoring/state").json()["model_activity"][0]
    assert (
        activity["provider"] == h.s.target["provider_id"]
        and activity["model"] == h.s.target["model_id"]
    )
    assert activity["usage"]["total_tokens"] == result["receipt"]["usage"]["totalTokens"]
    assert statement not in json.dumps(activity)
    if condition in {"restricted", "forgotten"}:
        with AkousmataStore(h.path) as store:
            if condition == "forgotten":
                store.forget_with_receipt(rid)
            else:
                record = store.get(rid)
                record["provenance"]["consent_status"] = "restricted"
                store.put(record)
    else:
        setattr(
            h.state,
            {"covenant": "deny", "offline": "offline", "different": "bad_digest"}[condition],
            True,
        )
    for path in paths:
        response = c.get(path)
        assert statement not in response.text and rid not in response.text, path
    assert c.get(mem + rid).status_code in {404, 423, 503}
    assert statement not in c.get(mem + rid + "/stack").text
    assert c.get(BASE + "evidence/" + rid).status_code in {404, 423, 503}
    for endpoint in ("records/", "relations/"):
        path = BASE + "research/local/" + endpoint + rid
        assert c.get(path, headers={"x-khipu-agent": "reader"}).status_code == 403
        assert c.get(path).status_code in {423, 503}
    assert c.post(mem + "export", json=dict(record_ids=[rid])).status_code in {423, 503}
    assert c.post(h.endpoint, json=h.payload).status_code in {409, 423}
    with AkousmataStore(h.path) as store:
        assert len(store.query()) == int(condition != "forgotten")


@pytest.mark.parametrize("index", [1, 2, 3])
def test_change_in_policy_before_or_after_submission(host, index):
    h = host
    h.state.refuse_on = index
    r = h.c.post(h.endpoint, json=h.payload)
    assert r.status_code in {409, 423}
    job = h.c.get(h.job)
    if index == 1:
        assert job.status_code == 404
    elif index == 2:
        assert job.json()["status"] == "cancelled"
    else:
        assert job.json()["status"] == "complete" and job.json()["record_id"] is None
        assert job.json()["receipt"]["usage"]["totalTokens"] > 0
        assert h.c.post(h.endpoint, json=h.payload).status_code == 409
    with AkousmataStore(h.path) as store:
        assert store.query() == []


def test_changed_covenant_is_not_the_original_permission(host):
    host.state.change_on = 3
    assert host.c.post(host.endpoint, json=host.payload).status_code == 409
    with AkousmataStore(host.path) as store:
        assert store.query() == []


def test_storage_failure_does_not_release_provider_charge(host, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("sensitive path")

    monkeypatch.setattr(AkousmataStore, "put", fail)
    r = host.c.post(host.endpoint, json=host.payload)
    assert r.status_code == 409 and "sensitive" not in r.text
    assert host.c.get(host.job).json()["status"] == "complete"
    assert host.c.post(host.endpoint, json=host.payload).status_code == 409


def test_remember_is_neither_automatic_nor_a_permission_to_send_memory(host):
    host.payload.pop("remember")
    result = submit(host)
    assert "record_id" not in result and host.state.policies == []
    assert host.c.get(host.job).json() == dict(receipt=result["receipt"], status="complete")
    with AkousmataStore(host.path) as store:
        assert store.query() == []


@pytest.mark.parametrize("oldest", [False, True])
def test_combined_page_offsets_and_equal_timestamps(oldest):
    for mask in range(256):
        rows = [
            dict(
                created_at=str(i // 3),
                akousma_id=str(i),
                app="oida" if mask & (1 << i) else "khipu",
            )
            for i in range(8)
        ]
        if not oldest:
            rows.reverse()

        def fetch(app, offset, limit, rows=rows):
            return [r for r in rows if r["app"] == app][offset : offset + limit]

        for offset in range(11):
            assert dm.combined_page(fetch, offset, 3, oldest) == rows[offset : offset + 3]


def test_common_account_keeps_all_owner_invocations_and_categories():
    record = dict(
        akousma_id="legacy",
        provenance=dict(originating_app="oida"),
        auditum=dict(
            listenings=[
                dict(listener_id="oida", listener_type="agent", report_namespace="oida.listen")
            ]
        ),
        listening={
            "oida.listen": dict(
                payload=dict(
                    pass_provenance=[
                        dict(contract="oida/pass-provenance/v1", provider="local", model="one"),
                        dict(actual_audio_model=dict(provider_id="other", model_id="two")),
                    ],
                    claim_summary=dict(measured=["level"], inferred=[dict(statement="a voice")]),
                )
            )
        },
    )
    [account] = listening_accounts(record)
    assert [i["actual"]["model_id"] for i in account["invocations"]] == ["one", "two"]
    assert [c["category"] for c in account["claims"]] == ["measured", "inferred"]


def test_revoke_between_record_and_delivery(host, monkeypatch):
    rid = submit(host)["record_id"]

    def revoke(*args, **kwargs):
        data = host.ask(*args, **kwargs)
        host.state.deny = True
        return data

    monkeypatch.setattr(memory, "owner_request", revoke)
    assert host.c.get(BASE + "memory/" + rid).status_code == 423


def test_withheld_row_does_not_pull_next_page_forward(host):
    rid = submit(host)["record_id"]
    with AkousmataStore(host.path) as store:
        record = store.get(rid)
        record["akousma_id"] = dm.identifier(host.ctx.id, "older")
        record["created_at"] = "2020-01-01T00:00:00.000Z"
        store.put(record)
        newer = store.get(rid)
        newer["provenance"]["consent_status"] = "restricted"
        store.put(newer)
    page = host.c.get(BASE + "memory?limit=1").json()
    assert not page["records"] and page["has_more"]
    page = host.c.get(BASE + "memory?limit=1&offset=1").json()
    assert not page["has_more"] and page["records"][0]["akousma_id"] == record["akousma_id"]
