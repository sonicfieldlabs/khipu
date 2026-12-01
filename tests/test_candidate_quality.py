import importlib.util
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/check_candidate.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("check_candidate", SCRIPT)
quality = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(quality)


def test_failure_receipts_choose_a_fresh_directory_for_each_attempt(tmp_path):
    output = tmp_path / "candidate"
    first = quality.failed_destination(output)
    first.mkdir()
    (first / "receipt").write_text("keep the first failure")
    second = quality.failed_destination(output)
    second.mkdir()
    third = quality.failed_destination(output)
    assert len({first, second, third}) == 3
    assert not third.exists()
    assert (first / "receipt").read_text() == "keep the first failure"


def test_quality_snapshot_binds_dirty_and_untracked_bytes_but_excludes_ignored_state(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("private/\nNOTICE.md\n")
    (tmp_path / "NOTICE.md").write_text("Tracked notice matching a later ignore rule")
    subprocess.run(["git", "add", "--force", "NOTICE.md"], cwd=tmp_path, check=True)
    item = tmp_path / "tracked.txt"
    item.write_text("original")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    item.write_text("dirty")
    (tmp_path / "new.txt").write_text("new")
    (tmp_path / "private").mkdir()
    (tmp_path / "private/secret").write_text("not copied")
    before = quality.source_manifest(tmp_path)
    assert set(before) == {".gitignore", "NOTICE.md", "tracked.txt", "new.txt"}
    quality.assert_source(tmp_path, before)
    item.write_text("concurrent edit")
    with pytest.raises(ValueError, match="source changed"):
        quality.assert_source(tmp_path, before)
    item.write_text("dirty")
    (tmp_path / "new.txt").unlink()
    with pytest.raises(ValueError, match="source changed"):
        quality.assert_source(tmp_path, before)


def test_candidate_environment_drops_credentials_owner_roots_and_injection(tmp_path):
    from quality_environment import isolated_environment

    inherited = {
        "PATH": "/fixture/tools",
        "HOME": "/fixture/home",
        "UV_CACHE_DIR": "/fixture/cache",
        "OPENAI_API_KEY": "synthetic-canary",
        "AWS_SECRET_ACCESS_KEY": "synthetic-canary",
        "KHIPU_OWNER_OIDA": "http://127.0.0.1:8865",
        "AKOUSMATA_PATH": "/operator/store",
        "PYTHONPATH": "/injected",
        "NODE_OPTIONS": "--require=/injected",
        "NPM_TOKEN": "synthetic-canary",
        "UV_INDEX_URL": "https://private.invalid",
    }
    env = isolated_environment(tmp_path, inherited, offline=True)
    assert env["PATH"] == inherited["PATH"] and env["UV_CACHE_DIR"] == inherited["UV_CACHE_DIR"]
    assert env["AKOUSMATA_PATH"] == str(tmp_path / "akousmata")
    assert "synthetic-canary" not in str(env) and "/injected" not in str(env)
    assert not ({"KHIPU_OWNER_OIDA", "NODE_OPTIONS", "NPM_TOKEN", "UV_INDEX_URL"} & env.keys())
    assert env["UV_OFFLINE"] == "1" and env["npm_config_offline"] == "true"
    assert env["HF_HUB_OFFLINE"] == "1" and env["OIDA_MOSS_PREWARM"] == "0"


def test_candidate_runtime_guard_blocks_unowned_loopback_and_external_network(tmp_path):
    script = SCRIPT.parent / "quality_network.py"
    code = """
import runpy, socket, sys
runpy.run_path(sys.argv[1])
for host, port in [('127.0.0.1', 8865), ('192.0.2.1', 80)]:
    with socket.socket() as sock:
        try:
            sock.connect((host, port))
        except ConnectionRefusedError:
            pass
        else:
            raise AssertionError('non-fixture connection admitted')
with socket.socket() as server:
    server.bind(('127.0.0.1', 0))
    server.listen()
    with socket.create_connection(server.getsockname()) as client:
        connection, _ = server.accept()
        connection.close()
"""
    subprocess.run([sys.executable, "-c", code, str(script)], check=True, timeout=10)


def test_matrix_receipts_do_not_promote_skips_or_failures_to_passes():
    from check_quality_matrix import passed_backend, passed_frontend

    root = ET.fromstring("""<testsuites><testsuite>
      <testcase classname="fixture" name="work[pause]"/>
      <testcase classname="fixture" name="work[stop]"><failure/></testcase>
      <testcase classname="fixture" name="work[stale]"><skipped/></testcase>
      <testcase classname="fixture" name="other"><error/></testcase>
    </testsuite></testsuites>""")
    assert passed_backend(root) == {"fixture.work": 1}
    assert passed_frontend(
        "ok 1 - actual\nok 2 - omitted # SKIP\nnot ok 3 - failed\nok 4 - planned # TODO\n"
    ) == {"actual"}
