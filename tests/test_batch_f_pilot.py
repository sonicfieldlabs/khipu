import io
import json
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from khipu.benchmark.pilot_preflight import Manifest, inspect, template
from khipu.benchmark.sources import digest


def binding(root, name, payload=b"private fixture document"):
    path = root / name
    path.write_bytes(payload)
    return dict(path=name, sha256=digest(payload))


def wav(value):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        output.writeframes(value.to_bytes(2, "little", signed=True) * 80)
    return stream.getvalue()


def manifest(root):
    value = template()
    document = binding(root, "evidence.txt")
    value["protocol"] = document
    value["calibration_protocol"] = document
    value["assets"] = [
        dict(
            id="one",
            source_group="source-one",
            split="calibration",
            exercise="fart",
            master=binding(root, "master.wav", wav(1)),
            rendition=binding(root, "rendition.wav", wav(2)),
            transformation=document,
            provenance=document,
            rights_and_consent=document,
            references=[document],
        )
    ]
    value["judgments"] = [
        dict(item_id="one", reviewer_alias="a", prediction="target", receipt=document),
        dict(item_id="one", reviewer_alias="b", prediction=None, receipt=None),
    ]
    return value


def test_empty_template_is_pending_and_never_qualified(tmp_path):
    result = inspect(tmp_path, Manifest.model_validate(template()))
    assert all(g["status"] == "pending" for g in result["gates"])
    assert result["calibration"]["raw_agreement"] is None
    assert result["execution_available"] is False and result["quality_eligible"] is False
    assert result["publication_enabled"] is False and result["rank"] is None


def test_bound_files_and_missing_judgments_do_not_attest_independence_or_qualification(tmp_path):
    value = manifest(tmp_path)
    result = inspect(tmp_path, Manifest.model_validate(value))
    assert result["corpus"]["technical_pcm_probes"] == 2
    assert result["calibration"]["observed"] == 1 and result["calibration"]["missing"] == 1
    assert result["calibration"]["complete_two_reviewer_items"] == 0
    assert result["calibration"]["raw_agreement"] is None
    assert "evidence.txt" not in json.dumps(result)
    assert str(tmp_path) not in json.dumps(result)
    value["judgments"][1].update(prediction="foil", receipt=value["protocol"])
    result = inspect(tmp_path, Manifest.model_validate(value))
    assert (
        result["calibration"]["disagreements"] == 1 and result["calibration"]["raw_agreement"] == 0
    )
    assert result["gates"][2]["status"] == "human_review_required"
    assert result["quality_eligible"] is False


def test_preflight_rejects_source_group_leakage_and_changed_evidence(tmp_path):
    value = manifest(tmp_path)
    another = dict(
        value["assets"][0],
        id="two",
        split="held_out",
        rendition=binding(tmp_path, "second.wav", wav(3)),
    )
    value["assets"].append(another)
    with pytest.raises(ValueError, match="cross splits"):
        inspect(tmp_path, Manifest.model_validate(value))
    value["assets"].pop()
    (tmp_path / "evidence.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="bytes changed"):
        inspect(tmp_path, Manifest.model_validate(value))


def test_preflight_rejects_path_escape_and_duplicate_reviewer_assignments(tmp_path):
    value = manifest(tmp_path)
    value["judgments"].append(value["judgments"][0])
    with pytest.raises(ValueError, match="Duplicate item/reviewer"):
        inspect(tmp_path, Manifest.model_validate(value))
    value["judgments"].pop()
    value["protocol"] = dict(path="../secret", sha256="0" * 64)
    with pytest.raises(ValueError, match="private custody"):
        inspect(tmp_path, Manifest.model_validate(value))


def test_owner_declaration_needs_all_proofs_and_still_does_not_admit_execution(tmp_path):
    from khipu.benchmark.owner_adapter import GATES

    value = manifest(tmp_path)
    document = value["protocol"]
    value["owner"] = dict(
        deployment="declared",
        revision="one",
        workspace_binding=document,
        effective_configuration=document,
        qualification_session=document,
        proofs={},
    )
    with pytest.raises(ValueError, match="every exact-delivery proof"):
        inspect(tmp_path, Manifest.model_validate(value))
    value["owner"]["proofs"] = dict.fromkeys(GATES, document)
    result = inspect(tmp_path, Manifest.model_validate(value))
    assert result["gates"][1]["status"] == "human_review_required"
    assert result["execution_available"] is False


def test_cli_writes_new_private_files_and_refuses_overwrite(tmp_path):
    script = Path(__file__).parents[1] / "scripts/check_eval_pilot.py"
    source, report = tmp_path / "pilot.json", tmp_path / "report.json"
    command = [sys.executable, str(script)]
    assert (
        subprocess.run(
            [*command, "--template", "--out", str(source)], capture_output=True
        ).returncode
        == 0
    )
    assert source.stat().st_mode & 0o777 == 0o600
    assert (
        subprocess.run(
            [*command, "--manifest", str(source), "--out", str(report)], capture_output=True
        ).returncode
        == 0
    )
    assert json.loads(report.read_text())["quality_eligible"] is False
    before = report.read_bytes()
    assert (
        subprocess.run(
            [*command, "--template", "--out", str(report)], capture_output=True
        ).returncode
        != 0
    )
    assert report.read_bytes() == before
