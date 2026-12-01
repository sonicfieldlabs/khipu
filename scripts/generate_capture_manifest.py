#!/usr/bin/env python3
"""Generate Oída's capture-source manifest for a workspace from the packaged radio catalogue.

Khipu does not decide what may be captured. Oída does, from a manifest the
operator writes into the workspace and loads through ``OIDA_CAPTURE_SOURCES``.
This script turns the packaged ``centaur/radio-catalog/v1`` catalogue into that
manifest so the stations an operator already has are admissible sources rather
than names in a list.

New entries without `--attestation-file` keep consent unknown. Every admitted
new entry carries the supplied operator attestation and that station's own terms, and Oída validates each one
against its strict ``CaptureSource`` model before accepting it.

Usage:
    python3 scripts/generate_capture_manifest.py --workspace-oida <dir> [--probe]
                                                 [--dry-run] [--remove-research-sample <id> ...]
                                                 [--research-sample <id> ...
                                                  --research-attestation-file <path>
                                                  [--research-ttl-seconds <n>]]

``--research-sample`` opts named stations in to Oída's research samples: when such a
station is listened to under ``preserve``, Oída keeps the exact input the model heard,
local only, for the TTL (at most 30 days), and deletes it with a receipt. The opt-in
needs the operator's own attestation, read from a file and written verbatim into each
opted-in entry; this script never supplies one.

``--probe`` performs one bounded HTTP request per station to learn its codec and
content type and to record whether it currently resolves. It is an explicit
operator action, never a side effect of startup. For an existing registration it
updates only the observed format basis; it cannot grant consent or change retention.
Use --dry-run to preview the semantic diff before writing a manifest.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

CONTRACT = "oida/capture-sources/v1"
MAX_SOURCES = 64  # Oída's own bound; see oida/source_capture.py load_capture_sources
MAX_MANIFEST_BYTES = 128 * 1024
DEFAULT_MAX_SECONDS = 30.0
RESEARCH_TTL_MAX = 30 * 24 * 3600  # Oída's bound; see oida/source_capture.py ResearchPolicy
LEASE_MAX_SECONDS = 1800  # Oída's bound; see oida/source_capture.py LeasePolicy

# Declared bounds, not measurements. Oída renames this pair to ``format_limits``
# for public radio and checks the actual decoded format at capture time; it never
# resamples. Broadcasters stream at 44.1 kHz or 48 kHz: the bound covers both. Until
# 30 October 2026 it was 44.1 kHz, which refused every 48 kHz station (FIP among them).
DECLARED_SAMPLE_RATE = 48000
DECLARED_CHANNELS = 2
# Bounds this generator declared before. An entry that still carries one is revised to
# the current declaration; any other bound is the operator's and is kept as written.
PREVIOUS_DECLARED_BOUNDS = frozenset({(44100, 2)})

# New registrations require operator-supplied attestation; no embedded consent.


def catalogue() -> list[dict]:
    """The stations Oída may be asked to capture: those whose terms do not refuse analysis."""
    from khipu.source_inputs import ANALYSABLE

    return list(ANALYSABLE)


def probe(station: dict) -> dict:
    """One bounded request. Returns catalogue fields; never raises."""
    from khipu.public_fetch import PublicFetcher

    found = {
        "codec": station.get("codec"),
        "content_type": station.get("content_type"),
        "final_url": station.get("final_url"),
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "check_status": "failed",
    }
    try:
        result = PublicFetcher().get(station["url"], limit=64 * 1024, stream_seconds=3)
    except Exception as exc:  # a station that refuses us is a fact, not an error
        found["notes_probe"] = f"{type(exc).__name__}: {exc}"[:200]
        return found
    content_type = (getattr(result, "content_type", None) or "").split(";")[0].strip()
    found["content_type"] = content_type or None
    found["final_url"] = getattr(result, "url", None) or station["url"]
    found["codec"] = {
        "audio/mpeg": "mp3",
        "audio/aac": "aac",
        "audio/aacp": "aac",
        "application/ogg": "ogg",
        "audio/ogg": "ogg",
        "audio/flac": "flac",
        "audio/wav": "wav",
    }.get(content_type)
    found["check_status"] = "ok" if getattr(result, "data", b"") else "failed"
    return found


def source_entry(
    station: dict, *, durable: bool, research: dict | None = None, attestation: str | None = None
) -> dict:
    conditions = (station.get("source_conditions") or "").strip()
    rights = (station.get("rights_ref") or station.get("website") or "").strip()
    consent_ref = " · ".join(part for part in (attestation, conditions, rights) if part)
    if attestation is not None and (not attestation.strip() or len(consent_ref) > 512):
        raise SystemExit(
            "operator attestation and source terms must fit the 512-character consent reference"
        )
    resolves = bool(attestation) and station.get("check_status") in {"ok", "unchecked"}
    entry = {
        "id": station["id"],
        "adapter": "radio",
        "input": station["url"],
        "sample_rate": DECLARED_SAMPLE_RATE,
        "channels": DECLARED_CHANNELS,
        "max_seconds": DEFAULT_MAX_SECONDS,
        "producer_id": f"world-radio-{station['id']}",
        # A station the probe could not reach is admitted as a candidate, not as a
        # ready source: Oída refuses capture unless consent is granted.
        "consent": "granted" if resolves else "unknown",
        "consent_ref": consent_ref[:512],
        "apparatus": {
            "status": "partially-known",
            "station": station["name"],
            "location": station.get("location") or "",
            "region": station.get("region") or "",
            "sampled_format_basis": (
                f"probed {station['checked_at']}"
                # The registry dates its reading of the terms too; only a probe is a probe.
                if station.get("checked_at") and station.get("check_status") != "unchecked"
                else "declared bound; stream not probed"
            ),
            "capture_bandwidth": "unknown",
            "terms": conditions or "Review station terms before capture.",
        },
        "network_policy": "public_radio",
        "retention": "temp_only",
    }
    if research is not None:
        entry["retention"] = "research_sample"
        entry["research"] = dict(research)
    if durable:
        # Oída couples the two today: a public_radio source must be temp_only
        # (oida/source_capture.py, CaptureSource.bounded). Permitting a durable
        # copy while keeping the guarded public fetch is an owner change, not one
        # Khipu may make by writing a different manifest.
        raise SystemExit(
            "Durable radio retention is not available through this manifest.\n"
            "Oída requires network_policy 'public_radio' to be temp_only, and that "
            "policy is what routes the stream through its guarded public fetcher.\n"
            "Decoupling retention from the network policy is a change in the oida "
            "repository.\n"
            "To keep the exact listened input for local research instead, use "
            "--research-sample with --research-attestation-file."
        )
    return entry


def lease_policy(station_id: str) -> dict | None:
    """Oída's `lease` block for a station whose terms, as the registry reads them, allow a heard
    window to be held for a while; None for every other station."""
    from khipu.source_registry import allowed, find

    source = find(station_id)
    if source is None or source.rights is None or not allowed(source, "temporary_recording")[0]:
        return None
    basis = (
        f"{source.rights.basis[:800]} Terms read {source.rights.checked_at} "
        "(Khipu's source registry, khipu/sources/v3)."
    )
    return {"basis": basis[:1024], "max_seconds": LEASE_MAX_SECONDS}


def refused_by_terms(entry: dict) -> str | None:
    """Why a radio already in the manifest may no longer be captured, or None."""
    from khipu.source_inputs import refusal

    if entry.get("adapter") != "radio":
        return None
    return refusal(entry.get("id"), entry.get("input"))


def build(
    stations: list[dict],
    preserved: list[dict],
    *,
    leases: bool = False,
    durable: bool = False,
    research: dict | None = None,
    research_ids: frozenset[str] = frozenset(),
    remove_research_ids: frozenset[str] = frozenset(),
    update_probe: bool = False,
    attestation: str | None = None,
) -> dict:
    if research_ids & remove_research_ids:
        raise SystemExit("cannot opt in and remove the same station")
    if research_ids and research is None:
        raise SystemExit("research opt-in requires an attestation policy")
    unknown = (research_ids | remove_research_ids) - {s["id"] for s in stations}
    if unknown:
        raise SystemExit(f"not in the catalogue: {', '.join(sorted(unknown))}")
    if len({station["id"] for station in stations}) != len(stations):
        raise SystemExit("duplicate catalogue source ids")
    existing = {entry["id"]: entry for entry in preserved}
    if len(existing) != len(preserved):
        raise SystemExit("duplicate source ids in existing manifest")
    sources = []
    for station in stations:
        if refused_by_terms({"adapter": "radio", "id": station["id"], "input": station.get("url")}):
            # A station Khipu refuses for its terms is not captured, so it takes no place in
            # Oída's 64 (the catalogue still lists it, with the reason).
            continue
        generated = source_entry(
            station,
            durable=durable,
            attestation=attestation if station["id"] not in existing else None,
        )
        previous = existing.get(station["id"])
        if previous is not None and previous.get("adapter") != "radio":
            raise SystemExit(f"catalogue id collides with non-radio source: {station['id']}")
        entry = copy.deepcopy(previous if previous is not None else generated)
        if (entry.get("sample_rate"), entry.get("channels")) in PREVIOUS_DECLARED_BOUNDS:
            entry["sample_rate"], entry["channels"] = DECLARED_SAMPLE_RATE, DECLARED_CHANNELS
        if update_probe and previous is not None:
            # Refresh observations only. A probe cannot grant consent or change policy.
            entry.setdefault("apparatus", {})["sampled_format_basis"] = generated["apparatus"][
                "sampled_format_basis"
            ]
        if station["id"] in research_ids:
            entry["retention"] = "research_sample"
            entry["research"] = dict(research)
        if station["id"] in remove_research_ids:
            entry["retention"] = "temp_only"
            entry.pop("research", None)
        if leases:
            # Needs an Oída that holds window leases; an older one refuses the unknown field.
            policy = lease_policy(station["id"])
            if policy is not None:
                entry["lease"] = policy
            else:
                entry.pop("lease", None)
        sources.append(entry)
    catalogue_ids = {s["id"] for s in sources}
    for entry in preserved:
        if entry.get("id") in catalogue_ids:
            continue
        reason = refused_by_terms(entry)
        if reason:
            # A radio whose terms, since read, do not allow capture leaves the manifest.
            print(f"  removed {entry.get('id')}: {reason}", file=sys.stderr)
            continue
        sources.append(entry)
    if len(sources) > MAX_SOURCES:
        raise SystemExit(
            f"{len(sources)} sources exceeds Oída's bound of {MAX_SOURCES}. "
            "Reduce the catalogue or remove unused registrations."
        )
    manifest = {"contract": CONTRACT, "sources": sources}
    encoded = json.dumps(manifest, indent=2, ensure_ascii=False).encode()
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise SystemExit(f"manifest is {len(encoded)} bytes; Oída accepts {MAX_MANIFEST_BYTES}")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace-oida",
        required=True,
        help="the workspace's Oída directory, the one OIDA_DATA_DIR points at",
    )
    parser.add_argument(
        "--remove-research-sample",
        action="append",
        default=[],
        metavar="ID",
        help="explicitly remove a station research opt-in",
    )
    parser.add_argument("--probe", action="store_true", help="check each stream once")
    parser.add_argument("--durable", action="store_true", help="see the note in the source")
    parser.add_argument("--dry-run", action="store_true", help="print, write nothing")
    parser.add_argument(
        "--research-sample",
        action="append",
        default=[],
        metavar="ID",
        help="opt this catalogue station in to research samples (repeatable)",
    )
    parser.add_argument(
        "--research-attestation-file",
        help="the operator's attestation for research samples, stored verbatim",
    )
    parser.add_argument(
        "--research-ttl-seconds",
        type=int,
        default=RESEARCH_TTL_MAX,
        help="how long Oída keeps each sample (60 s to 30 days; default 30 days)",
    )
    parser.add_argument(
        "--attestation-file",
        help="operator consent for new registrations; omitted consent remains unknown",
    )
    parser.add_argument(
        "--leases",
        action="store_true",
        help="declare a window lease for each station whose terms allow temporary recording "
        "(needs an Oída that holds window leases)",
    )
    args = parser.parse_args()
    attestation = None
    if args.attestation_file:
        attestation = Path(args.attestation_file).read_text(encoding="utf-8").strip()
        if not 1 <= len(attestation) <= 512:
            raise SystemExit("operator attestation must be 1 to 512 characters")

    research = None
    if args.research_sample:
        if not args.research_attestation_file:
            raise SystemExit("--research-sample needs --research-attestation-file")
        attestation = Path(args.research_attestation_file).read_text(encoding="utf-8").strip()
        if not 1 <= len(attestation) <= 1024:
            raise SystemExit("the research attestation must be 1 to 1024 characters")
        if not 60 <= args.research_ttl_seconds <= RESEARCH_TTL_MAX:
            raise SystemExit("--research-ttl-seconds must be between 60 and 2592000")
        research = {"attestation": attestation, "ttl_seconds": args.research_ttl_seconds}

    directory = Path(args.workspace_oida).expanduser()
    if not directory.is_dir():
        raise SystemExit(f"not a directory: {directory}")
    target = directory / "capture-sources.json"

    stations = catalogue()
    if args.probe:
        for index, station in enumerate(stations, 1):
            print(f"  probing {index}/{len(stations)} {station['id']}…", file=sys.stderr)
            station.update(probe(station))

    preserved: list[dict] = []
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
            if existing.get("contract") != CONTRACT or not isinstance(
                existing.get("sources"), list
            ):
                raise ValueError("invalid capture manifest envelope")
            preserved = existing["sources"]
            if any(not isinstance(s, dict) or not isinstance(s.get("id"), str) for s in preserved):
                raise ValueError("invalid source entry")
        except (OSError, ValueError) as exc:
            raise SystemExit(f"could not read the existing manifest: {exc}")

    manifest = build(
        stations,
        preserved,
        leases=args.leases,
        durable=args.durable,
        research=research,
        research_ids=frozenset(args.research_sample),
        remove_research_ids=frozenset(args.remove_research_sample),
        update_probe=args.probe,
        attestation=attestation,
    )

    granted = sum(1 for s in manifest["sources"] if s.get("consent") == "granted")
    unknown = len(manifest["sources"]) - granted
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    before = json.dumps(
        {"contract": CONTRACT, "sources": preserved}, indent=2, ensure_ascii=False, sort_keys=True
    ).splitlines()
    after = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True).splitlines()
    print(
        "\n".join(
            difflib.unified_diff(before, after, fromfile="existing", tofile="proposed", lineterm="")
        )
        or "No semantic changes.",
        file=sys.stderr,
    )
    if args.dry_run:
        print(text)
    else:
        target.write_text(text, encoding="utf-8")
    print(
        f"{'would write' if args.dry_run else 'wrote'} {target}: "
        f"{len(manifest['sources'])} sources, {granted} admitted, {unknown} candidates "
        f"({'probed' if args.probe else 'not probed'}), "
        f"{sum(s.get('retention') == 'research_sample' for s in manifest['sources'])} opted in to research samples. "
        "Oída validates each entry when it loads OIDA_CAPTURE_SOURCES.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
