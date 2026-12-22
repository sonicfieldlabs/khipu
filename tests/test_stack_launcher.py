import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "stack_launcher", Path(__file__).parents[1] / "scripts/stack.py"
)
stack = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(stack)


def config(tmp_path):
    roots = {}
    for name in ("khipu", "oida", "germ", "akousmata"):
        roots[name] = tmp_path / name
        roots[name].mkdir(exist_ok=True)
    python = Path(__import__("sys").executable)
    path = tmp_path / "stack.toml"
    path.write_text(
        "\n".join(
            [
                f'operator_root = "{tmp_path / "operator"}"',
                f'trial_root = "{tmp_path / "trial"}"',
                f'khipu_checkout = "{roots["khipu"]}"',
                f'oida_checkout = "{roots["oida"]}"',
                f'germ_checkout = "{roots["germ"]}"',
                f'akousmata_checkout = "{roots["akousmata"]}"',
                f'python = "{python}"',
                "[ports]",
                "khipu = 45188",
                "oida = 48765",
                "germ = 45178",
                "akousmata = 48766",
                "[profiles]",
                'oida = "stub"',
                'germ = "mock"',
                "tailnet_origins = []",
            ]
        )
    )
    return path


def test_launcher_defaults_are_offline_and_status_is_side_effect_free(tmp_path):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.publish_active("testing", generation="fixture")
    env = supervisor.environment("testing", "fixture", owner="oida")
    assert env["HF_HUB_OFFLINE"] == "1" and env["OIDA_ALLOW_HF_HUB"] == "0"
    assert (
        supervisor.environment("testing", "fixture", owner="germ")["GERM_ACTIVE_PROVIDER"] == "mock"
    )
    assert env["KHIPU_WORKSPACE_ID"] == env["LISTENINGSTACK_WORKSPACE_ID"]
    assert env["KHIPU_WORKSPACE_GENERATION"] == env["LISTENINGSTACK_WORKSPACE_GENERATION"]
    assert env["KHIPU_OWNER_AKOUSMATA"] == env["LISTENINGSTACK_OWNER_AKOUSMATA"]
    assert not {"TELAR_WORKSPACE_ID", "TELAR_OWNER_OIDA", "TELAR_CONFIG"} & set(env)
    assert "OIDA_CAPTURE_SOURCES" not in env
    context = supervisor.registry.context("testing")
    manifest = context.paths["oida"] / "capture-sources.json"
    manifest.write_text("{}")
    assert supervisor.environment("testing", "fixture", owner="oida")[
        "OIDA_CAPTURE_SOURCES"
    ] == str(manifest)
    before = list(supervisor.runtime.glob("**/*")) if supervisor.runtime.exists() else []
    assert supervisor.status()["processes"] == []
    after = list(supervisor.runtime.glob("**/*")) if supervisor.runtime.exists() else []
    assert before == after


def test_launcher_passes_its_config_to_owner_environment(tmp_path):
    path = config(tmp_path)
    supervisor = stack.Supervisor(stack.load_config(path), config_path=path)
    supervisor.registry.publish_active("testing", generation="fixture")
    env = supervisor.environment("testing", "fixture", owner="khipu")
    assert env["KHIPU_CONFIG"] == str(path.resolve())
    assert env["KHIPU_LAUNCHER"].endswith("/scripts/stack.py")


@pytest.mark.parametrize("checkout,port", [("telar", "telar"), ("station", "station")])
def test_legacy_launcher_names_normalize_and_conflicts_fail(tmp_path, checkout, port):
    path = config(tmp_path)
    former = (
        path.read_text()
        .replace("khipu_checkout", f"{checkout}_checkout")
        .replace("khipu = 45188", f"{port} = 45188")
    )
    path.write_text(former)
    loaded = stack.load_config(path)
    assert loaded["khipu_checkout"].endswith("/khipu")
    assert f"{checkout}_checkout" not in loaded
    assert loaded["ports"]["khipu"] == 45188
    path.write_text(
        former.replace(
            f'{checkout}_checkout = "{tmp_path / "khipu"}"',
            f'{checkout}_checkout = "{tmp_path / "khipu"}"\nkhipu_checkout = "{tmp_path / "oida"}"',
        )
    )
    with pytest.raises(ValueError, match="conflicts with legacy"):
        stack.load_config(path)


def test_inherited_telar_values_do_not_conflict_with_the_launcher(tmp_path, monkeypatch):
    path = config(tmp_path)
    monkeypatch.setenv("TELAR_CONFIG", "/somewhere/else.toml")
    monkeypatch.setenv("TELAR_WORKSPACE_ID", "another")
    supervisor = stack.Supervisor(stack.load_config(path), config_path=path)
    supervisor.registry.publish_active("testing", generation="fixture")
    env = supervisor.environment("testing", "fixture", owner="khipu")
    assert "TELAR_CONFIG" not in env and "TELAR_WORKSPACE_ID" not in env
    assert env["KHIPU_CONFIG"] == str(path.resolve())


def test_optional_deployments_and_external_owner_do_not_leak_from_shell(tmp_path, monkeypatch):
    for key in (
        "GERM_ACE_CONFIG",
        "GERM_RESEARCH_CONFIG",
        "GERM_RESEARCH_PROFILE",
        "LISTENINGSTACK_OWNER_COSMOAUDITION",
    ):
        monkeypatch.setenv(key, "ambient-not-authorized")
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    env = supervisor.environment("testing", "fixture", owner="germ")
    assert "GERM_ACE_CONFIG" not in env and "GERM_RESEARCH_CONFIG" not in env
    assert "LISTENINGSTACK_OWNER_COSMOAUDITION" not in env
    assert env["GERM_RESEARCH_PROFILE"] == "general"
    assert supervisor.status()["external_services"] == []


def test_explicit_research_profile_reaches_owner_and_cosmo_stays_external(tmp_path):
    path = config(tmp_path)
    manifest = tmp_path / "deployment.json"
    manifest.write_text("{}")
    path.write_text(
        f'germ_research_config = "{manifest}"\ngerm_research_profile = "noncommercial_research"\n'
        + path.read_text().replace("[ports]", "[ports]\ncosmoaudition = 47997")
    )
    supervisor = stack.Supervisor(stack.load_config(path))
    env = supervisor.environment("testing", "fixture", owner="germ")
    assert env["GERM_RESEARCH_CONFIG"] == str(manifest)
    assert env["GERM_RESEARCH_PROFILE"] == "noncommercial_research"
    external = supervisor.status()["external_services"][0]
    assert external["health"] == "not_observed" and not external["restart_authority"]


def test_invalid_optional_deployment_fails_before_start(tmp_path):
    path = config(tmp_path)
    path.write_text('germ_research_config = "relative.json"\n' + path.read_text())
    with pytest.raises(ValueError, match="germ_research_config"):
        stack.load_config(path)


def test_launcher_admits_the_profiles_each_owner_implements(tmp_path):
    """It used to admit only stub, so the Central could never run a model."""
    for profile in sorted(stack.OIDA_PROFILES):
        here = tmp_path / profile
        here.mkdir()
        path = config(here)
        path.write_text(path.read_text().replace('oida = "stub"', f'oida = "{profile}"'))
        assert stack.load_config(path)["profiles"]["oida"] == profile


def test_launcher_refuses_a_profile_no_owner_implements(tmp_path):
    path = config(tmp_path)
    path.write_text(path.read_text().replace('oida = "stub"', 'oida = "mac-metal"'))
    with pytest.raises(ValueError, match="oida profile must be one of"):
        stack.load_config(path)
    other = tmp_path / "germ-case"
    other.mkdir()
    path = config(other)
    path.write_text(path.read_text().replace('germ = "mock"', 'germ = "stable_audio"'))
    with pytest.raises(ValueError, match="germ profile must be one of"):
        stack.load_config(path)


def test_the_chosen_profile_reaches_the_owner_command(tmp_path):
    """The profile was validated and then the command said "stub" regardless."""
    path = config(tmp_path)
    path.write_text(path.read_text().replace('oida = "stub"', 'oida = "mac-mps"'))
    supervisor = stack.Supervisor(stack.load_config(path))
    commands = {
        name: command for name, command, _cwd, _origin in supervisor.commands("testing", "g1")
    }
    assert "mac-mps" in commands["oida"]
    assert "stub" not in commands["oida"]


def test_runtime_defaults_are_lazy_and_closed(tmp_path):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    assert supervisor.startup_seconds("oida") == 25
    env = supervisor.environment("testing", "g1", owner="oida")
    assert env["OIDA_MOSS_PREWARM"] == "0"  # load on first use, not at startup
    assert env["OIDA_MOSS_RESIDENT"] == "single"  # a second model evicts the first
    assert env["OIDA_ALLOW_HF_HUB"] == "0"
    assert env["HF_HUB_OFFLINE"] == "1"
    assert (
        supervisor.environment("testing", "fixture", owner="germ")["GERM_ACTIVE_PROVIDER"] == "mock"
    )


def test_runtime_block_is_honoured_and_validated(tmp_path):
    path = config(tmp_path)
    path.write_text(
        path.read_text() + "\n[runtime]\noida_prewarm = true\nallow_model_downloads = true\n"
    )
    env = stack.Supervisor(stack.load_config(path)).environment("testing", "g1", owner="oida")
    assert env["OIDA_MOSS_PREWARM"] == "1"
    assert env["OIDA_ALLOW_HF_HUB"] == "1"
    assert env["HF_HUB_OFFLINE"] == "0"

    invalid = tmp_path / "invalid"
    invalid.mkdir()
    bad = config(invalid)
    bad.write_text(bad.read_text() + '\n[runtime]\noida_resident = "many"\n')
    with pytest.raises(ValueError, match="oida_resident"):
        stack.load_config(bad)


@pytest.mark.parametrize("seconds", [25, 180, 300])
def test_slow_specialist_start_only_extends_oida_and_restart_watch(tmp_path, monkeypatch, seconds):
    path = config(tmp_path)
    path.write_text(path.read_text() + f"\n[runtime]\noida_startup_timeout_seconds = {seconds}\n")
    monkeypatch.setenv("KHIPU_RESTART_WAIT_SECONDS", "9999")
    supervisor = stack.Supervisor(stack.load_config(path))
    assert supervisor.startup_seconds("oida") == seconds
    for owner in ("akousmata", "germ", "planner", "khipu", "jev"):
        assert supervisor.startup_seconds(owner) == 25
    for owner in ("akousmata", "germ", "oida"):
        assert "KHIPU_RESTART_WAIT_SECONDS" not in supervisor.environment(
            "testing", "g", owner=owner
        )
    env = supervisor.environment("testing", "g", owner="khipu")
    assert env["KHIPU_RESTART_WAIT_SECONDS"] == str(90 + seconds - 25)


@pytest.mark.parametrize("value", ["24", "301", "true", "25.5", '"180"'])
def test_reject_invalid_oida_startup_timeout(tmp_path, value):
    path = config(tmp_path)
    path.write_text(path.read_text() + f"\n[runtime]\noida_startup_timeout_seconds = {value}\n")
    with pytest.raises(ValueError, match="oida_startup_timeout_seconds"):
        stack.load_config(path)


def test_a_leftover_legacy_prewarm_in_the_shell_cannot_win(tmp_path, monkeypatch):
    """Oída's config takes the first name set, so the parent's value would win."""
    monkeypatch.setenv("HMM_MOSS_PREWARM", "1")
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    env = supervisor.environment("testing", "g1", owner="oida")
    assert "HMM_MOSS_PREWARM" not in env
    assert env["OIDA_MOSS_PREWARM"] == "0"


def test_launcher_uses_explicit_repository_interpreters(tmp_path):
    path = config(tmp_path)
    value = stack.load_config(path)
    for name in ("khipu", "oida", "germ", "akousmata"):
        value[f"{name}_python"] = f"/{name}/python"
    supervisor = stack.Supervisor(value)
    commands = {
        name: command for name, command, _cwd, _origin in supervisor.commands("testing", "g1")
    }
    assert commands["khipu"][0] == "/khipu/python"
    assert commands["oida"][0] == "/oida/python"
    assert commands["oida"][1:3] == ["-m", "oida.server"]
    assert commands["germ"][0] == "/germ/python"
    assert commands["akousmata"][0] == "/akousmata/python"


def test_config_preserves_virtual_environment_interpreter_symlink(tmp_path):
    path = config(tmp_path)
    interpreter = tmp_path / "venv-python"
    interpreter.symlink_to(Path(__import__("sys").executable))
    path.write_text(
        path.read_text().replace(
            f'python = "{Path(__import__("sys").executable)}"', f'python = "{interpreter}"'
        )
    )
    assert stack.load_config(path)["python"] == str(interpreter)


def test_switch_failure_keeps_previous_active_and_pending_receipt(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    previous = supervisor.registry.publish_active("testing", generation="old-generation")
    calls = []

    def fail_then_restore(slug, generation):
        calls.append((slug, generation))
        if slug == "manual":
            raise RuntimeError("fixture startup failure")
        return []

    monkeypatch.setattr(supervisor, "_start", fail_then_restore)
    with pytest.raises(RuntimeError, match="startup failure"):
        supervisor.switch("manual")
    assert supervisor.registry.active()["id"] == previous.id
    assert supervisor.registry.pending()["slug"] == "manual"
    assert calls[-1] == ("testing", "old-generation")


def test_start_refuses_an_occupied_port_without_spawning(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.publish_active("testing", generation="fixture")
    monkeypatch.setattr(stack, "port_open", lambda _port: True)
    with pytest.raises(RuntimeError, match="already owned"):
        supervisor._start("testing", "fixture")


def test_pid_reuse_cannot_pass_command_identity(monkeypatch):
    receipt = {"pid": 123, "start_token": "same", "command_identity": "wrong"}
    monkeypatch.setattr(stack, "process_token", lambda _pid: "same")
    monkeypatch.setattr(
        stack.subprocess, "check_output", lambda *_args, **_kwargs: "another command"
    )
    assert stack.alive(receipt) is False


@pytest.mark.parametrize("action", ["start", "stop", "switch"])
def test_lifecycle_commands_refuse_a_concurrent_switch(tmp_path, action):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    with supervisor.registry.switch_lease():
        with pytest.raises(RuntimeError, match="write-leased"):
            getattr(supervisor, action)(*(["manual"] if action == "switch" else []))


def test_restart_publishes_a_new_generation_only_after_startup(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.publish_active("testing", generation="old")
    seen = []

    def start(slug, generation):
        assert supervisor.registry.active()["generation"] == "old"
        seen.append((slug, generation))
        return []

    monkeypatch.setattr(supervisor, "_start", start)
    supervisor.start("testing")
    assert seen[0][0] == "testing" and seen[0][1] != "old"
    assert supervisor.registry.active()["generation"] == seen[0][1]


def test_start_rejects_archived_workspace(tmp_path):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.archive("manual")
    with pytest.raises(ValueError, match="archived"):
        supervisor.start("manual")


def test_failed_stop_keeps_process_receipts(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    value = {"processes": [{"name": "khipu", "pid": 123}]}
    stack._atomic_json(supervisor.receipts, value)

    def fail(_items):
        raise RuntimeError("did not terminate")

    monkeypatch.setattr(supervisor, "_stop_items", fail)
    with pytest.raises(RuntimeError, match="did not terminate"):
        supervisor.stop()
    assert supervisor.read_receipts() == value


@pytest.mark.parametrize(
    "transport",
    [
        {"active": 1},
        {"requests": 1},
        {"unresolved_occurrences": [{"status": "held"}]},
        {"actions": [{"status": "cancelling"}]},
    ],
)
def test_switch_refuses_unsettled_work_outside_monitor_window(tmp_path, monkeypatch, transport):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.publish_active("testing", generation="old")
    stack._atomic_json(
        supervisor.receipts,
        {"processes": [{"name": "khipu", "origin": "http://127.0.0.1:45188"}]},
    )
    monkeypatch.setattr(stack, "alive", lambda _item: True)
    monkeypatch.setattr(stack, "post_json", lambda *args: {})
    monkeypatch.setattr(
        stack,
        "get_json",
        lambda origin, path, **kwargs: transport if path.endswith("/transport/state") else {},
    )
    monkeypatch.setattr(supervisor, "_stop", lambda: pytest.fail("must not stop unsettled work"))
    with pytest.raises(RuntimeError, match="unsettled"):
        supervisor.switch("manual")
    assert supervisor.registry.active()["generation"] == "old"


def test_reviewed_historical_failure_does_not_block_workspace_switch(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    supervisor.registry.publish_active("testing", generation="old")
    stack._atomic_json(
        supervisor.receipts,
        {"processes": [{"name": "khipu", "origin": "http://127.0.0.1:45188"}]},
    )
    monkeypatch.setattr(stack, "alive", lambda _item: True)
    monkeypatch.setattr(stack, "post_json", lambda *args: {})

    def state(_origin, path, **_kwargs):
        if path.endswith("/transport/state"):
            return {"active": 0, "requests": 0, "actions": [], "unresolved_occurrences": []}
        return {"runs": [{"id": "reviewed-run", "status": "needs_review"}]}

    monkeypatch.setattr(stack, "get_json", state)
    monkeypatch.setattr(supervisor, "_stop", lambda: None)
    monkeypatch.setattr(supervisor, "_start", lambda slug, generation: [])
    result = supervisor.switch("manual")
    assert result["active"]["slug"] == "manual"


@pytest.mark.parametrize("port", [True, "45188", 0, 65536])
def test_config_refuses_invalid_ports(tmp_path, port):
    path = config(tmp_path)
    import json

    path.write_text(path.read_text().replace("khipu = 45188", "khipu = " + json.dumps(port)))
    with pytest.raises(ValueError, match="ports"):
        stack.load_config(path)


def test_status_reports_drift_between_the_checkout_and_what_is_served(tmp_path):
    # I-1 (29 Sept 2026): a backend older than the checkout and a dist/ built from other
    # sources went unnoticed for three days. Status now says so; it starts nothing.
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    checkout = tmp_path / "khipu"
    (checkout / "src/khipu").mkdir(parents=True)
    (checkout / "src/khipu/__init__.py").write_text("")
    drift = supervisor.status()["drift"]
    assert drift["checkout_source_sha256"]
    assert drift["running_source_sha256"] is None
    assert "dist/ records no build commit: npm run build." in drift["notices"]
    (checkout / "dist").mkdir()
    (checkout / "dist/build-info.json").write_text('{"commit": "abc", "dirty": false}')
    assert supervisor.status()["drift"]["build"]["commit"] == "abc"
    assert any(
        "no verifiable declared input identity" in n
        for n in supervisor.status()["drift"]["notices"]
    )


def _git_checkout(path, branch="main"):
    import subprocess

    def git(*args):
        subprocess.run(
            ["git", "-C", str(path), *args],
            check=True,
            capture_output=True,
            env={
                "GIT_AUTHOR_NAME": "Fixture",
                "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                "GIT_COMMITTER_NAME": "Fixture",
                "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
                "HOME": str(path),
                "PATH": __import__("os").environ["PATH"],
            },
        )

    git("init", "-q", "-b", branch)
    (path / "README").write_text("fixture")
    git("add", "README")
    git("commit", "-q", "-m", "fixture")
    return git


def test_status_names_the_branch_commit_and_dirty_state_of_each_checkout(tmp_path):
    # Which code opens the operator's data is a notice, never a gate.
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    git = {name: _git_checkout(tmp_path / name) for name in ("khipu", "oida", "germ")}
    git["khipu"]("switch", "-q", "-c", "experiment")
    (tmp_path / "germ/README").write_text("edited")
    drift = supervisor.status()["drift"]
    rows = drift["checkouts"]
    assert set(rows) == {"khipu", "oida", "germ", "akousmata"}
    assert rows["khipu"]["branch"] == "experiment" and len(rows["khipu"]["commit"]) == 40
    assert rows["oida"]["branch"] == "main" and rows["oida"]["dirty"] is False
    assert rows["germ"]["dirty"] is True
    assert rows["akousmata"] == {
        "path": str((tmp_path / "akousmata").resolve()),
        "git": False,
        "running_from": None,
    }
    assert (
        "germ checkout has uncommitted changes: what it runs is not a commit." in drift["notices"]
    )
    assert not any(n.startswith(("khipu ", "oida ")) for n in drift["notices"])
    git["oida"]("switch", "-q", "--detach")
    assert supervisor.status()["drift"]["checkouts"]["oida"]["branch"] is None


def test_status_says_when_a_running_owner_started_from_another_commit(tmp_path, monkeypatch):
    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    git = _git_checkout(tmp_path / "oida")
    started = stack.checkout_state(tmp_path / "oida")
    supervisor.runtime.mkdir(parents=True, exist_ok=True)
    supervisor.receipts.write_text(
        json.dumps({"processes": [{"name": "oida", "pid": 1, "checkout": started}]})
    )
    monkeypatch.setattr(stack, "alive", lambda item: True)
    drift = supervisor.drift()
    assert drift["checkouts"]["oida"]["running_from"] == started
    assert not any(n.startswith("oida ") for n in drift["notices"])
    (tmp_path / "oida/README").write_text("next")
    git("commit", "-q", "-am", "next")
    notices = supervisor.drift()["notices"]
    assert any(
        n.startswith(f"oida started from {started['commit'][:7]}; its checkout is now at ")
        for n in notices
    )


def test_a_launch_receipt_records_the_checkout_it_ran_from(tmp_path, monkeypatch):
    path = config(tmp_path)
    supervisor = stack.Supervisor(stack.load_config(path), config_path=path)
    _git_checkout(tmp_path / "germ")
    monkeypatch.setattr(
        supervisor,
        "commands",
        lambda *args: [("germ", ["fixture-python"], tmp_path / "germ", "http://127.0.0.1:49191")],
    )
    monkeypatch.setattr(stack, "port_open", lambda port: False)

    class Exited:
        pid = 4242

        def poll(self):
            return 1

    real_popen, real_output = stack.subprocess.Popen, stack.subprocess.check_output
    # Only the owner launch and its `ps` lookup are faked; git still runs for real.
    monkeypatch.setattr(
        stack.subprocess,
        "Popen",
        lambda command, *a, **k: (
            Exited() if command == ["fixture-python"] else real_popen(command, *a, **k)
        ),
    )
    monkeypatch.setattr(
        stack.subprocess,
        "check_output",
        lambda command, *a, **k: (
            "fixture-python" if command[0] == "ps" else real_output(command, *a, **k)
        ),
    )
    monkeypatch.setattr(stack, "process_token", lambda pid: "token")
    monkeypatch.setattr(stack.Supervisor, "_stop_items", lambda self, items: None)
    with pytest.raises(RuntimeError, match="exited during startup"):
        supervisor._start("testing", "fixture")
    receipt = json.loads(supervisor.receipts.read_text())["processes"][0]
    assert receipt["checkout"]["branch"] == "main" and receipt["checkout"]["dirty"] is False


def test_dirty_but_matching_build_is_current_and_lock_edit_is_stale(tmp_path):
    from khipu.build_identity import aggregate, input_manifest, seal

    supervisor = stack.Supervisor(stack.load_config(config(tmp_path)))
    checkout = tmp_path / "khipu"
    (checkout / "src/khipu").mkdir(parents=True)
    (checkout / "src/khipu/__init__.py").write_text("")
    (checkout / "build-inputs.json").write_text(
        json.dumps(
            {
                "contract": "khipu/build-inputs/v1",
                "paths": ["package-lock.json"],
                "exclude_names": [],
                "exclude_suffixes": [],
            }
        )
    )
    (checkout / "package-lock.json").write_text("original")
    (checkout / "dist").mkdir()
    (checkout / "dist/index.html").write_text("built")
    inputs = input_manifest(checkout)
    seal(
        checkout,
        {"commit": "fixture", "dirty": True, "inputs": inputs, "inputs_sha256": aggregate(inputs)},
        ["dist"],
    )
    assert not any("dist/" in n for n in supervisor.drift()["notices"])
    (checkout / "package-lock.json").write_text("edited")
    assert any("declared inputs differ" in n for n in supervisor.drift()["notices"])


@pytest.mark.parametrize("owner", ["akousmata", "germ", "oida", "planner", "jev", "khipu"])
def test_spawn_gets_only_its_credentials_and_no_secret_receipts(tmp_path, monkeypatch, owner):
    path = config(tmp_path)
    path.write_text(path.read_text() + '\n[credentials]\ntypesafe = "configured-oida-canary"\n')
    monkeypatch.setenv("OIDA_AUTH_TOKEN", "oida-auth-canary")
    monkeypatch.setenv("OPENAI_API_KEY", "generic-cloud-canary")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "ambient-aws-canary")
    monkeypatch.setenv("OIDA_REASONING_UNDECLARED_API_KEY", "ambient-oida-canary")
    monkeypatch.setenv("STABILITY_API_KEY", "germ-stability-canary")
    monkeypatch.setenv("GEMINI_API_KEY", "germ-image-canary")
    monkeypatch.setenv("PYTHONPATH", "python-injection-canary")
    supervisor = stack.Supervisor(stack.load_config(path), config_path=path)
    monkeypatch.setattr(
        supervisor,
        "commands",
        lambda *args: [(owner, ["fixture-python"], tmp_path, "http://127.0.0.1:49191")],
    )
    monkeypatch.setattr(stack, "port_open", lambda port: False)
    captured = []

    def intercept(command, **kwargs):
        captured.append(kwargs["env"])
        assert not any("canary" in item for item in command)
        raise RuntimeError("fixture intercepted spawn")

    monkeypatch.setattr(stack.subprocess, "Popen", intercept)
    with pytest.raises(RuntimeError, match="fixture intercepted spawn"):
        supervisor._start("testing", "fixture")
    assert len(captured) == 1
    env = captured[0]
    canaries = {value for value in env.values() if "canary" in value}
    assert canaries == (
        {"configured-oida-canary", "oida-auth-canary"}
        if owner == "oida"
        else {"germ-stability-canary", "germ-image-canary"}
        if owner == "germ"
        else set()
    )
    assert ("KHIPU_CONFIG" in env) == (owner == "khipu")
    assert ("GERM_OUTPUT_DIR" in env) == (owner in {"germ", "khipu"})
    assert ("OIDA_DATA_DIR" in env) == (owner == "oida")
    for file in supervisor.registry.context("testing").paths["runtime"].rglob("*"):
        if file.is_file():
            assert b"canary" not in file.read_bytes()


def test_train_volume_settings_are_explicit_and_reach_khipu_only(tmp_path, monkeypatch):
    names = {
        "data_root": "ROOT",
        "image": "IMAGE",
        "volume_uuid": "VOLUME_UUID",
        "min_free_bytes": "MIN_FREE_BYTES",
        "min_backing_free_bytes": "MIN_BACKING_FREE_BYTES",
        "min_owner_free_bytes": "MIN_OWNER_FREE_BYTES",
    }
    for suffix in names.values():
        monkeypatch.setenv("KHIPU_TRAIN_" + suffix, "ambient-not-authorized")
    path = config(tmp_path)
    values = {
        "data_root": "/Volumes/fixture/train",
        "image": "/Volumes/card/fixture.sparsebundle",
        "volume_uuid": "fixture-uuid",
        "min_free_bytes": 1048576,
        "min_backing_free_bytes": 2097152,
        "min_owner_free_bytes": 4194304,
    }
    default = stack.Supervisor(stack.load_config(path))
    assert not any(
        k.startswith("KHIPU_TRAIN_") for k in default.environment("testing", "g1", owner="khipu")
    )
    path.write_text(
        path.read_text()
        + "\n[train]\n"
        + "\n".join(f"{k} = {json.dumps(v)}" for k, v in values.items())
    )
    supervisor = stack.Supervisor(stack.load_config(path))
    for owner in ("khipu", "oida", "germ", "akousmata", "planner"):
        forwarded = {
            k: v
            for k, v in supervisor.environment("testing", "g1", owner=owner).items()
            if k.startswith("KHIPU_TRAIN_")
        }
        assert forwarded == (
            {"KHIPU_TRAIN_" + names[k]: str(v) for k, v in values.items()}
            if owner == "khipu"
            else {}
        )


def test_the_audio_decision_model_is_supervised_only_when_configured_and_oida_is_told(tmp_path):
    import sys

    path = config(tmp_path)
    plain = stack.Supervisor(stack.load_config(path))
    assert "jev" not in [name for name, *_ in plain.commands("testing", "g1")]
    assert "OIDA_AUDIO_DECISIONS_URL" not in plain.environment("testing", "g1", owner="oida")
    checkpoint = tmp_path / "qwen-audio-3.1-jev-tiny"
    checkpoint.mkdir()
    text = path.read_text().replace(
        "[ports]",
        f'jev_python = "{sys.executable}"\njev_checkpoint = "{checkpoint}"\n[ports]\njev = 45196',
    )
    path.write_text(text)
    supervisor = stack.Supervisor(stack.load_config(path))
    names = [name for name, *_ in supervisor.commands("testing", "g1")]
    assert names.index("jev") < names.index("oida")
    command, origin = next(
        (c, o) for n, c, _cwd, o in supervisor.commands("testing", "g1") if n == "jev"
    )
    assert command[2].endswith("scripts/jev_worker.py") and origin == "http://127.0.0.1:45196"
    roots = [command[i + 1] for i, arg in enumerate(command) if arg == "--allow-root"]
    assert str((tmp_path / "operator").resolve()) in roots
    oida = supervisor.environment("testing", "g1", owner="oida")
    assert oida["OIDA_AUDIO_DECISIONS_URL"] == "http://127.0.0.1:45196"
    jev = supervisor.environment("testing", "g1", owner="jev")
    assert not any(k.startswith(("KHIPU_WORKSPACE_", "OIDA_", "AKOUSMATA")) for k in jev)
    # The three come together.
    path.write_text(text.replace("jev = 45196\n", ""))
    with pytest.raises(ValueError, match="configured together"):
        stack.load_config(path)


def test_analysis_manifests_and_handoff_are_explicit_and_workspace_bound(tmp_path, monkeypatch):
    path = config(tmp_path)
    manifest = tmp_path / "local.json"
    manifest.write_text('{"deployments":[]}')
    monkeypatch.setenv("OIDA_DEEP_CONFIG", "untrusted")
    monkeypatch.setenv("OIDA_GERM_OUTPUT_ROOT", "wrong")
    plain = stack.Supervisor(stack.load_config(path)).environment("testing", "g1", owner="oida")
    assert "OIDA_GERM_OUTPUT_ROOT" not in plain and "OIDA_DEEP_CONFIG" not in plain
    path.write_text(
        path.read_text() + "\n[runtime]\nmodel_budget_mib = 8192\n[analysis]\n"
        "handoff = true\nacoustic_library = true\n"
        + "".join(f'{key} = "{manifest}"\n' for key in stack.ANALYSIS_CONFIG)
    )
    supervisor = stack.Supervisor(stack.load_config(path))
    env = {
        owner: supervisor.environment("testing", "g1", owner=owner)
        for owner in ("khipu", "oida", "germ", "akousmata", "planner")
    }
    assert env["oida"]["OIDA_GERM_OUTPUT_ROOT"] == env["germ"]["GERM_OUTPUT_DIR"]
    assert env["oida"]["OIDA_GERM_URL"] == env["khipu"]["KHIPU_OWNER_GERM"]
    for owner, values in env.items():
        for recipients, variable in stack.ANALYSIS_CONFIG.values():
            assert (variable in values) == (owner in recipients.split())
        assert ("LISTENINGSTACK_MODEL_BUDGET_MIB" in values) == (
            owner in {"oida", "germ", "akousmata"}
        )
    manifest.write_text("[]")
    with pytest.raises(ValueError, match="JSON object"):
        stack.load_config(path)


def test_deep_specialist_profiles_are_explicit_and_scoped_to_oida(tmp_path):
    path = config(tmp_path)
    path.write_text(
        path.read_text() + "\n[analysis]\ndeep_fixtures = true\nnoncommercial_research = true\n"
    )
    supervisor = stack.Supervisor(stack.load_config(path))
    env = supervisor.environment("testing", "g1", owner="oida")
    assert env["OIDA_DEEP_MOCK"] == "1" and env["OIDA_RESEARCH_PROFILE"] == "noncommercial_research"
    assert "OIDA_DEEP_MOCK" not in supervisor.environment("testing", "g1", owner="germ")
    path.write_text(path.read_text().replace('oida = "stub"', 'oida = "mac-mps"'))
    with pytest.raises(ValueError, match="stub profile"):
        stack.load_config(path)


def test_optional_planner_can_stay_configured_while_offline(tmp_path):
    path = config(tmp_path)
    body = path.read_text().replace(
        "[ports]", 'planning_config = "/missing/model.json"\n[ports]\nplanner = 5194'
    )
    path.write_text("planner_enabled = false\n" + body)
    config_off = stack.load_config(path)
    assert "planner" not in config_off["ports"] and "planning_config" not in config_off
    supervisor = stack.Supervisor(config_off)
    assert "OIDA_LOCAL_REASONING_CONFIG" not in supervisor.environment(
        "testing", "g1", owner="oida"
    )
    path.write_text("planner_enabled = true\n" + body)
    with pytest.raises(ValueError, match="planning_config"):
        stack.load_config(path)
    path.write_text('planner_enabled = "false"\n' + body)
    with pytest.raises(ValueError, match="boolean"):
        stack.load_config(path)
