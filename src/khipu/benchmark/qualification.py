"""Explicit read-only deployment inspection; availability is not exercise admission."""

import platform

from ..operations import now
from .executor import LIVE_GATES


def inspect_deployments(reads, workspace):
    observed, unavailable = {}, []
    with reads.budget(10):
        for name, path in (
            ("identity", "/owner/identity"),
            ("health", "/health"),
            ("catalogue", "/capabilities"),
        ):
            try:
                value = reads.call("oida", path, limit=512 * 1024)
                if not isinstance(value, dict):
                    raise ValueError()
                observed[name] = value
            except Exception:
                unavailable.append(name)
    identity, health, catalogue = (observed.get(k, {}) for k in ("identity", "health", "catalogue"))
    engine = health.get("engine") if isinstance(health.get("engine"), dict) else {}
    bound = bool(
        workspace
        and identity.get("workspace_id") == workspace.get("id")
        and identity.get("generation") == workspace.get("generation")
    )
    models = engine.get("available_models", [])
    deployments = catalogue.get("deployments", [])
    # No paths, credentials, provider configuration, trial roots or raw health payloads.
    return {
        "contract": "khipu/eval-deployment-inspection/v1",
        "checked_at": now(),
        "workspace_bound": bound,
        "owner_reachable": health.get("ok") is True,
        "unavailable": unavailable,
        "catalogue_contract": catalogue.get("contract"),
        "engine_state": engine.get("state"),
        "device": engine.get("device"),
        "host_architecture": platform.machine(),
        "precision": "not_attested",
        "models": [
            {
                "name": str(m.get("name", ""))[:256],
                "kind": str(m.get("kind_hint", ""))[:80],
                "qualification": "available_files_only",
            }
            for m in models[:128]
            if isinstance(m, dict)
        ]
        if isinstance(models, list)
        else [],
        "registered_deployments": [
            {"id": str(d.get("id", ""))[:256], "qualification": "catalogued_only"}
            for d in deployments[:128]
            if isinstance(d, dict)
        ]
        if isinstance(deployments, list)
        else [],
        "qualified": False,
        "missing_evidence": list(LIVE_GATES),
        "physical_model_calls": 0,
        "spending_usd": 0,
        "neural_variability": "not_measured_no_qualified_live_execution",
    }
