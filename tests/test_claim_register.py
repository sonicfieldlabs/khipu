"""The register may not claim more than the repository can show.

Version 1 of ``src/khipu/data/claim-capabilities.json`` asserted that every entry
was ``reproduced_verified`` and ``verified_reproducible`` with ``open_gap:
none``, and the test asserted the same three constants back. Both named
fixtures and execution identifiers that existed nowhere in the tree. These
tests check evidence instead of restating a verdict: each state an entry claims
must be accompanied by the thing that would make it true.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REGISTER = ROOT / "src/khipu/data/claim-capabilities.json"

REQUIRED = {
    "claim_capability_id",
    "capability_name",
    "owner",
    "paper_reference",
    "source_implementation_path",
    "source_symbols",
    "routes",
    "implementation_state",
    "test_state",
    "tests",
    "runtime_state",
    "runtime_acceptance_record",
    "publication_level",
    "scope_limitations",
    "open_gap",
}

LEVELS = ("inspectable", "replayable", "rerunnable", "reproducible_result")


@pytest.fixture(scope="module")
def register():
    return json.loads(REGISTER.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def entries(register):
    return register["entries"]


def test_register_declares_its_contract_and_head_commit(register):
    assert register["contract"] == "centaur/claim-capability-register/v2"
    assert register["head_commit"] is None or re.fullmatch(r"[0-9a-f]{40}", register["head_commit"])
    if register["head_commit"] is None:
        assert all(
            e["test_state"] in {"specified_not_run", "untested"}
            and e["runtime_state"] == "not_runtime_qualified"
            for e in register["entries"]
        )


def test_every_entry_has_the_required_fields_and_a_unique_id(entries):
    assert len(entries) >= 10
    seen = set()
    for entry in entries:
        missing = REQUIRED - set(entry)
        assert not missing, f"{entry.get('claim_capability_id')} is missing {sorted(missing)}"
        assert entry["claim_capability_id"] not in seen
        seen.add(entry["claim_capability_id"])


def test_implemented_in_source_means_the_symbols_are_in_the_file(entries):
    for entry in entries:
        if entry["implementation_state"] == "absent":
            continue
        recorded = entry["source_implementation_path"]
        # The register is dated evidence and keeps the source path it verified.
        # Khipu's package rename is an explicit relocation, not a restamp.
        current = recorded.replace("src/listeningstackweb/", "src/khipu/", 1)
        path = ROOT / current
        assert path.exists(), f"{entry['claim_capability_id']}: {path} does not exist"
        text = path.read_text(encoding="utf-8")
        for symbol in entry["source_symbols"]:
            assert symbol in text, f"{entry['claim_capability_id']}: {symbol!r} not in {path}"


def test_unit_tested_means_every_named_test_exists(entries):
    for entry in entries:
        if entry["test_state"] == "untested":
            assert not entry["tests"], f"{entry['claim_capability_id']} is untested but names tests"
            continue
        assert entry["tests"], f"{entry['claim_capability_id']} claims unit_tested with no tests"
        for node in entry["tests"]:
            file_part, _, func = node.partition("::")
            path = ROOT / file_part
            assert path.exists(), f"{entry['claim_capability_id']}: no such test file {file_part}"
            assert f"def {func}(" in path.read_text(encoding="utf-8"), (
                f"{entry['claim_capability_id']}: {node} does not exist"
            )


def test_runtime_qualified_requires_a_dated_acceptance_record(entries):
    """A unit test is not a runtime. Claiming one needs a record that exists."""
    for entry in entries:
        record = entry["runtime_acceptance_record"]
        if entry["runtime_state"] == "runtime_qualified":
            assert record, f"{entry['claim_capability_id']} is runtime_qualified with no record"
            assert (ROOT / record).exists(), (
                f"{entry['claim_capability_id']}: {record} does not exist"
            )
        else:
            assert entry["runtime_state"] == "not_runtime_qualified"
            assert record is None, (
                f"{entry['claim_capability_id']} names an acceptance record but does not claim one"
            )


def test_the_note_and_the_entries_tell_the_same_story(register, entries):
    """Until 15 Sept this asserted that nothing was runtime_qualified, which was
    true and became false the moment a session qualified something. The rule it
    stood for is the durable one: the prose at the top may not describe a state
    the rows contradict."""
    note = register["note"]
    qualified = [e for e in entries if e["runtime_state"] == "runtime_qualified"]
    if not qualified:
        assert "runtime_qualified" in note and "No entry" in note, (
            "nothing is qualified; the note should say so"
        )
        return
    assert "runtime_qualified" in note, "entries are qualified; the note is silent"
    assert "No entry is runtime_qualified" not in note, (
        f"the note denies what {len(qualified)} entries claim"
    )


def test_a_qualified_entry_points_at_a_record_that_discusses_it(entries):
    """An acceptance record that does not mention the capability is not a record
    of it. This is what stops one session's note from qualifying everything."""
    for entry in entries:
        if entry["runtime_state"] != "runtime_qualified":
            continue
        text = (ROOT / entry["runtime_acceptance_record"]).read_text(encoding="utf-8")
        subject = entry["claim_capability_id"].split("-", 2)[-1].replace("-", " ").lower()
        head = subject.split()[0]
        assert head in text.lower(), (
            f"{entry['claim_capability_id']}: {entry['runtime_acceptance_record']} "
            f"never mentions {head!r}"
        )


def test_publication_level_is_one_of_the_papers_four_and_is_earned(entries):
    for entry in entries:
        level = entry["publication_level"]
        assert level in LEVELS, f"{entry['claim_capability_id']}: {level!r} is not one of {LEVELS}"
        if level in ("rerunnable", "reproducible_result"):
            assert entry["runtime_state"] == "runtime_qualified", (
                f"{entry['claim_capability_id']} claims {level} without a qualified runtime"
            )


def test_states_are_distinct_across_the_register(entries):
    """The version 1 failure: ten entries, one verdict, repeated."""
    gaps = [e["open_gap"] for e in entries]
    assert any(g is not None for g in gaps), (
        "no entry reports a gap; the register is asserting again"
    )
    assert len({e["scope_limitations"] for e in entries}) == len(entries), (
        "two entries share a scope limitation verbatim"
    )


def test_an_open_gap_is_prose_or_absent_not_the_string_none(entries):
    for entry in entries:
        gap = entry["open_gap"]
        assert gap is None or (
            isinstance(gap, str) and gap.strip() and gap.strip().lower() != "none"
        ), f"{entry['claim_capability_id']}: open_gap should be prose or null, got {gap!r}"


def test_no_entry_names_a_fixture_or_execution_id_that_does_not_exist(entries):
    """Version 1 named ten fixtures and ten execution ids; none were in the tree."""
    for entry in entries:
        for key in ("fixture_data_identity", "execution_ids"):
            assert key not in entry, (
                f"{entry['claim_capability_id']} carries {key}; a receipt-backed identity belongs "
                "in an acceptance record, not in an asserted register field"
            )


def test_routes_named_by_the_register_are_served_by_the_app(entries):
    """Owner routes only exist when owners are configured, so configure them."""
    from khipu.server import create_app

    app = create_app(
        owner_urls={
            "oida": "http://127.0.0.1:5191",
            "akousmata": "http://127.0.0.1:5190",
            "germ": "http://127.0.0.1:5192",
        }
    )

    def paths(router):
        """Included routers appear as _IncludedRouter with no path of their own."""
        found = set()
        for route in getattr(router, "routes", []):
            path = getattr(route, "path", None)
            if path:
                found.add(path)
            inner = getattr(route, "original_router", None)
            if inner is not None:
                found |= paths(inner)
        return found

    served = paths(app)
    for entry in entries:
        for route in entry["routes"]:
            assert route in served, f"{entry['claim_capability_id']}: {route} is not served"


def test_the_code_has_not_changed_since_the_register_was_verified(register):
    """Verify current working bytes without rewriting the historical register."""
    import hashlib
    import runpy

    verifier = runpy.run_path(str(ROOT / "scripts/refresh_register_commit.py"))
    import os

    supplied = os.environ.get("KHIPU_CLAIM_VERIFICATION_RECEIPT")
    if not supplied:
        assert register["head_commit"] is None
        assert all(
            e["test_state"] in {"specified_not_run", "untested"} for e in register["entries"]
        )
        return
    path = Path(supplied)
    assert not path.resolve().is_relative_to(ROOT.resolve())
    assert path.is_file(), "Run scripts/refresh_register_commit.py to reverify source claims"
    receipt = json.loads(path.read_text())
    assert receipt["contract"] == "centaur/claim-source-verification/v3"
    assert (
        receipt["historical_register_sha256"] == hashlib.sha256(REGISTER.read_bytes()).hexdigest()
    )
    assert receipt["files"] == verifier["source_identity"](), (
        "Source/test drift: run scripts/refresh_register_commit.py"
    )
    assert receipt["skipped_cases"] == 0 and receipt["passed_cases"] > 0
    assert receipt["tests"] == sorted(
        {node for entry in register["entries"] for node in entry["tests"]}
    )
    assert receipt["runtime_qualification"] == "not_requalified"


def test_a_temporary_buffer_is_never_replayable(entries):
    """replayable means a retained media object can be played again. A buffer
    retains none. This was wrong once and would be wrong again quietly."""
    for entry in entries:
        if (
            "TEMP-BUFFER" in entry["claim_capability_id"]
            or "DO-NOT-PRESERVE" in entry["claim_capability_id"]
        ):
            assert entry["publication_level"] == "inspectable", entry["claim_capability_id"]


# --- v30 Phase 1, step 19: semantic validation (finding P1-06) --------------
#
# Version 2 fixed "ten entries, one verdict". It did not stop an entry from
# holding one state in a state field and denying it in prose. CAP-001 was
# runtime_qualified with an open_gap reading "No runtime qualification ...";
# CAP-010 said no publication-case exporter existed months after C6 shipped it.
# Both passed every test above, because no test read the two together.

_DENIES_RUNTIME = (
    "no runtime qualification",
    "not runtime qualified",
    "not runtime-qualified",
    "no runtime-qualified",
    "has not run",
    "c5 has not run",
)


def test_an_open_gap_never_denies_a_state_the_same_entry_holds(entries):
    """An entry may not be runtime_qualified and say in prose that it is not.

    The gap field is for what is still missing, not for stale text left behind
    when a state was raised."""
    for entry in entries:
        gap = (entry["open_gap"] or "").lower()
        if entry["runtime_state"] != "runtime_qualified":
            continue
        for phrase in _DENIES_RUNTIME:
            assert phrase not in gap, (
                f"{entry['claim_capability_id']} is runtime_qualified but its "
                f"open_gap says {phrase!r}. Narrow the gap to what is genuinely "
                "still missing, or lower the state."
            )


def test_an_open_gap_does_not_call_a_shipped_contract_absent(entries, register):
    """CAP-010 said 'No publication-case exporter yet' while the exporter sat in
    scripts/ declaring centaur/publication-case/v1. A gap that names a missing
    thing must be checked against the tree, exactly like a named test or symbol."""
    scripts = ROOT / "scripts"
    shipped = {
        "publication-case exporter": scripts / "export_publication_case.py",
        "history exporter": scripts / "export_history.py",
    }
    for entry in entries:
        gap = (entry["open_gap"] or "").lower()
        for name, path in shipped.items():
            if not path.exists():
                continue
            claim = f"no {name.split()[0]}-case exporter yet" if "publication" in name else None
            if claim and claim in gap:
                raise AssertionError(
                    f"{entry['claim_capability_id']}: open_gap calls the {name} "
                    f"absent, but {path.relative_to(ROOT)} exists. A gap naming a "
                    "missing artifact is a checkable claim."
                )


def test_the_head_commit_note_describes_the_test_that_guards_it(register):
    """The note is read by people deciding whether to regenerate the field. It
    said the test asserts equality with HEAD. The test does not; it permits a
    later commit that leaves src/ and scripts/ alone. A note that overstates its
    own guard invites a pointless regeneration and hides the real rule."""
    note = register["head_commit_note"].lower()
    assert "asserts it equals head" not in note, (
        "head_commit_note claims the test asserts equality with HEAD. "
        "test_the_code_has_not_changed_since_the_register_was_verified compares "
        "src/ and scripts/ between the verified commit and HEAD instead."
    )
    assert "src" in note and "scripts" in note, (
        "head_commit_note should say what the test actually compares: src/ and scripts/."
    )
