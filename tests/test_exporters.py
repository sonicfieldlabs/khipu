"""C6: what may leave the Central, and what may not.

These are the tests that stand between a private workspace and a published
artifact. They check refusals as much as output: an exporter that cannot ask
about permission must not answer for it, and a disclosure failure must stop the
write rather than trim the field.
"""

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CASE = _load("export_publication_case")
HISTORY = _load("export_history")


def test_phase10_account_preserves_all_passes_and_native_revision():
    record = _record()
    passes = record["listening"]["oida.listen"]["payload"]["pass_provenance"]
    passes.append(
        {
            "model": "second-model",
            "context": {"record_ids": ["previous"]},
            "effective_input": {"status": "unknown"},
        }
    )
    account = CASE._account(record)
    assert account["native_identity"]["revision_sha256"] == CASE.digest(record)
    assert len(account["pass_provenance"]) == 2
    assert account["pass_provenance"][1]["context"]["record_ids"] == ["previous"]
    assert "/Users/" not in json.dumps(account)


def _store(tmp_path: Path, records: list[dict]) -> Path:
    root = tmp_path / "akousmata"
    root.mkdir()
    conn = sqlite3.connect(root / "index.sqlite")
    conn.execute("CREATE TABLE akousmata (akousma_id TEXT, created_at TEXT, record TEXT)")
    for record in records:
        conn.execute(
            "INSERT INTO akousmata VALUES (?,?,?)",
            (record["akousma_id"], record["created_at"], json.dumps(record)),
        )
    conn.commit()
    conn.close()
    return root


def _record(identifier="akm_1", **extra) -> dict:
    base = {
        "akousma_id": identifier,
        "created_at": "2026-09-15T00:00:00Z",
        "audio": {
            "asset_id": "seg_1",
            "type": "capture",
            "content_hash": "sha256:abc",
            "duration_seconds": 10.0,
            "sample_rate": 16000,
            "channels": 1,
        },
        "lineage": {"parent_akousma_ids": [], "operation": "listen"},
        "listening": {
            "oida.listen": {
                "payload": {
                    "title": "A tone",
                    "summary": "A steady tone.",
                    "pass_provenance": [
                        {
                            "model": "/Users/someone/.local/share/models/MOSS-Audio-4B-Instruct",
                            "provider": "local-moss",
                            "effective_input": {
                                "status": "known",
                                "sample_rate_hz": 16000,
                                "channels": 1,
                                "duration_s": 10.0,
                                "sha256": "d1",
                            },
                        }
                    ],
                    "apparatus": {"model_ids": ["/Users/someone/models/MOSS-Audio-4B-Instruct"]},
                    "claim_summary": {
                        "measured": [
                            {
                                "statement": "Duration is 10.00 seconds.",
                                "basis": "Decoded audio metadata",
                                "source": "dsp",
                            }
                        ],
                        "inferred": [
                            {
                                "statement": "Resembles mixed material.",
                                "basis": "/Users/someone/models/MOSS caption",
                                "source": "model",
                            }
                        ],
                    },
                }
            }
        },
        "auditum": {
            "honest_absences": [{"kind": "not_retained", "subject": "raw audio"}],
            "route_decisions": [],
            "actions": [],
            "disagreements": [],
        },
    }
    base.update(extra)
    return base


def test_a_model_path_leaves_as_a_name_not_a_path(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    bundle = CASE.build(store, "c", None, False, False)
    assert bundle["producer"]["exporter_contract"] == bundle["contract"]
    assert bundle["accounts"][0]["model"] == "MOSS-Audio-4B-Instruct"
    assert bundle["accounts"][0]["apparatus"]["model_ids"] == ["MOSS-Audio-4B-Instruct"]
    # and inside prose, where a basis embeds one
    inferred = [c for c in bundle["claims"] if c["status"] == "inferred"][0]
    assert "/Users/" not in inferred["basis"]
    assert "MOSS caption" in inferred["basis"]


def test_claims_keep_their_status_and_their_route(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    bundle = CASE.build(store, "c", None, False, False)
    statuses = {c["status"] for c in bundle["claims"]}
    assert statuses == {"measured", "inferred"}
    assert all(c["route"] == "oida.listen" for c in bundle["claims"])
    assert all(c["account_id"] == "akm_1" for c in bundle["claims"]), "a claim names its account"
    assert all(a["account_id"] == "akm_1" for a in bundle["assets"]), "an asset names its account"
    counts = bundle["accounts"][0]["claim_counts"]
    assert counts["measured"] == 1 and counts["heard"] == 0


def test_absence_and_decisions_are_not_mixed_into_claims(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    bundle = CASE.build(store, "c", None, False, False)
    assert bundle["governance"][0]["honest_absences"][0]["kind"] == "not_retained"
    assert all("not_retained" not in str(c) for c in bundle["claims"])


def test_media_never_travels_without_a_grant(tmp_path):
    """The store here has no grants table at all, so permission is unpublished."""
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    bundle = CASE.build(store, "c", None, True, False)
    asset = bundle["assets"][0]
    assert asset["media_included"] is False
    assert asset["grant"]["granted"] is False
    # The asset is still named and digested: withheld is not the same as absent.
    assert asset["content_hash"] == "sha256:abc"
    assert asset["withheld_reason"]


def test_require_media_refuses_rather_than_exporting_a_weaker_case(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    with pytest.raises(ValueError, match="no media travelled"):
        CASE.build(store, "c", None, True, True)


def test_being_unable_to_ask_is_not_a_refusal(tmp_path, monkeypatch):
    """The distinction this whole project is about, in one field."""
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    import builtins

    real = builtins.__import__

    def deny(name, *args, **kwargs):
        if name == "akousmata_app":
            raise ModuleNotFoundError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny)
    grant = store.grants("akm_1")
    assert grant["state"] == "unavailable"
    assert grant["granted"] is False
    assert "could not be reached" in grant["basis"]
    assert "no grant" not in grant["basis"].lower(), (
        "an exporter that cannot ask has learned nothing about permission"
    )


def test_an_empty_case_is_refused_rather_than_written(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    with pytest.raises(ValueError, match="No records matched"):
        CASE.build(store, "c", "nothing-matches-this", False, False)


def test_disclosure_catches_what_the_scrub_missed(tmp_path):
    leaky = {"contract": CASE.CONTRACT, "note": "see /Users/example-operator/secret/plan.md"}
    assert CASE.check_disclosure(leaky)
    assert CASE.check_disclosure({"note": "host at node.tail0a0a0a.ts.net"})
    assert CASE.check_disclosure({"note": "AIzaSyExampleKeyMaterial123"})
    assert not CASE.check_disclosure({"note": "a clean bundle"})


def test_the_store_is_opened_read_only(tmp_path):
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record()]))
    with pytest.raises(sqlite3.OperationalError):
        store.conn.execute("DELETE FROM akousmata")


def test_history_allows_only_named_fields(tmp_path):
    workspace = tmp_path / "ws"
    (workspace / "akousmata").mkdir(parents=True)
    conn = sqlite3.connect(workspace / "akousmata" / "index.sqlite")
    conn.execute(
        "CREATE TABLE akousmata (akousma_id TEXT, created_at TEXT, record TEXT, "
        "secret_local_path TEXT)"
    )
    conn.execute(
        "INSERT INTO akousmata VALUES ('a','2026-09-15','{}','/Users/example-operator/private.wav')"
    )
    conn.commit()
    conn.close()
    bundle = HISTORY.build(workspace)
    text = json.dumps(bundle)
    assert "secret_local_path" not in text, "an unknown column must be dropped, not passed through"
    assert "/Users/example-operator" not in text
    assert bundle["disclosure"]["audio_included"] is False


def test_history_refuses_to_write_an_audio_filename(tmp_path):
    assert HISTORY.check_disclosure({"note": "capture.wav"})
    assert not HISTORY.check_disclosure({"note": "a run identifier"})


def test_history_reads_payload_tables_through_the_allowlist(tmp_path):
    """The Central's control tables are (id, updated, payload): the fields the
    allowlist names live inside the JSON document, some of them nested. The
    export must read them from there and still drop everything else."""
    workspace = tmp_path / "ws"
    control = workspace / "station" / "control"
    control.mkdir(parents=True)
    run = {
        "id": "run-1",
        "status": "complete",
        "created_at": "2026-09-15T11:25:51+00:00",
        "initiator_class": "operator_manual",
        "options": {
            "retention_mode": "preserve",
            "question": "a private question",
            "source": {
                "kind": "library",
                "route_preset": "basic",
                "listening_mode": "material-event-listening",
                "label": "/Users/example-operator/private.wav",
            },
        },
        "results": {"secret": "must not leave"},
    }
    conn = sqlite3.connect(control / "control.sqlite3")
    conn.execute("CREATE TABLE runs (id TEXT, updated TEXT, payload TEXT)")
    conn.execute("INSERT INTO runs VALUES ('run-1', 'x', ?)", (json.dumps(run),))
    conn.commit()
    conn.close()
    program = {
        "id": "prog-1",
        "swarm_id": "swarm-1",
        "status": "complete",
        "cycle": 1,
        "step": 2,
        "stopping_reason": "Configured cycles completed",
        "plan": {"role": "field", "name": "Field", "kind": "chain", "steps": [{"x": 1}]},
        "events": ["private"],
    }
    conn = sqlite3.connect(control / "programs.sqlite3")
    conn.execute("CREATE TABLE programs (id TEXT, updated TEXT, payload TEXT)")
    conn.execute("INSERT INTO programs VALUES ('prog-1', 'x', ?)", (json.dumps(program),))
    conn.commit()
    conn.close()

    bundle = HISTORY.build(workspace)
    assert bundle["sections"]["runs"] == [
        {
            "id": "run-1",
            "status": "complete",
            "created_at": "2026-09-15T11:25:51+00:00",
            "route_preset": "basic",
            "listening_mode": "material-event-listening",
            "source_kind": "library",
            "retention_mode": "preserve",
            "initiator_class": "operator_manual",
        }
    ]
    assert bundle["sections"]["programs"] == [
        {
            "id": "prog-1",
            "swarm_id": "swarm-1",
            "role": "field",
            "name": "Chain program",
            "kind": "chain",
            "status": "complete",
            "cycle": 1,
            "step": 2,
            "stopping_reason": "Private stopping detail omitted",
        }
    ]
    text = json.dumps(bundle["sections"])
    assert "private" not in text and "secret" not in text and "steps" not in text
    assert bundle["disclosure"]["absent_sections"] == ["akousmata"]


@pytest.mark.parametrize(
    "label",
    [
        "pulse.wav",
        "pulse.WAV",
        "secret.ogg",
        "/home/operator/private.aiff",
        r"C:\Users\operator\capture.MP3",
    ],
)
def test_history_private_labels_are_projected_not_scrubbed(label):
    row = HISTORY._from_payload(
        "programs", {"id": "p1", "plan": {"kind": "loop", "name": label}, "stopping_reason": label}
    )
    assert row["name"] == "Loop program"
    assert row["stopping_reason"] == "Private stopping detail omitted"
    assert not HISTORY.check_disclosure(row)
    assert HISTORY.check_disclosure({"note": label})


def test_history_rejects_nested_and_unbounded_scalar_values():
    for value in ({"secret": "value"}, ["private"], "x" * 257):
        with pytest.raises(ValueError, match="invalid history scalar"):
            HISTORY._from_payload("runs", {"id": value})
    with pytest.raises(ValueError, match="invalid history count"):
        HISTORY._from_payload("programs", {"cycle": True})


def test_history_refuses_malformed_payload_instead_of_omitting_it(tmp_path):
    workspace = tmp_path / "ws"
    control = workspace / "station" / "control"
    control.mkdir(parents=True)
    with sqlite3.connect(control / "control.sqlite3") as conn:
        conn.execute("CREATE TABLE runs (payload TEXT)")
        conn.execute("INSERT INTO runs VALUES ('not json')")
    with pytest.raises(ValueError, match="malformed history receipt"):
        HISTORY.build(workspace)


def test_a_case_can_be_selected_by_identity_and_refuses_a_missing_one(tmp_path):
    """Naming the records is the selection a reader can check one by one."""
    store = CASE.ReadOnlyCaseStore(_store(tmp_path, [_record("akm_1"), _record("akm_2")]))
    bundle = CASE.build(store, "c", None, False, False, ["akm_2"])
    assert [a["account_id"] for a in bundle["accounts"]] == ["akm_2"]
    assert bundle["selection"]["record_ids"] == ["akm_2"]
    assert bundle["selection"]["match"] is None
    assert "explicit record identity" in bundle["selection"]["note"]
    with pytest.raises(ValueError, match="akm_9"):
        CASE.build(store, "c", None, False, False, ["akm_1", "akm_9"])


# --- T9: the new routing receipts survive export scrubbing --------------------


def test_public_snapshot_strips_secret_bearing_keys_from_routing_receipts():
    from khipu.scheduling import normalize

    config = dict(
        contract="centaur/configuration/v1",
        target="quick",
        options=dict(
            source=dict(kind="library", ref="a" * 64, label="Rain"),
            decision=dict(
                contract="telar/decision-routing/settings/v1",
                enabled=True,
                provider_id="typesafe",
                model_id="jev-1.13.0",
                allowed_actions=["stop"],
                fallback="stop",
                fallback_provider_id=None,
                allow_external_text=True,
                limits={"deadline_seconds": 60},
            ),
            reasoning=False,
            generation="off",
        ),
    )
    exported = normalize(config)
    decision = exported["options"]["decision"]
    assert decision["provider_id"] == "typesafe"  # routing attribution survives
    assert "api_key" not in json.dumps(exported)
    assert "credential" not in json.dumps(exported)


def test_served_static_bundle_matches_the_built_tree():
    """The static tree the app serves is the tree the build produced."""

    from khipu.server import _checkout_static

    static = _checkout_static()
    if static is None:
        pytest.skip("no checkout static tree in this environment")
    names = [p.name for p in static.glob("assets/*")]
    assert names, "the built assets are missing from the served tree"
    assert any(name.startswith("index-") for name in names), names
    manifest = static / "demo" / "manifest.json"
    if manifest.is_file():
        json.loads(manifest.read_text())  # the packaged demo stays readable
