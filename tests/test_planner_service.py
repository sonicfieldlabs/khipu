"""The admitted local planner runs with the stack when it is configured (Phase 3, 24 Sept 2026).

The Qwen planner behind Oída's loopback gateway was admitted on 10 September, but the
supervisor never started its gateway or told Oída where its manifest was, so no Khipu run
could reach a local language model.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def stack():
    spec = importlib.util.spec_from_file_location("stack_for_planner", ROOT / "scripts/stack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def config(tmp_path, *, planner_port=5194, base_url=None, planning=True):
    token = tmp_path / "owner-token"
    token.write_text("t" * 48)
    manifest = tmp_path / "deployments.json"
    manifest.write_text(
        json.dumps(
            dict(
                token_file=str(token),
                models=[dict(id="qwen3.5-4b-4bit@0e7ffd5c629e")],
                **({"base_url": base_url} if base_url else {}),
            )
        )
    )
    ports = {"khipu": 5288, "oida": 8865, "germ": 5278, "akousmata": 8866}
    lines = [
        f'operator_root = "{tmp_path}"',
        f'trial_root = "{tmp_path}"',
        *(
            f'{k} = "{ROOT}"'
            for k in ("khipu_checkout", "oida_checkout", "germ_checkout", "akousmata_checkout")
        ),
        f'python = "{sys.executable}"',
        *([f'planning_config = "{manifest}"'] if planning else []),
        "[ports]",
        *(f"{k} = {v}" for k, v in ports.items()),
        *([f"planner = {planner_port}"] if planner_port else []),
    ]
    path = tmp_path / "stack.toml"
    path.write_text("\n".join(lines) + "\n")
    return path, manifest


def test_a_configured_planner_is_started_and_named_to_oida(tmp_path):
    module = stack()
    path, manifest = config(tmp_path)
    value = module.load_config(path)
    supervisor = module.Supervisor(value, path)
    names = [name for name, *_ in supervisor.commands("testing", "g" * 32)]
    assert names.index("planner") < names.index("khipu")
    planner = next(
        command
        for name, command, *_ in supervisor.commands("testing", "g" * 32)
        if name == "planner"
    )
    assert "oida.reasoning.local.gateway:create_app" in planner and planner[-1] == "5194"
    source = (ROOT / "scripts/stack.py").read_text()
    assert '"OIDA_LOCAL_REASONING_CONFIG": str(self.config["planning_config"])' in source


@pytest.mark.parametrize(
    "changes,error",
    [
        (dict(planner_port=None), "configured together"),
        (dict(planning=False), "configured together"),
        (dict(planner_port=5195), "must match"),
    ],
)
def test_a_half_configured_or_mismatched_planner_is_refused(tmp_path, changes, error):
    module = stack()
    path, _ = config(tmp_path, **changes)
    with pytest.raises(ValueError, match=error):
        module.load_config(path)


def test_the_planner_can_be_served_from_the_checkout_its_admission_names(tmp_path):
    module = stack()
    path, _ = config(tmp_path)
    admitted = tmp_path / "admitted-oida"
    admitted.mkdir()
    path.write_text(
        f'planner_checkout = "{admitted}"\nplanner_python = "{sys.executable}"\n' + path.read_text()
    )
    supervisor = module.Supervisor(module.load_config(path), path)
    commands = {
        name: (command, cwd) for name, command, cwd, _ in supervisor.commands("testing", "g" * 32)
    }
    assert commands["planner"][1] == admitted.resolve() and commands["oida"][1] == ROOT
    assert commands["planner"][0][0] == sys.executable

    path.write_text(
        f'planner_checkout = "{tmp_path / "absent"}"\n' + path.read_text().split("\n", 2)[2]
    )
    with pytest.raises(ValueError, match="planner_checkout"):
        module.load_config(path)
    plain, _ = config(tmp_path, planner_port=None, planning=False)
    plain.write_text(f'planner_checkout = "{admitted}"\n' + plain.read_text())
    with pytest.raises(ValueError, match="need planning_config"):
        module.load_config(plain)


def test_without_a_planner_nothing_changes(tmp_path):
    module = stack()
    path, _ = config(tmp_path, planner_port=None, planning=False)
    supervisor = module.Supervisor(module.load_config(path), path)
    assert "planner" not in [name for name, *_ in supervisor.commands("testing", "g" * 32)]


def test_readiness_is_the_gateway_answering_its_credential_with_the_admitted_models(tmp_path):
    module = stack()
    _, manifest = config(tmp_path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.headers.get("Authorization") == "Bearer " + "t" * 48
            body = json.dumps({"data": [{"id": "qwen3.5-4b-4bit@0e7ffd5c629e"}]} if ok else {})
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        assert module.planner_ready(origin, str(manifest)) is True
        (tmp_path / "owner-token").write_text("x" * 48)
        assert module.planner_ready(origin, str(manifest)) is False
    finally:
        server.shutdown()
