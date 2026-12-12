from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import memory
from khipu.control import RunService


@pytest.mark.parametrize("original_hash", [None, "b" * 64])
def test_generated_review_binds_generated_window_and_digest(original_hash):
    from khipu.ecology import generated_review_source
    from khipu.listening import Selection

    source = Selection(
        kind="library",
        ref="a" * 64,
        label="Original",
        start_seconds=12,
        expected_source_sha256=original_hash,
        focus_question="Old source focus",
    )
    review = generated_review_source(
        lambda *args: {"sha256": "d" * 64, "duration": 2.0}, source, {"key": "c" * 64}, "parent", 10
    )
    assert review.ref == "c" * 64 and review.expected_source_sha256 == "d" * 64
    assert review.start_seconds == 0 and review.seconds == 2 and review.focus_question is None
    assert review.declared_lineage.parent_akousma_ids == ["parent"]
    with pytest.raises(ValueError):
        generated_review_source(
            lambda *args: {"sha256": "invalid", "duration": 2},
            source,
            {"key": "c" * 64},
            "parent",
            10,
        )


def test_host_retained_decision_copies_fail_closed(monkeypatch):
    from khipu import disclosure

    decision = {
        "contract": "oida/routing-decision/v1",
        "id": "decision",
        "prepared_context": {"secret": "CANARY"},
    }
    monkeypatch.setattr(
        disclosure, "owner_request", lambda *args, **kwargs: {"states": {"decision": False}}
    )
    for value in [
        {"snapshot": {"chains": [{"decisions": [decision]}]}},
        {"results": {"situated": {"decisions": [decision]}}},
    ]:
        with pytest.raises(HTTPException) as error:
            disclosure.ensure_routing_disclosure(value, {"oida": "http://127.0.0.1"})
        assert error.value.status_code == 423
    monkeypatch.setattr(
        disclosure, "owner_request", lambda *args, **kwargs: {"states": {"decision": True}}
    )
    disclosure.ensure_routing_disclosure({"decisions": [decision]}, {"oida": "http://127.0.0.1"})


def test_host_http_boundary_never_sends_withheld_snapshot_bytes(monkeypatch):
    from fastapi.routing import APIRoute

    from khipu import disclosure
    from khipu.server import create_app

    allowed = [True]
    monkeypatch.setattr(
        disclosure, "owner_request", lambda *args, **kwargs: {"states": {"decision": allowed[0]}}
    )
    app = create_app(owner_urls={"oida": "http://127.0.0.1:8865"})

    def snapshot():
        return {
            "snapshot": {
                "decisions": [
                    {
                        "contract": "oida/routing-decision/v1",
                        "id": "decision",
                        "decision": {"summary": "PRIVATE_SNAPSHOT_CANARY"},
                    }
                ]
            }
        }

    app.router.routes.insert(
        0, APIRoute("/api/owner/history/audit-fixture", snapshot, methods=["GET"])
    )
    client = TestClient(app)
    assert "PRIVATE_SNAPSHOT_CANARY" in client.get("/api/owner/history/audit-fixture").text
    allowed[0] = False
    response = client.get("/api/owner/history/audit-fixture")
    assert response.status_code == 423 and "PRIVATE_SNAPSHOT_CANARY" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_catalog_returns_partial_results_within_overall_deadline(monkeypatch):
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    from threading import Event
    from types import SimpleNamespace

    from khipu import federation

    budget = 0.04
    monkeypatch.setattr(federation, "CATALOG_DEADLINE_SECONDS", budget)
    # Keep the logical budget independent of CI thread-start/scheduling delays.
    # The real futures still wait for that budget and slow calls stay blocked
    # until the response has been inspected, so a blocking shutdown must fail.
    monkeypatch.setattr(federation, "time", SimpleNamespace(monotonic=lambda: 100.0))
    release = Event()
    slow_started = Event()
    waits, pools = [], []

    def owner(origins, owner, path, **kwargs):
        if path == "/listening/options":
            return {"models": [{"id": "fixture", "available": True}]}
        slow_started.set()
        assert release.wait(5), "The test did not release its blocked owner"
        return {}

    def pool_factory(**kwargs):
        pool = ThreadPoolExecutor(**kwargs)
        pools.append(pool)
        return pool

    def deadline_wait(futures, *, timeout):
        assert timeout == pytest.approx(budget)
        futures = tuple(futures)
        # Admit the ready response before testing the deadline. This wait is
        # fixture setup only; the slow calls cannot finish before release.
        done, _ = wait(futures, timeout=2, return_when=FIRST_COMPLETED)
        assert done, "The ready fixture did not start"
        waits.append(timeout)
        return wait(futures, timeout=timeout)

    monkeypatch.setattr(federation, "_safe_call", owner)
    monkeypatch.setattr(federation, "ThreadPoolExecutor", pool_factory)
    monkeypatch.setattr(federation, "wait", deadline_wait)
    with ThreadPoolExecutor(max_workers=1) as caller:
        result = caller.submit(federation.federated_catalog, {"oida": "fixture"})
        try:
            value = result.result(timeout=3)
            assert waits == [pytest.approx(budget)]
            assert slow_started.is_set() and not release.is_set()
            assert any(row["id"] == "fixture" for row in value["rows"])
            assert any("unavailable" in status for status in value["sources"].values())
        finally:
            release.set()
            for pool in pools:
                pool.shutdown(wait=True, cancel_futures=True)


def test_model_telemetry_uses_receipt_time_and_real_model_provenance():
    from khipu.model_telemetry import model_telemetry

    chains = [
        {
            "id": identifier,
            "decisions": [
                {
                    "id": identifier,
                    "status": "complete",
                    "provider_id": "local",
                    "proposal": {"actual_model": "actual"},
                    "completed_at": timestamp,
                }
            ],
            "decision_receipts": [
                {
                    "decision_id": identifier,
                    "action": "stop",
                    "execution_state": state,
                    "created_at": timestamp,
                }
            ],
        }
        for identifier, timestamp, state in [
            ("older", "2026-01-01", "admitted"),
            ("newer", "2026-02-01", "admitted"),
            ("refused", "2026-03-01", "refused"),
        ]
    ]
    value = model_telemetry(
        chains,
        [
            {
                "id": "run",
                "updated_at": "2026-04-01",
                "results": {
                    "pass_provenance": [
                        {
                            "contract": "oida/pass-provenance/v1",
                            "provider": "oida_moss",
                            "model": "actual-listener",
                        }
                    ],
                    "sounds": [{"key": "sound", "provider": "germ", "model": "actual-generator"}],
                },
            }
        ],
    )
    assert value["latest_admitted_decision"]["id"] == "newer"
    assert {row["role"] for row in value["model_activity"]} == {"decision", "listening", "sounding"}


def test_generation_recovery_preserves_unfinished_review(tmp_path):
    service = RunService(tmp_path, {}, lambda *args, **kwargs: None)
    service.save(
        {
            "id": "review-failed",
            "status": "failed",
            "stage": "generation_review",
            "options": {"review_generation": True},
            "steps": [],
            "error": "Review failed",
            "results": {"generation_jobs": [{"job_id": "generated", "status": "queued"}]},
        }
    )
    service.call = lambda owner, path: (
        {"status": "done", "job_id": "generated"}
        if path == "/jobs/generated"
        else {"items": [{"key": "c" * 64}]}
    )
    result = service.reconcile("review-failed")
    assert result["status"] == "needs_review"
    assert result["recovery_receipts"][0]["previous_error"] == "Review failed"
    assert result["results"]["generation_jobs"][0]["status"] == "queued"
    assert result["results"]["generation_outcomes"][0]["status"] == "done"


def test_memory_does_not_display_lookahead_after_policy_filtering(monkeypatch):
    cards = [{"akousma_id": "akm_" + str(i)} for i in range(5)]

    def owner(origin, path, **kwargs):
        if path.endswith("/visibility"):
            return {
                "states": {
                    row["akousma_id"]: "withheld" if i == 0 else "available"
                    for i, row in enumerate(cards)
                }
            }
        query = parse_qs(urlsplit(path).query)
        offset, limit = int(query["offset"][0]), int(query["limit"][0])
        return {"records": cards[offset : offset + limit]}

    monkeypatch.setattr(memory, "owner_request", owner)
    app = FastAPI()
    app.include_router(
        memory.build_router({"akousmata": "http://127.0.0.1:8866", "oida": "http://127.0.0.1:8865"})
    )
    client = TestClient(app)
    first = client.get("/api/owner/memory?limit=2&offset=0").json()
    second = client.get("/api/owner/memory?limit=2&offset=2").json()
    assert first["records"] == [cards[1]] and first["has_more"]
    assert second["records"] == cards[2:4]
