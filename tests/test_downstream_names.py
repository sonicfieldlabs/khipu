"""Names another program imports from Khipu's source.

A downstream consumer runs Khipu from a sibling checkout and imports these names directly. They
are not a published interface; this test makes moving or renaming one a deliberate act, so the
consumer can be changed with it.
"""

import importlib

import pytest

NAMES = {
    "khipu": ["__version__"],
    "khipu.control": ["RunService", "Start"],
    "khipu.listening": ["build_router"],
    "khipu.source_inputs": ["owner_request"],
    "khipu.operations": ["owner_deadline"],
    "khipu.source_registry": [
        "Refused",
        "Registry",
        "Source",
        "find",
        "load",
        "publishable",
        "require",
    ],
    "khipu.station_publication": ["PublicationError", "verify_publication"],
}


@pytest.mark.parametrize(("module", "names"), sorted(NAMES.items()))
def test_downstream_names_are_importable(module, names):
    loaded = importlib.import_module(module)
    missing = [name for name in names if not hasattr(loaded, name)]
    assert not missing, f"{module} no longer has {missing}"
