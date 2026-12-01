import runpy
import subprocess
from pathlib import Path


def test_identity_covers_worktree_untracked_and_deleted_files(tmp_path):
    source_identity = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts/refresh_register_commit.py")
    )["source_identity"]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    source = tmp_path / "src"
    source.mkdir()
    tracked = source / "tracked.py"
    tracked.write_text("initial")
    subprocess.run(["git", "add", "src"], cwd=tmp_path, check=True)
    initial = source_identity(tmp_path)
    tracked.write_text("modified")
    assert source_identity(tmp_path) != initial
    added = source / "untracked.py"
    added.write_text("new")
    assert "src/untracked.py" in source_identity(tmp_path)
    tracked.unlink()
    assert "src/tracked.py" not in source_identity(tmp_path)
    web = tmp_path / "web/src"
    web.mkdir(parents=True)
    (web / "reader.tsx").write_text("a completed response")
    assert "web/src/reader.tsx" in source_identity(tmp_path)


def test_receipt_writer_refuses_an_existing_receipt_before_running_tests(tmp_path):
    root = Path(__file__).parents[1]
    main = runpy.run_path(str(root / "scripts/refresh_register_commit.py"))["main"]
    receipt = tmp_path / "existing.json"
    receipt.write_bytes(b"historical receipt bytes\r\n")
    assert main(["--output", str(receipt)]) == 1
    assert receipt.read_bytes() == b"historical receipt bytes\r\n"
