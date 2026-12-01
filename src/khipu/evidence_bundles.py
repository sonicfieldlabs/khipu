"""Compatibility entry point for the historical evidence-bundle fixture.

Runtime evidence and permission belong to Oída. The unchanged implementation is
isolated under khipu.compat; the old import and deprecation warning are retained.
"""

from .compat import evidence_bundles as _fixture
from .compat.evidence_bundles import (
    BUNDLE_CONTRACT as BUNDLE_CONTRACT,
)
from .compat.evidence_bundles import (
    MAX_ITEMS as MAX_ITEMS,
)
from .compat.evidence_bundles import (
    MAX_TEXT as MAX_TEXT,
)
from .compat.evidence_bundles import (
    build_bundle as build_bundle,
)


def __getattr__(name):
    return getattr(_fixture, name)
