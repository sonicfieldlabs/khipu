import hashlib
import json
import threading

import pytest

from khipu.owners import checked_origin
from khipu.remote_transfer import Artifact, Peer, transfer


class Fixture:
    def __init__(self, peer, snapshot, data):
        self.peer, self.snapshot, self.data = peer, snapshot, data
        self.calls = []

    def read(self, path, limit, cancel):
        self.calls.append(path)
        if cancel.is_set():
            raise InterruptedError
        return json.dumps(self.snapshot).encode() if path.endswith("snapshot") else self.data


def values():
    data = b"Generated private fixture; no real source"
    artifact = Artifact(
        sha256=hashlib.sha256(data).hexdigest(),
        bytes=len(data),
        permission_ref="fixture:copy",
        audience="private-local-copy",
    )
    peer = Peer(
        origin="https://fixture.example",
        producer_id="fixture:owner",
        workspace_id="fixture:workspace",
        generation=1,
        grants=[artifact],
    )
    snapshot = dict(
        contract="khipu/remote-transfer/v1",
        producer_id=peer.producer_id,
        workspace_id=peer.workspace_id,
        generation=1,
        sequence=1,
        expires_at=1030.0,
        artifacts=[artifact.model_dump()],
    )
    return peer, snapshot, data


def test_verified_transfer_replay_and_resume(tmp_path):
    peer, snapshot, data = values()
    fixture = Fixture(peer, snapshot, b"bad")
    with pytest.raises(ValueError, match="bytes"):
        transfer(peer, fixture, tmp_path, threading.Event(), now=1000)
    assert not list(tmp_path.glob("[a-f0-9]" * 64))
    fixture.data = data
    receipt = transfer(peer, fixture, tmp_path, threading.Event(), now=1000)
    assert receipt["replay"] and not receipt["execution_authority"]
    assert (tmp_path / peer.grants[0].sha256).read_bytes() == data
    assert (tmp_path / "transfers.sqlite3").stat().st_mode & 0o077 == 0
    fixture.calls.clear()
    assert transfer(peer, fixture, tmp_path, threading.Event(), now=1000)["state"] == "complete"
    assert fixture.calls == ["/bridge/v1/snapshot"]


@pytest.mark.parametrize(
    "change",
    [
        dict(producer_id="other"),
        dict(generation=2),
        dict(expires_at=999.0),
        dict(expires_at=1200.0),
        dict(artifacts=[]),
        dict(secret="x"),
    ],
)
def test_identity_expiry_and_equivocation(tmp_path, change):
    peer, snapshot, data = values()
    fixture = Fixture(peer, snapshot, data)
    transfer(peer, fixture, tmp_path, threading.Event(), now=1000)
    fixture.snapshot = {**snapshot, **change}
    with pytest.raises(ValueError):
        transfer(peer, fixture, tmp_path, threading.Event(), now=1000)


def test_cancel_wrong_grant_symlink_and_loopback_preservation(tmp_path):
    peer, snapshot, data = values()
    fixture = Fixture(peer, snapshot, data)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        transfer(peer, fixture, tmp_path, cancel, now=1000)
    snapshot["artifacts"][0]["permission_ref"] = "other"
    with pytest.raises(ValueError, match="grant"):
        transfer(peer, fixture, tmp_path, threading.Event(), now=1000)
    with pytest.raises(ValueError):
        checked_origin(peer.origin)
    snapshot["artifacts"][0]["permission_ref"] = "fixture:copy"
    target = tmp_path / "protected"
    target.write_bytes(data)
    (tmp_path / peer.grants[0].sha256).symlink_to(target)
    with pytest.raises(ValueError):
        transfer(peer, fixture, tmp_path, threading.Event(), now=1000)
