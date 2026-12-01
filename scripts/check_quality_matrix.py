"""Bind operation, ingress and private-read matrices to executed test receipts."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from khipu.operation_policy import OPERATIONS

BACKEND = {
    "operation_registry": [
        "tests.test_operation_policy.test_registry_covers_every_registered_owner_route"
    ],
    "ingress": [
        "tests.test_server.test_dashboard_is_loopback_only_and_public_only_mode_omits_it",
        "tests.test_server.test_tailscale_ingress_support",
        "tests.test_server.test_tailnet_origin_configuration_is_exact",
        "tests.test_server.test_tailnet_duplicate_authority_headers_are_rejected",
        "tests.test_operation_policy.test_unclassified_mutation_is_unavailable_even_if_a_route_is_added",
        "tests.test_operation_policy.test_stale_browser_generation_rejects_work_including_reads",
        "tests.test_operation_policy.test_cancellation_and_reads_still_work_through_tailnet_when_stopped",
    ],
    "owner_lifecycle": [
        "tests.test_owner_operations.test_owner_specific_stop_waits_for_settlement",
        "tests.test_owner_operations.test_routing_timeout_keeps_request_identity_and_restart_is_not_settlement",
        "tests.test_owner_operations.test_bad_async_identity_never_settles_or_cancels_another_job",
        "tests.test_transport.test_pause_stop_resume_cannot_revive_old_workers",
        "tests.test_transport.test_oida_cancel_receipt_is_not_worker_termination",
    ],
    "final_disclosure": [
        "tests.test_response_disclosure.test_typed_response_checks_latest_authority_without_json_reparse",
        "tests.test_response_disclosure.test_fallback_denies_revoked_or_unavailable_authority",
        "tests.test_response_disclosure.test_stream_bound_closes_producer_without_partial_disclosure",
    ],
    "revision": [
        "tests.test_routing.test_config_read_adds_the_revision",
        "tests.test_routing.test_config_mismatch_is_refused_with_a_reload_hint",
    ],
    "quality_isolation": [
        "tests.test_candidate_quality.test_candidate_environment_drops_credentials_owner_roots_and_injection",
        "tests.test_candidate_quality.test_candidate_runtime_guard_blocks_unowned_loopback_and_external_network",
    ],
}
FRONTEND = [
    "a stalled access check expires the retained copy independently of its fresh response",
    "failed revalidation clears immediately; a paused snapshot also expires",
    "binary exports carry workspace identity, bound bytes, and discard responses after a generation change",
    "record rows and a mounted inspector clear on withdrawal and hidden pages while filters survive",
    "completed execution detail keeps checking permissions and its open dialog clears",
    "memory cards and copied modal content clear while authored search survives",
    "shared telemetry expires during a stalled read and clears on hiding and generation change",
    "a frozen Monitor cannot hold a detached run beyond its original access lease",
    "research note hypotheses revalidate even while their parent job metadata remains readable",
    "Research clears on tab closure, suspends polls and freshly reads on return",
    "Research clears on section closure, suspends polls and freshly reads on return",
    "Research clears on page closure, suspends polls and freshly reads on return",
    "Research receipt withdrawal clears previously disclosed data",
    "Research workspace changes reject late private options and do not adopt former owner IDs",
    "Research connection loss clears receipts and reconnection performs a fresh read",
    "a late Research submission reply cannot install an ID in a new workspace",
    "History collection continuation keeps its revision and can recover from a changed graph",
    "runtime retries use bounded backoff, pause while hidden and recover on focus without overlaps",
    "build marker changes gate controls until an explicit file check; focus does not hash assets",
]


def passed_backend(root):
    counts = Counter()
    for case in root.iter("testcase"):
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            continue
        counts[case.get("classname", "") + "." + case.get("name", "").split("[", 1)[0]] += 1
    return counts


def passed_frontend(text):
    return set(re.findall(r"^ok \d+ - (.+?)(?: #.*)?$", text, re.M)) - set(
        re.findall(r"^ok \d+ - (.+?) # (?:SKIP|TODO).*$", text, re.M)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--frontend", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    passed = passed_backend(ET.parse(args.junit).getroot())
    frontend = passed_frontend(args.frontend.read_text())
    missing = [key for values in BACKEND.values() for key in values if not passed[key]]
    missing += [name for name in FRONTEND if name not in frontend]
    work = sum(
        op.admission + sum(effect == "work" for _, effect in op.variants) for op in OPERATIONS
    )
    local = sum(op.local_only for op in OPERATIONS)
    expected = {
        "tests.test_operation_policy.test_every_work_entry_refuses_before_owner_io": work * 3,
        "tests.test_operation_policy.test_sensitive_controls_refuse_before_any_owner_call": local
        * 2,
    }
    missing += [key for key, count in expected.items() if passed[key] != count]
    if missing:
        raise SystemExit("Missing/failed/skipped matrix evidence: " + ", ".join(missing))
    result = {
        "contract": "khipu/verification-matrices/v1",
        "operations": [asdict(op) for op in OPERATIONS],
        "operation_denial_cases": {
            key: {"expected": count, "passed": passed[key]} for key, count in expected.items()
        },
        "backend": {group: {key: passed[key] for key in keys} for group, keys in BACKEND.items()},
        "private_read_frontend": {name: "passed" for name in FRONTEND},
        "scope": "Executed fixture tests bound to this candidate; no browser, live-owner, model, physical or release claim",
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"Qualified {len(OPERATIONS)} operation rows, {sum(expected.values())} denial cases and {len(FRONTEND)} private-read/recovery behaviors"
    )


if __name__ == "__main__":
    main()
