"""Capabilities as dimensions, not one linear state (`centaur/capability-state/v1`).

Status: reference/fixture projection, not integrated into the live capability
catalog or admission. Runtime availability comes from owners and operation policy.

Finding P1-04. Catalogued, provisioned, resident, qualified, admitted and used
were treated as rungs of one ladder, so a model that was any of them was quietly
treated as the others. They are independent:

* A loaded model can be unloaded without losing its historical qualification.
  Qualification is a record of a test that happened; unloading does not un-happen
  it.
* A cloud model need not be locally installed, and never will be.
* Admission is a policy decision about a *requested action*, not the last rung of
  installation. A perfectly installed, loaded, qualified model can be refused.
* Historical use is the strongest claim of all and the least inferable: it must
  come from an operation receipt naming the exact deployment, never from
  catalogue membership and never from a fuzzy model-name match.

Every dimension carries the moment it was observed. A capability answer without a
timestamp names no subject, because the answer changes while you read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

CONTRACT = "centaur/capability-state/v1"

DIMENSIONS = (
    "catalogue",
    "provisioning",
    "runtime",
    "qualification",
    "admission",
    "historical_use",
)


@dataclass(frozen=True)
class Dimension:
    """One answer, what it was read from, and when."""

    state: str
    basis: str
    observed_at: str

    def as_dict(self) -> dict:
        return {"state": self.state, "basis": self.basis, "observed_at": self.observed_at}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def from_owner_entry(entry: dict, *, observed_at: str | None = None) -> dict:
    """Project one owner-reported model onto the six dimensions.

    The owner's own flags — ``catalogued``, ``installed``, ``loaded``,
    ``available``, ``qualification_level`` — are read, kept apart, and never
    combined into a single verdict. Where the owner says nothing, the dimension
    is ``unknown``: that is an answer, and a more useful one than a guess.
    """
    when = observed_at or _now()

    def dimension(state: str, basis: str) -> dict:
        return Dimension(state=state, basis=basis, observed_at=when).as_dict()

    catalogued = entry.get("catalogued")
    installed = entry.get("installed")
    loaded = entry.get("loaded")
    available = entry.get("available")
    qualification = entry.get("qualification_level")
    deployment = entry.get("audio_model") or {}

    if catalogued is None:
        catalogue = dimension("unknown", "the owner reports no catalogue membership")
    else:
        catalogue = dimension(
            "catalogued" if catalogued else "not_catalogued",
            "owner field `catalogued`",
        )

    if installed is None:
        # Not a defect. A cloud deployment is never locally installed and the
        # question does not apply to it.
        provisioning = dimension(
            "not_applicable_or_unknown",
            "the owner reports no local installation state; a remote deployment has none to report",
        )
    else:
        provisioning = dimension(
            "installed" if installed else "not_installed", "owner field `installed`"
        )

    runtime = dimension(
        "loaded" if loaded else ("not_loaded" if loaded is not None else "unknown"),
        "owner field `loaded`, true only at the observation time above",
    )

    if qualification:
        # The owner's word is carried, not translated. "local_runtime_detected"
        # is a detection, not a qualification against a fixture, and flattening
        # it to "qualified" would manufacture evidence.
        qualification_dim = dimension(
            str(qualification),
            "owner field `qualification_level`, in the owner's own vocabulary; "
            "a detection is not a fixture-backed qualification",
        )
    else:
        qualification_dim = dimension("unqualified", "the owner states no qualification level")

    if available is None:
        admission = dimension("unknown", "the owner states no availability")
    else:
        admission = dimension(
            "available_for_request" if available else "unavailable_for_request",
            "owner field `available`; this answers a request, not an installation, "
            "and can differ per action, rights and budget",
        )

    # Never inferred. Only an operation receipt naming this exact deployment can
    # fill this in, and nothing here has one.
    historical_use = dimension(
        "not_established_here",
        "historical use comes only from an operation receipt naming the exact "
        "deployment; catalogue membership and model-name similarity do not "
        "establish it",
    )

    return {
        "contract": CONTRACT,
        "model_id": entry.get("id"),
        "deployment": {
            "provider_id": deployment.get("provider_id"),
            "model_id": deployment.get("model_id"),
            "deployment_id": deployment.get("deployment_id"),
        }
        if deployment
        else None,
        "dimensions": {
            "catalogue": catalogue,
            "provisioning": provisioning,
            "runtime": runtime,
            "qualification": qualification_dim,
            "admission": admission,
            "historical_use": historical_use,
        },
        "note": (
            "Six independent answers, each with the moment it was read. They are "
            "not rungs of a ladder: unloading a model does not withdraw a "
            "qualification it earned, a cloud model is never locally installed, "
            "and admission is a decision about a requested action rather than the "
            "end of installation."
        ),
    }


def record_historical_use(deployment_id: str, operation_id: str, *, receipt: str) -> dict:
    """The only way the historical-use dimension is ever filled in.

    Requires the exact deployment identity and the operation that used it, plus
    the receipt that says so. There is deliberately no variant of this that
    accepts a model name.
    """
    if not deployment_id or not operation_id or not receipt:
        raise ValueError(
            "historical use needs an exact deployment id, the operation that used "
            "it, and the receipt that records it. A model name is not enough, and "
            "nothing here will accept one."
        )
    return Dimension(
        state="used",
        basis=f"operation {operation_id} used deployment {deployment_id}; receipt {receipt}",
        observed_at=_now(),
    ).as_dict()
