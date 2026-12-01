"""Compatibility import for a former package name (the Centaur Listening Central, until 19 September 2026).

New code imports :mod:`khipu`. Legacy submodules resolve to the same module
objects, so locks, class identities and workspace state cannot diverge.
"""

import importlib
import importlib.abc
import importlib.util
import sys

from khipu import __path__ as _khipu_path
from khipu import __version__

__path__ = list(_khipu_path)
if __spec__ is not None:
    __spec__.submodule_search_locations = __path__

__all__ = ["__version__"]


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, canonical):
        self.canonical = canonical

    def create_module(self, spec):
        self.module = importlib.import_module(self.canonical)
        self.canonical_spec = self.module.__spec__
        return self.module

    def exec_module(self, module):
        # Import machinery assigns the alias spec even to an existing module.
        # Keep canonical reload/resource identity as well as shared globals.
        module.__spec__ = self.canonical_spec

    def get_code(self, fullname):
        if fullname != "listeningstackweb.server":
            raise ImportError(f"Use {self.canonical} for module execution")
        return compile(
            "from khipu.server import main\nmain()\n", "<legacy-listeningstackweb-cli>", "exec"
        )


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("listeningstackweb."):
            return None
        canonical = "khipu." + fullname.removeprefix("listeningstackweb.")
        spec = importlib.util.find_spec(canonical)
        if spec is None:
            return None
        return importlib.util.spec_from_loader(
            fullname,
            _AliasLoader(canonical),
            origin=spec.origin,
            is_package=spec.submodule_search_locations is not None,
        )


sys.meta_path.insert(0, _AliasFinder())
# Resource lookup must use the canonical package spec, not the shim directory.
sys.modules[__name__] = importlib.import_module("khipu")
