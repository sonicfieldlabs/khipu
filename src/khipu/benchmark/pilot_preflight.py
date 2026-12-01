"""Private evidence preparation, never owner admission or scientific approval.

File hashes establish available bytes, not the truth, independence or authority of
their contents. This deliberately cannot turn a supplied receipt into execution
permission, scientific eligibility, a signature or publication.
"""

import io
import wave
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .imports import canonical
from .owner_adapter import GATES
from .sources import digest


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class File(Strict):
    path: str = Field(min_length=1, max_length=240)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Asset(Strict):
    id: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    source_group: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    split: Literal["development", "calibration", "held_out"]
    exercise: Literal["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
    master: File
    rendition: File
    transformation: File
    provenance: File
    rights_and_consent: File
    references: list[File] = Field(max_length=20)


class Owner(Strict):
    deployment: str = Field(min_length=1, max_length=120)
    revision: str = Field(min_length=1, max_length=120)
    workspace_binding: File
    effective_configuration: File
    qualification_session: File
    proofs: dict[str, File]


class Judgment(Strict):
    item_id: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    reviewer_alias: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    prediction: Literal["target", "foil", "undetermined", "refused"] | None
    receipt: File | None


class Manifest(Strict):
    contract: Literal["khipu/private-pilot-preparation/v1"]
    version: str = Field(min_length=1, max_length=80)
    protocol: File | None
    assets: list[Asset] = Field(max_length=1000)
    owner: Owner | None
    calibration_protocol: File | None
    judgments: list[Judgment] = Field(max_length=10000)
    accountable_acceptances: list[File] = Field(max_length=20)


def template():
    return Manifest(
        contract="khipu/private-pilot-preparation/v1",
        version="draft-1",
        protocol=None,
        assets=[],
        owner=None,
        calibration_protocol=None,
        judgments=[],
        accountable_acceptances=[],
    ).model_dump()


def inspect(root: Path, manifest: Manifest):
    root = root.resolve()
    bound = {}

    def check(file: File):
        relative = Path(file.path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Evidence paths must stay inside private custody")
        path = root / relative
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise ValueError("Symlink evidence is not admitted")
        if (
            not path.resolve().is_relative_to(root)
            or not path.is_file()
            or path.stat().st_size > 128 * 1024 * 1024
        ):
            raise ValueError("Evidence file unavailable or outside the size limit")
        payload = path.read_bytes()
        if digest(payload) != file.sha256:
            raise ValueError("Evidence bytes changed; freeze a new preparation manifest")
        bound[file.path] = file.sha256
        return payload

    def probe(file):
        try:
            with wave.open(io.BytesIO(check(file)), "rb") as wav:
                if wav.getcomptype() != "NONE" or wav.getnframes() == 0:
                    raise ValueError()
                frames = wav.getnframes()
                data = wav.readframes(frames)
                if len(data) != frames * wav.getnchannels() * wav.getsampwidth():
                    raise ValueError()
                return dict(
                    frames=frames,
                    rate=wav.getframerate(),
                    channels=wav.getnchannels(),
                    sample_width=wav.getsampwidth(),
                )
        except (wave.Error, EOFError):
            raise ValueError("Pilot technical probe admits nonempty PCM WAV only") from None

    ids, groups, renditions, probes = set(), {}, set(), []
    for asset in manifest.assets:
        if asset.id in ids:
            raise ValueError("Duplicate corpus item identity")
        ids.add(asset.id)
        if asset.source_group in groups and groups[asset.source_group] != asset.split:
            raise ValueError("Source/near-duplicate groups cannot cross splits")
        groups[asset.source_group] = asset.split
        if asset.rendition.sha256 in renditions:
            raise ValueError("Duplicate rendition bytes must be resolved before sampling")
        renditions.add(asset.rendition.sha256)
        probes.append(probe(asset.master))
        probes.append(probe(asset.rendition))
        for file in (
            asset.transformation,
            asset.provenance,
            asset.rights_and_consent,
            *asset.references,
        ):
            check(file)
    for file in (
        manifest.protocol,
        manifest.calibration_protocol,
        *manifest.accountable_acceptances,
    ):
        if file is not None:
            check(file)
    if manifest.owner is not None:
        owner = manifest.owner
        if set(owner.proofs) != set(GATES):
            raise ValueError(
                "Owner preparation needs every exact-delivery proof and no unknown proof gate"
            )
        for file in (
            owner.workspace_binding,
            owner.effective_configuration,
            owner.qualification_session,
            *owner.proofs.values(),
        ):
            check(file)
    calibration_ids = {a.id for a in manifest.assets if a.split == "calibration"}
    rows = {}
    for judgment in manifest.judgments:
        if judgment.item_id not in calibration_ids:
            raise ValueError("Calibration judging must name a calibration item")
        key = (judgment.item_id, judgment.reviewer_alias)
        if key in rows:
            raise ValueError("Duplicate item/reviewer assignment")
        if (judgment.prediction is None) != (judgment.receipt is None):
            raise ValueError(
                "Observed judgment requires its exact receipt; absent judgment stays null"
            )
        if judgment.receipt is not None:
            check(judgment.receipt)
        rows[key] = judgment.prediction
    pairs, agree, incomplete = 0, 0, 0
    for item in calibration_ids:
        values = [value for (own, _), value in rows.items() if own == item]
        if len(values) != 2:
            incomplete += 1
        elif any(value is None for value in values):
            incomplete += 1
        else:
            pairs += 1
            agree += values[0] == values[1]
    result = dict(
        contract="khipu/private-pilot-preflight/v1",
        manifest_sha256=digest(canonical(manifest.model_dump())),
        status="preparation_only",
        bound_files=len(bound),
        evidence_files_sha256=digest(canonical(bound)),
        corpus=dict(
            items=len(ids),
            source_groups=len(groups),
            technical_pcm_probes=len(probes),
            splits={
                split: sum(a.split == split for a in manifest.assets)
                for split in ("development", "calibration", "held_out")
            },
        ),
        calibration=dict(
            assigned=len(rows),
            observed=sum(v is not None for v in rows.values()),
            missing=sum(v is None for v in rows.values()),
            complete_two_reviewer_items=pairs,
            incomplete_items=incomplete,
            agreements=agree,
            disagreements=pairs - agree,
            raw_agreement=agree / pairs if pairs else None,
            scope="Descriptive exact-label agreement only; reviewer aliases and hashes do not establish independence, calibration, bias or judge validity",
        ),
        gates=[
            dict(
                id="corpus",
                status="human_review_required" if manifest.assets else "pending",
                next="Review rights/consent, provenance, transforms, grouping, splits and independent references",
            ),
            dict(
                id="owner",
                status="human_review_required" if manifest.owner else "pending",
                next="Review actual exact delivery, effective deployment, isolation, no fallback, recovery, settlement and spending authority in Oída",
            ),
            dict(
                id="calibration",
                status="human_review_required"
                if pairs and manifest.calibration_protocol
                else "pending",
                next="Review frozen sample, actual independent reviewers, missingness, axis-specific agreement, uncertainty and held-out bias",
            ),
            dict(
                id="preregistration",
                status="human_review_required"
                if manifest.protocol and manifest.accountable_acceptances
                else "pending",
                next="Obtain accountable evidence-bound approval of cohort, methods, exclusions and budgets",
            ),
        ],
        execution_available=False,
        quality_eligible=False,
        rank=None,
        publication_enabled=False,
        scope="Read-only private file binding and preparation checks; receipt contents are not authenticated; no owner calls, model execution, spending, scientific qualification or release authority",
    )
    return dict(result, sha256=digest(canonical(result)))
