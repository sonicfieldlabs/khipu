"""Synthetic local jobs only. No login, CLI, network or real recordings."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from khipu.harness_runtime import Interrupted, Ledger, Limits, Refused, Request, Runtime, Usage
from khipu.harness_worker import IsolatedWorker
from khipu.run_contracts import RunOptions

TARGET = dict(
    harness_id="codex",
    transport="codex_app_server",
    role="listening",
    provider_id="openai",
    model_id="fixture",
    deployment_id="fixture",
)
GRANT = dict(kind="file", ref="synthetic", speech=True)
SOURCE = dict(
    kind="file",
    ref="synthetic",
    label="Fixture",
    allow_external_audio=True,
    external=GRANT,
    harness=TARGET,
)
BOUNDS = dict(
    billing="subscription", calls=3, concurrency=1, tokens=300, audio_ms=6000, deadline_seconds=10
)
MAC = pytest.mark.skipif(sys.platform != "darwin", reason="Darwin process sandbox")


def request(operation="job", **kwargs):
    return Request.model_validate(
        dict(
            operation=operation,
            target=TARGET,
            audio_ms=2000,
            tokens=100,
            includes_text=False,
            includes_memory=False,
            includes_speech=False,
            uses_web=False,
        )
        | kwargs
    )


def runtime(tmp_path, binary="/bin/cat", args=(), decode=lambda _, raw: (raw, dict(tokens=11))):
    value = Runtime(tmp_path, workers={"codex": IsolatedWorker(Path(binary), args, decode)})
    (value.root / "limits.json").write_text(json.dumps(dict(openai=BOUNDS)))
    return value


def test_no_registration_no_probe_no_store(tmp_path):
    value = Runtime(tmp_path)
    with pytest.raises(Refused, match="disabled"):
        value.execute(RunOptions(source=SOURCE), request(), b"input", stopped=lambda: False)
    assert not value.root.exists()
    with pytest.raises(ValueError, match="isolated"):
        Runtime(tmp_path, workers={"codex": lambda: None})


@pytest.mark.parametrize(
    "patch",
    [
        dict(includes_text=True),
        dict(includes_memory=True),
        dict(uses_web=True),
        dict(audio_ms=0),
        dict(target=TARGET | dict(model_id="changed")),
    ],
)
def test_grants_do_not_cover_extra_disclosures_or_drift(tmp_path, patch):
    value = runtime(tmp_path)
    with pytest.raises((HTTPException, ValueError)):
        value.execute(
            RunOptions(source=SOURCE), request(**patch), b"fixture", stopped=lambda: False
        )
    assert value.ledger.summary() == []


@pytest.mark.parametrize(
    "cap", [dict(calls=1), dict(tokens=100), dict(audio_ms=2000), dict(concurrency=1)]
)
def test_provider_limits_are_atomic_across_instances(tmp_path, cap):
    first, second = Ledger(tmp_path), Ledger(tmp_path)
    limits = Limits.model_validate(BOUNDS | dict(concurrency=2) | cap)
    with first.lease("job"):
        first.reserve(request(), limits)
        first.begin("job")
        second.recover()
        assert second.status("job") == "dispatching"
        with pytest.raises(Refused, match="limit"):
            second.reserve(request("other"), limits)
    recovered = Ledger(tmp_path)
    assert recovered.status("job") == "unknown_remote_outcome"
    assert recovered.summary()[0]["tokens"] == 100
    assert recovered.summary()[0]["cost_microusd"] is None
    with pytest.raises(Refused, match="replay"):
        second.reserve(request(), limits)
    with pytest.raises(ValueError, match="Subscription"):
        recovered.finish("job", Usage(cost_microusd=10), reconcile=True)
    recovered.finish("job", Usage(tokens=22), reconcile=True)
    assert first.status("job") == "reconciled"
    assert first.summary()[0]["tokens"] == 22
    with pytest.raises(Refused, match="replay"):
        first.reserve(request(), limits)


def test_unsubmitted_interrupt_and_late_completion(tmp_path):
    ledger = Ledger(tmp_path)
    cap = Limits(**BOUNDS)
    ledger.reserve(request(), cap)
    assert Ledger(tmp_path).status("job") == "cancelled"
    assert ledger.summary()[0]["calls"] == 0
    ledger.reserve(request("late"), cap)
    ledger.begin("late")
    assert ledger.cancel("late")
    assert ledger.finish("late", Usage(tokens=21)) == "discarded"
    assert ledger.summary()[0]["tokens"] == 21
    assert not ledger.cancel("late")


def test_cost_requires_metered_basis_and_unknown_usage_retains_bound(tmp_path):
    ledger = Ledger(tmp_path)
    with pytest.raises(ValidationError):
        Limits(**BOUNDS, cost_microusd=7)
    cap = Limits.model_validate(BOUNDS | dict(billing="metered", cost_microusd=7))
    with pytest.raises(Refused, match="cost bound"):
        ledger.reserve(request(), cap)
    ledger.reserve(request(cost_microusd=5), cap)
    ledger.begin("job")
    ledger.finish("job", Usage())
    assert ledger.summary()[0]["cost_microusd"] == 5
    with pytest.raises(Refused, match="cost_microusd"):
        ledger.reserve(request("two", cost_microusd=4), cap)


def test_no_unsafe_default_when_sandbox_or_policy_missing(tmp_path, monkeypatch):
    value = runtime(tmp_path)
    monkeypatch.setattr("khipu.harness_worker.sys.platform", "unsupported")
    with pytest.raises(Refused, match="sandbox"):
        value.execute(RunOptions(source=SOURCE), request(), b"fixture", stopped=lambda: False)
    assert value.ledger.status("job") == "cancelled"
    (value.root / "limits.json").unlink()
    with pytest.raises(Refused, match="operator limits"):
        value.execute(RunOptions(source=SOURCE), request("new"), b"fixture", stopped=lambda: False)
    assert value.ledger.status("new") is None


@MAC
def test_private_pipe_and_no_replay(tmp_path):
    value = runtime(tmp_path)
    opts = RunOptions(source=SOURCE)
    packet = b"fixture" * 50000
    assert value.execute(opts, request(), packet, stopped=lambda: False) == packet
    assert value.ledger.summary()[0]["tokens"] == 11
    assert all(b"fixturefixture" not in p.read_bytes() for p in value.root.iterdir())
    with pytest.raises(Refused, match="replay"):
        value.execute(opts, request(), packet, stopped=lambda: False)


@MAC
def test_worker_cannot_read_workspace_or_inherited_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVATE_TEST_CREDENTIAL", "never-forward")
    project = tmp_path / "project"
    project.mkdir()
    secret = project / "settings"
    secret.write_text("private fixture")
    opts = RunOptions(source=SOURCE)
    probe = tmp_path / "probe"
    subprocess.run(
        ["/usr/bin/clang", "-x", "c", "-", "-o", str(probe)],
        check=True,
        input=b"""
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(int argc, char** argv) {
    if (getchar() == EOF || getenv("PRIVATE_TEST_CREDENTIAL")) return 1;
    if (fopen(argv[1],"r") || fork() != -1) return 2;
    if (chdir(getenv("CODEX_HOME"))) return 3;
    puts(getenv("HOME"));
    return 0;
}
""",
    )
    value = runtime(tmp_path, probe, (str(secret),))
    result = value.execute(opts, request(), b"input", stopped=lambda: False)
    directory = Path(result.decode().strip())
    assert directory.name.startswith("khipu-worker-") and not directory.exists()


@MAC
def test_timeout_and_cancellation_never_replay(tmp_path, monkeypatch):
    value = runtime(tmp_path, "/bin/sleep", ("10",))
    opts = RunOptions(source=SOURCE)

    def stop_when_sent():
        return value.ledger.status("job") == "dispatching"

    with pytest.raises(Interrupted):
        value.execute(opts, request(), b"fixture", stopped=stop_when_sent)
    assert value.ledger.status("job") == "unknown_remote_outcome"
    with pytest.raises(Refused, match="replay"):
        value.execute(opts, request(), b"fixture", stopped=lambda: False)
    value.ledger.finish("job", Usage(tokens=2), reconcile=True)
    from types import SimpleNamespace

    clock = SimpleNamespace(monotonic=lambda: 0, time=lambda: 1)
    monkeypatch.setattr("khipu.harness_runtime.time", clock)
    monkeypatch.setattr("khipu.harness_worker.time", clock)

    def advance():
        if value.ledger.status("timeout") == "dispatching":
            clock.monotonic = lambda: 12
        return False

    with pytest.raises(Interrupted):
        value.execute(opts, request("timeout"), b"fixture", stopped=advance)
    assert value.ledger.status("timeout") == "unknown_remote_outcome"


def test_switching_billing_does_not_reset_provider_capacity(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.reserve(request(), Limits(**BOUNDS))
    ledger.begin("job")
    ledger.finish("job")
    cap = Limits.model_validate(BOUNDS | dict(billing="metered", cost_microusd=10))
    with pytest.raises(Refused, match="concurrency"):
        ledger.reserve(request("api", cost_microusd=5), cap)
    ledger.finish("job", Usage(tokens=19), reconcile=True)
    ledger.reserve(request("api", cost_microusd=5), cap)
    ledger.begin("api")
    ledger.finish("api", Usage())
    api, subscription = ledger.summary()
    assert api["reported_tokens"] is None and api["held_tokens"] == 100
    assert api["reported_cost_microusd"] is None and api["held_cost_microusd"] == 5
    assert subscription["reported_tokens"] == 19 and subscription["held_tokens"] == 0
    assert (
        subscription["reported_cost_microusd"] is None
        and subscription["held_cost_microusd"] is None
    )


@MAC
def test_separate_text_harnesses_do_not_need_or_inherit_audio(tmp_path):
    worker = IsolatedWorker(Path("/bin/cat"), (), lambda _, raw: (raw, dict(tokens=3)))
    value = Runtime(tmp_path, workers={"codex": worker, "antigravity": worker})
    (value.root / "limits.json").write_text(
        json.dumps(
            dict(
                openai=BOUNDS | dict(audio_ms=0, calls=1),
                google=BOUNDS | dict(audio_ms=0, calls=1),
            )
        )
    )
    reasoner = TARGET | dict(role="reasoning")
    decider = TARGET | dict(
        role="decision", harness_id="antigravity", provider_id="google", transport="antigravity_acp"
    )
    opts = RunOptions(
        source=dict(
            kind="file",
            ref="synthetic",
            label="Fixture",
            model_id="instruct",
            external=GRANT | dict(text=True),
        ),
        reasoning=True,
        reasoning_context="memory",
        provider_id="openai",
        model_id="fixture",
        reasoning_harness=reasoner,
        decision_harness=decider,
        decision=dict(
            enabled=True, provider_id="google", model_id="fixture", allow_external_text=True
        ),
    )
    for target in (reasoner, decider):
        req = request(target["role"], target=target, audio_ms=0, includes_text=True)
        with pytest.raises(HTTPException, match="memory"):
            value.execute(opts, req, b"private", stopped=lambda: False)
    assert value.ledger.summary() == []
    opts.source.external = opts.source.external.model_copy(update=dict(memory=True))
    for target in (reasoner, decider):
        req = request(
            target["role"], target=target, audio_ms=0, includes_text=True, includes_memory=True
        )
        assert value.execute(opts, req, b"account", stopped=lambda: False) == b"account"
    assert [(r["provider"], r["calls"], r["audio_ms"]) for r in value.ledger.summary()] == [
        ("google", 1, 0),
        ("openai", 1, 0),
    ]


def test_sender_exit_after_submission_is_never_a_retry(tmp_path):
    # A real process exits without running context manager cleanup or a finally block.
    script = """
import os, sys
from pathlib import Path
from khipu.harness_runtime import Request, Limits, Ledger
ledger=Ledger(Path(sys.argv[1]))
with ledger.lease("job"):
    ledger.reserve(Request.model_validate_json(sys.argv[2]), Limits.model_validate_json(sys.argv[3]))
    ledger.begin("job")
    os._exit(0)
"""
    subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(tmp_path),
            request().model_dump_json(),
            Limits(**BOUNDS).model_dump_json(),
        ],
        check=True,
    )
    ledger = Ledger(tmp_path)
    assert ledger.status("job") == "unknown_remote_outcome"
    with pytest.raises(Refused, match="replay"):
        ledger.reserve(request(), Limits(**BOUNDS))
