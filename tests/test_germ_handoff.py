"""In-memory integration with the installed GERM owner.

Run this module in a fresh GERM environment with Khipu's src on PYTHONPATH.
GERM captures its workspace and output settings when server.main is imported.
"""

import secrets

import pytest
from fastapi.testclient import TestClient
from test_auditum_export import auditum_station, managed_handoff  # noqa: F401

from khipu import auditum_station as handoff
from khipu.compatibility import legacy_environment_names


def test_managed_handoff_to_real_germ(managed_handoff, tmp_path, monkeypatch):  # noqa: F811
    context, client, ids = managed_handoff
    token = secrets.token_hex(24)
    for name, value in {
        "KHIPU_WORKSPACE_ID": context.id,
        "KHIPU_WORKSPACE_GENERATION": context.generation,
        "GERM_OUTPUT_DIR": context.paths["germ"],
        "GERM_AUTH_TOKEN": token,
        "GERM_LIBRARY_AUDIO_ROOTS": "",
        "GERM_ALLOWED_INPUT_ROOTS": tmp_path,
        "LISTENINGSTACK_RESOURCE_DIR": tmp_path / "resources",
        "PYTHON_DOTENV_DISABLED": "1",
    }.items():
        monkeypatch.setenv(name, str(value))
        if name.startswith("KHIPU_"):
            for legacy in legacy_environment_names(name):
                monkeypatch.delenv(legacy, raising=False)
    server = pytest.importorskip("server.main", reason="requires GERM in this environment")
    origin = "http://127.0.0.1:5192"
    receiver = TestClient(server.app, base_url=origin)
    target = "/akousma/auditum/import"
    route = "/api/owner/station/auditum/germ-handoff"
    options = {"germ_url": origin + target, "germ_token": token}
    received = []

    def post_to_app(*, path, payload, headers, **kwargs):
        assert path == target
        response = receiver.post(path, content=payload, headers=headers)
        received.append((response, headers, payload))
        return response.status_code, response.text

    monkeypatch.setattr(handoff, "_post_loopback_germ", post_to_app)
    assert "X-Khipu-Binding" not in client.headers
    for rid, status in zip(ids, ("withheld", "ephemeral_local"), strict=True):
        for mode, expected in (("prompt", 200), ("sound", 403), ("both", 403)):
            result = client.post(
                route,
                json={**options, "akousma_id": rid, "mode": mode, "include_audio": True},
            )
            response, headers, payload = received[-1]
            assert response.status_code == expected, response.text
            assert result.status_code == (200 if expected == 200 else 502), result.text
            if mode == "prompt":
                assert response.json()["media_statuses"] == [status]
                assert response.json()["prompt_contract"]["generation_context"][
                    "media_only_refusal"
                ]

    result = client.post(route, json={**options, "kind": "session_weave", "akousma_ids": ids})
    assert result.status_code == 200 and result.json()["status_code"] == 200, result.text
    response, headers, payload = received[-1]
    assert response.status_code == 200
    contract = response.json()["prompt_contract"]
    assert contract["source"]["missing_member_policy"] == "fail_closed"
    assert len(set(contract["source"]["source_genesis_ids"])) == 2
    assert contract["generation_context"]["present_count"] == 2
    assert not contract["generation_context"]["absences"]
    assert "Rain on the roof" in contract["prompt"] and "Wind in the reeds" in contract["prompt"]
    assert not contract["trusted"] and not contract["remember_to_akousmata"]
    for omitted, expected in (("X-Khipu-Binding", 409), ("Authorization", 401)):
        incomplete = {name: value for name, value in headers.items() if name != omitted}
        assert receiver.post(target, content=payload, headers=incomplete).status_code == expected
