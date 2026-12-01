"""Candidate-only pytest adjustment for the explicitly tested default-root resolver."""

import pytest


@pytest.fixture(autouse=True)
def default_workspace_root(monkeypatch, request):
    if request.node.name == "test_workspace_migration_plan_is_read_only":
        monkeypatch.delenv("KHIPU_WORKSPACES", raising=False)
