"""Documentation may not describe a route or a contract the code does not have.

C4, item M3. `docs/contracts.md` is written from the code; this keeps it that
way, so a route that is renamed or removed fails here instead of surviving as
a sentence a reader would trust.
"""

import re
from pathlib import Path

import pytest

from khipu.server import create_app
from khipu.workspace import WorkspaceRegistry

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "docs" / "contracts.md", ROOT / "README.md"]

ROUTE = re.compile(r"/api/owner/[A-Za-z0-9/{}_-]+")
CONTRACT = re.compile(r"`(centaur/[a-z0-9-]+/v[0-9]+(?:\.[0-9]+)*)`")


def _served(tmp_path):
    value = WorkspaceRegistry(tmp_path / "operator", tmp_path / "global-trial")
    value.ensure_defaults()
    context = value.publish_active("testing", generation="g1")
    app = create_app(
        owner_urls={
            "oida": "http://127.0.0.1:5191",
            "akousmata": "http://127.0.0.1:5190",
            "germ": "http://127.0.0.1:5192",
        },
        workspace_registry=value,
        workspace_context=context,
    )

    def paths(router):
        found = set()
        for route in getattr(router, "routes", []):
            path = getattr(route, "path", None)
            if path:
                found.add(path)
            inner = getattr(route, "original_router", None)
            if inner is not None:
                found |= paths(inner)
        return found

    return paths(app)


def _normalise(path):
    """Parameter names are the code's business; the shape is the contract."""
    return re.sub(r"\{[^}]+\}", "{}", path.rstrip(".,;:`)"))


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    return {_normalise(p) for p in _served(tmp_path_factory.mktemp("docs"))}


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_every_owner_route_named_in_the_docs_is_served(doc, served):
    named = sorted(set(ROUTE.findall(doc.read_text(encoding="utf-8"))))
    if doc.name == "contracts.md":
        assert named, "contracts.md names no owner routes; has the doc moved?"
    missing = [n for n in named if _normalise(n) not in served]
    assert not missing, f"{doc.name} names routes the app does not serve: {missing}"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_every_centaur_contract_named_in_the_docs_appears_in_the_source(doc):
    named = sorted(set(CONTRACT.findall(doc.read_text(encoding="utf-8"))))
    # Contracts live in scripts/ as well as src/: the exporters and the
    # supervisor declare their own.
    source = "\n".join(
        p.read_text(encoding="utf-8")
        for folder in ("src", "scripts")
        for p in (ROOT / folder).rglob("*.py")
    ) + "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "web" / "src").rglob("*.ts*"))
    missing = [n for n in named if n not in source]
    assert not missing, f"{doc.name} names contracts absent from the source: {missing}"


#: Since 23 September 2026 "Listening Station" also names a player (docs/naming.md).
#: A living line may use the words only in a form that names that player or the
#: separate replay article, never for Khipu itself. On 25 September the player became
#: Khipu's own Station page, so "separate Listening Station" no longer describes it
#: and is no longer a permitted form; "Listening Station page" is.
STATION_FORMS = (
    "Listening Station player",
    "Listening Station page",
    "Listening Station contracts",
    "Listening Station sharing",
)


def test_the_docs_do_not_call_the_local_system_a_station():
    """The rename is C7; this keeps living documents from drifting back."""
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "until 14 September 2026" in line:
                continue
            assert "Centaur Listening Station" not in line, (
                f"{doc.name}: {line.strip()[:90]!r} uses the retired name"
            )
            if "Listening Station" in line:
                assert any(form in line for form in STATION_FORMS), (
                    f"{doc.name}: {line.strip()[:90]!r} calls the local system a Station"
                )


def test_every_contract_in_the_code_is_documented():
    """M3 ran one way: a doc may not name a contract the code lacks. This is the
    other way, so a contract added to the code arrives documented or fails."""
    in_code = set()
    for folder in ("src", "scripts"):
        for path in (ROOT / folder).rglob("*.py"):
            in_code |= set(
                re.findall(
                    r"centaur/[a-z0-9-]+/v[0-9]+(?:\.[0-9]+)*", path.read_text(encoding="utf-8")
                )
            )
    documented = set(
        re.findall(
            r"centaur/[a-z0-9-]+/v[0-9]+(?:\.[0-9]+)*",
            (ROOT / "docs" / "contracts.md").read_text(encoding="utf-8"),
        )
    )
    missing = sorted(in_code - documented)
    assert not missing, f"contracts in code with no entry in docs/contracts.md: {missing}"
    phantom = sorted(documented - in_code)
    assert not phantom, f"contracts documented but absent from the code: {phantom}"


def test_no_living_document_contradicts_the_register():
    """The overview said nothing was runtime-qualified after two entries were.
    A living doc may describe the register; it may not state its opposite.
    Dated records are exempt and are expected to carry an addendum instead."""
    import json

    register = json.loads(
        (ROOT / "src/khipu/data/claim-capabilities.json").read_text(encoding="utf-8")
    )
    qualified = [e for e in register["entries"] if e["runtime_state"] == "runtime_qualified"]
    living = [
        ROOT / "README.md",
        ROOT / "docs" / "contracts.md",
        ROOT / "docs" / "naming.md",
        ROOT / "docs" / "examples.md",
    ]
    denial = re.compile(
        r"nothing (here )?is runtime[- ]qualified|no entry is runtime_qualified|none of these is runtime-qualified",
        re.I,
    )
    for doc in living:
        text = doc.read_text(encoding="utf-8")
        if qualified:
            assert not denial.search(text), (
                f"{doc.name} denies runtime qualification while {len(qualified)} entries hold it"
            )
