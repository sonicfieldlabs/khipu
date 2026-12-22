"""The source registry (`khipu/sources/v3`): every live source Khipu and a radio supervisor may hear, and on what terms.

One file, `sources.json` beside this module, is read by both instruments. Each source carries
the reading of its terms (when, which pages, what they allow), its state, and, once surveyed, a
measured profile of how it sounds. Six uses are kept apart, because terms treat them
differently:

- ``analysis``: a temporary window captured and heard on this computer;
- ``external_processing``: sending audio or derived evidence outside the station;
- ``text_publication``: the accounts of that window published as text (a log of sessions);
- ``temporary_recording``: a captured window kept for a while to be heard again (a lease);
- ``live_listening``: the source's own stream offered to a reader (a player, or only a link);
- ``window_replay``: the captured excerpt played back (never beyond the operator's own network).

A source whose terms have not been read is ``unchecked``: it has no rights block, nothing may be
published from it, and no window of it may be kept. Khipu still allows local analysis of an
unchecked source, as before this registry; a source whose terms were read and do not allow
analysis is refused for it.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT = "khipu/sources/v3"
HTTP = r"^https?://[^\s]+$"
HTTPS = r"^https://[^\s]+$"
DATE = r"^\d{4}-\d{2}-\d{2}$"
Use = Literal["external_processing", "analysis", "text_publication", "temporary_recording"]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Place(Closed):
    city: str = Field(max_length=120)
    country: str = Field(max_length=80)
    region: Literal[
        "Africa",
        "Asia",
        "Europe",
        "Middle East",
        "North America",
        "Oceania",
        "South America",
    ]
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class Uses(Closed):
    external_processing: Literal["allowed", "ask"] = Field(
        default="ask", exclude_if=lambda value: value == "ask"
    )
    analysis: Literal["allowed", "ask"]
    text_publication: Literal["allowed", "ask"]
    temporary_recording: Literal["allowed", "ask"]
    live_listening: Literal["player", "link"]
    window_replay: Literal["tailnet_only", "none"]


class Rights(Closed):
    tier: Literal["R1", "R2", "R3"]
    checked_at: str = Field(pattern=DATE)
    read: list[str] = Field(min_length=1, max_length=8)
    basis: str = Field(min_length=1, max_length=900)
    conditions: str | None = Field(default=None, max_length=400)
    uses: Uses


class Qualification(Closed):
    kind: Literal["bounded_live_capture_and_dsp"]
    at: str = Field(max_length=40)
    encounter: str = Field(pattern=r"^rtl_[a-f0-9]{32}$")


class Spread(Closed):
    """A measure over the survey's windows: the median and the 10th and 90th percentiles."""

    p10: float
    median: float
    p90: float


class Profile(Closed):
    """How the source sounded in a survey with no model (Oída's signal analysis alone)."""

    measured_from: str = Field(max_length=40)
    measured_to: str = Field(max_length=40)
    windows: int = Field(ge=0)
    failed: int = Field(ge=0)
    rms_dbfs: Spread | None = None
    onsets_per_s: Spread | None = None
    centroid_hz: Spread | None = None
    flatness: Spread | None = None
    band_spread: Spread | None = None
    change: Spread | None = None
    day_night: float | None = None
    silent_share: float | None = Field(default=None, ge=0, le=1)
    character: str = Field(max_length=200)


class Source(Closed):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{1,79}$")
    aliases: list[str] = Field(default_factory=list, max_length=4)
    # Offered in Khipu's own station list; an admitted source is offered whatever this says.
    in_khipu: bool = False
    name: str = Field(max_length=200)
    provider: str | None = Field(default=None, max_length=120)
    contributor: str | None = Field(default=None, max_length=120)
    kind: Literal["environmental", "speech", "music", "mixed", "art"] | None = None
    source_class: (
        Literal[
            "live_environmental_stream",
            "live_broadcast_speech",
            "live_broadcast_music",
            "live_broadcast_mixed",
            "live_radio_art",
        ]
        | None
    ) = None
    place: Place
    time_zone: str | None = Field(default=None, pattern=r"^[A-Za-z_]+(/[A-Za-z_]+){1,2}$")
    languages: list[str] = Field(default_factory=list, max_length=6)
    url: str | None = Field(default=None, pattern=HTTP)
    stream: Literal["direct", "orcasound_hls"] = "direct"
    url_basis: str | None = Field(default=None, max_length=200)
    format: Literal["mp3", "aac", "ogg", "hls", "unknown"] = "unknown"
    website: str = Field(pattern=HTTP)
    policy_url: str | None = Field(default=None, pattern=HTTPS)
    attribution: str | None = Field(default=None, max_length=500)
    rights: Rights | None = None
    state: Literal["admitted", "candidate", "excluded", "unchecked"]
    wave: Literal[1, 2] | None = None
    qualification: Qualification | None = None
    profile: Profile | None = None
    notes: str | None = Field(default=None, max_length=700)

    @model_validator(mode="after")
    def terms_decide_the_state(self):
        if self.state == "unchecked":
            if self.rights is not None or self.qualification is not None:
                raise ValueError(f"{self.id}: an unchecked source has no reading of terms")
        elif self.rights is None:
            raise ValueError(f"{self.id}: a {self.state} source needs its terms read and dated")
        if self.state == "admitted":
            if (
                not self.url
                or self.rights.uses.analysis != "allowed"
                or not self.qualification
                or not self.profile
            ):
                raise ValueError(
                    f"{self.id}: admitted needs a stream, terms allowing analysis, a measured "
                    "profile and a qualification"
                )
        if self.state == "excluded" and self.wave is not None:
            raise ValueError(f"{self.id}: an excluded source has no wave")
        if self.stream == "orcasound_hls" and self.format != "hls":
            raise ValueError(f"{self.id}: an Orcasound stream is HLS")
        return self


class Registry(Closed):
    contract: Literal["khipu/sources/v3"]
    sources: list[Source] = Field(max_length=400)

    @model_validator(mode="after")
    def unique(self):
        names = [s.id for s in self.sources] + [a for s in self.sources for a in s.aliases]
        if len(names) != len(set(names)):
            raise ValueError("source ids or aliases repeat")
        return self


class Refused(ValueError):
    """A use the registry does not allow for this source; the message says why."""


def default_path() -> Path:
    return Path(str(files("khipu").joinpath("sources.json")))


@lru_cache(maxsize=4)
def _load(path: str) -> Registry:
    return Registry.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def load(path: Path | str | None = None) -> Registry:
    return _load(str(path or default_path()))


def khipu_catalogue(registry: Registry | None = None) -> list[Source]:
    """The stations Khipu offers: the ones it has always listed, and every admitted source."""
    return [s for s in (registry or load()).sources if s.in_khipu or s.state == "admitted"]


def find(source_id: str, registry: Registry | None = None) -> Source | None:
    """A source by its id or by an id it had before (an alias)."""
    for source in (registry or load()).sources:
        if source.id == source_id or source_id in source.aliases:
            return source
    return None


def allowed(source: Source, use: Use) -> tuple[bool, str]:
    """Whether the terms allow ``use``, and the reason in one sentence."""
    if use == "external_processing" and (source.state != "admitted" or not source.rights):
        return False, f"{source.name}: no external processing permission."
    if use == "analysis" and source.state == "unchecked":
        return (
            True,
            f"{source.name}: terms not read; local analysis only, nothing kept or published.",
        )
    if source.rights is None:
        return (
            False,
            f"{source.name}: its terms have not been read, so it cannot be used for {use.replace('_', ' ')}.",
        )
    if getattr(source.rights.uses, use) == "allowed":
        return True, f"{source.name}: allowed by the terms read on {source.rights.checked_at}."
    return False, (
        f"{source.name}: the terms read on {source.rights.checked_at} do not allow "
        f"{use.replace('_', ' ')} without the source's permission."
    )


def require(source_id: str, use: Use, registry: Registry | None = None) -> Source:
    """The source, or `Refused` with the reason. An id the registry does not know is refused."""
    source = find(source_id, registry)
    if source is None:
        raise Refused(f"{source_id} is not in the source registry.")
    ok, reason = allowed(source, use)
    if not ok:
        raise Refused(reason)
    return source


def publishable(source_ids: list[str], registry: Registry | None = None) -> list[Source]:
    """Sources for a session whose accounts are to be published: admitted, with publication allowed."""
    chosen = []
    for source_id in source_ids:
        source = require(source_id, "text_publication", registry)
        if source.state != "admitted":
            raise Refused(
                f"{source.name} is {source.state}, not admitted, so nothing heard from it is published."
            )
        chosen.append(source)
    return chosen


def terms_summary(source: Source) -> dict:
    """What a reader or an interface is told about a source's terms."""
    if source.rights is None:
        return {
            "state": source.state,
            "checked_at": None,
            "tier": None,
            "uses": None,
            "conditions": None,
        }
    return {
        "state": source.state,
        "checked_at": source.rights.checked_at,
        "tier": source.rights.tier,
        "uses": source.rights.uses.model_dump(),
        "conditions": source.rights.conditions,
    }
