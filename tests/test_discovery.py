import copy
import hashlib
import json
import socket
import threading
import time
from types import SimpleNamespace

import pytest
from conftest import serves_by_memory
from fastapi.testclient import TestClient

from khipu import discovery_fetch, discovery_sources
from khipu.discovery import DiscoveryOptions, DiscoveryService
from khipu.discovery_fetch import PublicFetcher, Retrieved, public_url
from khipu.discovery_sources import candidate, inspect_link
from khipu.server import create_app


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/a",
        "https://100.100.2.3/a",
        "http://127.0.0.1:5188/",
        "http://[::1]/",
        "https://x.ts.net/a",
        "file:///tmp/a",
        "http://user:pw@example.org/",
        "https://foo.local/a",
        "https://example.org/\na",
        "http://169.254.169.254/latest",
    ],
)
def test_nonpublic_links_rejected(url):
    with pytest.raises(ValueError):
        public_url(url)


pytestmark = pytest.mark.usefixtures("station_transport_store")


def test_dns_pinned_and_redirect_revalidated(monkeypatch):
    visited = []
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))]
    )

    class Connection:
        def __init__(self, *args, **kw):
            pass

        def request(self, method, path, **kw):
            visited.append(path)

        def getresponse(self):
            return SimpleNamespace(status=302, getheader=lambda k: "http://127.0.0.1/secret")

        def close(self):
            pass

    monkeypatch.setattr(discovery_fetch.http.client, "HTTPSConnection", Connection)
    with pytest.raises(ValueError):
        PublicFetcher().get("https://example.org/")
    assert visited == ["/"]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.1", 443))])
    with pytest.raises(ValueError, match="outside"):
        PublicFetcher().get("https://example.org/")


def test_public_stream_ports_and_html_scope():
    assert public_url("https://locus.creacast.com:9443/a.mp3").endswith(":9443/a.mp3")
    page = b'<title>Sound collection</title><audio src="/bird.mp3"></audio><audio src="http://127.0.0.1/a.wav"></audio><a href="/sounds/field">Field recordings</a><a href="/login">Login</a>'
    fetcher = SimpleNamespace(
        get=lambda *a, **kw: Retrieved("https://example.org/", "text/html", page)
    )
    rows, links = inspect_link(fetcher, "https://example.org/", threading.Event())
    assert [r["audio_url"] for r in rows] == ["https://example.org/bird.mp3"]
    assert links == [{"url": "https://example.org/sounds/field", "title": "Field recordings"}]


@pytest.fixture
def harness(tmp_path):
    record = {
        "akousma_id": "ak_test",
        "auditum": {"contract": "test"},
        "summary": "Wetland birds",
        "tags": ["wetland"],
    }
    original = copy.deepcopy(record)
    calls, listenings = [], []
    library = [
        {
            "key": hashlib.sha256(str(n).encode()).hexdigest(),
            "sound_id": str(n),
            "title": f"Wetland sound {n}",
        }
        for n in range(10)
    ]

    @serves_by_memory
    def call(owner, path, data=None, **kw):
        calls.append((owner, path, data))
        if path.startswith("/api/records?"):
            return {"records": [{"akousma_id": "ak_test", "tags": ["wetland"]}]}
        if path.startswith("/api/records/"):
            return {"record": record}
        if path == "/workspace/library":
            return {"items": copy.deepcopy(library)}
        if path == "/reasoning/workspace/options":
            return {"providers": [{"id": "ollama", "locality": "local"}]}
        if path == "/listening/options":
            return {"models": [{"id": "instruct", "available": True}]}
        if path.endswith("/plan"):
            return {
                "queries": ["new habitat"],
                "reason": "Follow listening",
                "provider_id": "ollama",
                "model_id": "test-model",
            }
        raise AssertionError(path)

    def listen(req):
        listenings.append(req)
        return {
            "result": {
                "akousma_id": f"ak_new{len(listenings)}",
                "listening_event": {
                    "id": f"event{len(listenings)}",
                    "aggregate": {"short_summary": "Crickets around a pond"},
                },
            },
            "selection": {"model_id": req.model_id},
        }

    service = DiscoveryService(tmp_path, {}, listen)
    service.call = call
    return service, record, original, calls, listenings


def finish(service):
    service.thread.join(3)
    assert not service.thread.is_alive()
    return service.get(service.active["id"])


def test_metadata_default_no_audio_and_no_writes(harness):
    service, record, original, calls, listenings = harness
    assert not DiscoveryOptions().auto_listen
    service.start(DiscoveryOptions(web=False, count=2))
    run = finish(service)
    assert run["status"] == "complete" and len(run["candidates"]) >= 2
    assert run["completed"] == 0 and not listenings
    assert record == original
    assert run["seeds"][0]["record_id"] == "ak_test"
    assert all(owner in {"germ", "akousmata"} for owner, _, _ in calls)
    assert all(data is None for _, _, data in calls)


def test_auto_count_new_records_and_recursive_audio_context(harness):
    service, record, original, calls, listenings = harness
    service.start(DiscoveryOptions(web=False, count=2, auto_listen=True))
    run = finish(service)
    assert run["status"] == "complete", run["history"]
    assert run["completed"] == 2 == len(listenings)
    assert record == original
    assert all(req.kind == "library" and req.model_id == "instruct" for req in listenings)
    assert len({r["listening"]["record_id"] for r in run["candidates"] if r.get("listening")}) == 2
    assert any("Crickets" in q for q in run["seen_queries"])
    assert service.get(run["id"])["completed"] == 2


def test_context_toggles_omit_memory_and_heard_evidence(harness):
    service, _, _, calls, _ = harness
    service.start(
        DiscoveryOptions(
            web=False,
            count=2,
            auto_listen=True,
            memory=False,
            sound=False,
            provider_id="ollama",
            model_id="test-model",
        )
    )
    run = finish(service)
    assert not run["seeds"]
    assert not any(owner == "akousmata" for owner, _, _ in calls)
    for _, path, data in calls:
        if path.endswith("/plan"):
            ctx = json.loads(data["context"])
            assert ctx["memories"] == [] and ctx["heard"] == []


def test_pause_resume_stop_checkpoints(harness):
    service, _, _, _, listenings = harness
    entered, release = threading.Event(), threading.Event()
    original_search = service.search

    def search(run, query):
        entered.set()
        release.wait(2)
        original_search(run, query)

    service.search = search
    run = service.start(DiscoveryOptions(web=False, auto_listen=True, count=4))
    assert entered.wait(2)
    service.control(run["id"], "pause")
    release.set()
    deadline = time.monotonic() + 2
    while service.get(run["id"])["status"] != "paused" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.get(run["id"])["status"] == "paused" and not listenings
    service.control(run["id"], "stop")
    assert finish(service)["status"] == "stopped"
    assert not listenings


def test_ambiguous_listen_never_retried(harness):
    service, _, _, _, _ = harness

    def broken(req):
        raise TimeoutError("Owner response was lost")

    service.listen = broken
    service.start(DiscoveryOptions(web=False, auto_listen=True, count=3))
    run = finish(service)
    assert run["status"] == "failed"
    row = next(c for c in run["candidates"] if c["state"] == "needs_review")
    with pytest.raises(Exception, match="Check Memory"):
        service.candidate_action(run["id"], row["id"], "listen")


def test_discard_restore_and_library_import_idempotent(harness):
    service, _, _, _, listenings = harness
    service.start(DiscoveryOptions(web=False, count=1))
    run = finish(service)
    row = run["candidates"][0]
    assert (
        service.candidate_action(run["id"], row["id"], "discard")["candidates"][0]["state"]
        == "discarded"
    )
    service.candidate_action(run["id"], row["id"], "restore")
    service.candidate_action(run["id"], row["id"], "listen")
    service.candidate_action(run["id"], row["id"], "listen")
    assert len(listenings) == 1


def test_restricted_seed_not_used(harness):
    service, record, _, _, _ = harness
    record["covenant"] = {"withheld": ["description"]}
    service.start(DiscoveryOptions(web=False, count=1))
    assert finish(service)["seeds"] == []


def test_routes_private_bounded_and_same_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("LISTENINGSTACK_DISCOVERY_PATH", str(tmp_path))
    assert TestClient(create_app()).get("/api/owner/discovery/state").status_code == 404
    with TestClient(create_app(owner_urls={"oida": "http://127.0.0.1:5191"})) as client:
        assert (
            client.post(
                "/api/owner/discovery/start",
                json={},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert client.post("/api/owner/discovery/start", json={"count": 21}).status_code == 422
        assert (
            client.post(
                "/api/owner/discovery/start", json={"streams": ["http://127.0.0.1/a"]}
            ).status_code
            == 422
        )
        assert client.post("/api/owner/discovery/stop", json={"run_id": []}).status_code == 422
        assert client.post("/api/owner/discovery/start", content=b"x" * 20001).status_code == 413
        assert client.get("/api/owner/discovery/state").json()["runs"] == []


def test_catalog_failure_does_not_hide_other_sources(harness, monkeypatch):
    service, _, _, _, _ = harness

    def broken(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(discovery_sources, "archive_search", broken)
    monkeypatch.setattr(
        discovery_sources,
        "commons_search",
        lambda *a: [
            candidate(
                title="Bird",
                page_url="https://example.org/bird",
                audio_url="https://example.org/bird.wav",
                provider="Commons",
            )
        ],
    )
    service.start(DiscoveryOptions(memory=False, count=1))
    run = finish(service)
    assert run["status"] == "complete" and len(run["candidates"]) == 1
    assert any("unavailable" in h["message"] for h in run["history"])


def test_rate_limited_host_is_not_retried_for_other_candidates(harness):
    from khipu.discovery_fetch import SourceHTTPError

    service, _, _, _, _ = harness
    service.start(DiscoveryOptions(web=False, memory=False, count=2))
    run = finish(service)
    run["candidates"] = [
        candidate(
            title=f"Sound {i}",
            page_url="https://example.org/",
            audio_url=f"https://example.org/{i}.wav",
            provider="Test",
        )
        | {"id": str(i), "state": "found", "query": "test"}
        for i in range(2)
    ]
    called = []

    def reject(url, **kw):
        called.append(url)
        raise SourceHTTPError(429, url)

    service.fetcher = SimpleNamespace(get=reject)
    with pytest.raises(SourceHTTPError):
        service.import_sound(run, run["candidates"][0])
    with pytest.raises(ValueError, match="rate limited"):
        service.import_sound(run, run["candidates"][1])
    assert len(called) == 1 and run["candidates"][1]["state"] == "deferred"


def test_metadata_mode_respects_requested_sound_count(harness):
    service, _, _, _, _ = harness
    service.start(DiscoveryOptions(web=False, count=2))
    run = finish(service)
    assert sum(bool(c.get("audio_url") or c.get("library_key")) for c in run["candidates"]) == 2


def test_discovery_window_and_aperture_reach_each_listening(harness):
    from khipu.windows import WindowMode

    service, _, _, _, heard = harness
    service.start(
        DiscoveryOptions(
            web=False,
            count=2,
            auto_listen=True,
            aperture={"mode": "beyond"},
            window=WindowMode(mode="range", minimum=11, maximum=17, seed=3),
        )
    )
    run = finish(service)
    assert run["status"] == "complete", run
    assert len(heard) == 2
    assert all(s.aperture.mode == "beyond" and 11 <= s.seconds <= 17 for s in heard)
    windows = [r["window"]["seconds"] for r in run["candidates"] if r.get("window")]
    assert windows == [s.seconds for s in heard]
