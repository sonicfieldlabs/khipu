import json

import pytest
from fastapi import HTTPException

from khipu import owner_binding
from khipu.workspace import WorkspaceRegistry


@pytest.fixture(autouse=True)
def reset_binding():
    yield
    owner_binding.configure({}, None)


class Response:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, _limit):
        return json.dumps(self.value).encode()


class Opener:
    def __init__(self, value):
        self.value = value

    def open(self, _request, timeout):
        assert timeout == 2
        return Response(self.value)


def test_wrong_storage_fingerprint_is_refused_before_dispatch(tmp_path, monkeypatch):
    registry = WorkspaceRegistry(tmp_path / "operator", tmp_path / "trial")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="g1")
    origin = "http://127.0.0.1:8765"
    owner_binding.configure({"oida": origin}, context)
    monkeypatch.setattr(
        owner_binding,
        "build_opener",
        lambda *_args: Opener(
            {
                "owner": "oida",
                "workspace_id": context.id,
                "generation": "g1",
                "binding": "0" * 64,
            }
        ),
    )
    with pytest.raises(HTTPException, match="binding") as caught:
        owner_binding.admission_headers(origin, "/gateway/listen")
    assert caught.value.status_code == 409


@pytest.mark.parametrize("identity", [None, [], "invalid", {}, {"contract": "unknown/v1"}])
def test_invalid_owner_identity_fails_closed(tmp_path, monkeypatch, identity):
    registry = WorkspaceRegistry(tmp_path / "operator", tmp_path / "trial")
    registry.ensure_defaults()
    context = registry.publish_active("testing", generation="g1")
    origin = "http://127.0.0.1:8765"
    owner_binding.configure({"oida": origin}, context)
    monkeypatch.setattr(owner_binding, "build_opener", lambda *_args: Opener(identity))
    with pytest.raises(HTTPException) as caught:
        owner_binding.admission_headers(origin, "/gateway/listen")
    assert caught.value.status_code == 409
