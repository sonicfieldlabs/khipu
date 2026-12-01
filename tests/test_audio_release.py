"""Finding P0-06, the half that survived the first repair.

Phase 1 stopped `media_included` being asserted without bytes. It still let an
Akousmata grant stand as permission for those bytes — and Akousmata's grant is
field-scoped metadata (`sanitize(..., include_audio=False)`). Audio needs its own
authorization, which is what this covers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.audio_release import (  # noqa: E402
    AudioReleaseError,
    AudioReleases,
    record_release,
)
from khipu.disclosure_policy import (  # noqa: E402
    check_media_permitted,
    projection_for,
)

ASSET = "seg_test"
RECORD = "akm_test"
BINDING = {"record_id": RECORD, "content_sha256": "a" * 64, "record_sha256": "b" * 64}


def _released(tmp_path, audience="editorial", **kwargs):
    record_release(
        tmp_path,
        asset_id=ASSET,
        record_id=RECORD,
        content_sha256=BINDING["content_sha256"],
        record_sha256=BINDING["record_sha256"],
        expires_at="2099-01-01T00:00:00Z",
        audience=audience,
        authorized_by=kwargs.pop("authorized_by", "an operator"),
        basis=kwargs.pop("basis", "authorised for review"),
        **kwargs,
    )
    return AudioReleases.load(tmp_path)


def test_a_metadata_grant_alone_does_not_release_audio(tmp_path):
    """The defect. Akousmata says the *record* may be disclosed; that is not a
    statement about its bytes."""
    allowed, reason = check_media_permitted(
        projection_for("editorial"),
        "granted",
        asset_id=ASSET,
        releases=AudioReleases([]),
    )
    assert allowed is False
    assert "explicitly not audio" in reason


def test_both_permissions_together_release_audio(tmp_path):
    allowed, reason = check_media_permitted(
        projection_for("editorial"),
        "granted",
        asset_id=ASSET,
        releases=_released(tmp_path),
        **BINDING,
    )
    assert allowed is True
    assert "Akousmata holds a current grant" in reason
    assert "audio release authorised by" in reason


def test_an_audio_release_without_a_grant_still_releases_nothing(tmp_path):
    """Both are required, in both directions."""
    for state in ("unpublished", "revoked", "stale", "unavailable"):
        allowed, _ = check_media_permitted(
            projection_for("editorial"), state, asset_id=ASSET, releases=_released(tmp_path)
        )
        assert allowed is False, f"{state} should not release audio"


def test_the_public_projection_refuses_audio_however_it_was_released(tmp_path):
    allowed, reason = check_media_permitted(
        projection_for("public"),
        "granted",
        asset_id=ASSET,
        releases=_released(tmp_path, audience="public"),
    )
    assert allowed is False
    assert "carries no audio" in reason


def test_a_release_is_scoped_to_one_audience(tmp_path):
    releases = _released(tmp_path, audience="editorial")
    assert releases.permits(ASSET, "editorial", **BINDING)[0] is True
    assert releases.permits(ASSET, "local")[0] is False


def test_a_release_is_scoped_to_one_asset(tmp_path):
    releases = _released(tmp_path)
    assert releases.permits("seg_other", "editorial")[0] is False


def test_a_revoked_release_stops_new_export_and_says_what_it_cannot_undo(tmp_path):
    from dataclasses import replace

    releases = _released(tmp_path)
    revoked = AudioReleases([replace(releases.releases[0], revoked=True)])
    allowed, reason = revoked.permits(ASSET, "editorial")
    assert allowed is False
    assert "cannot retract copies already downloaded" in reason


def test_a_release_must_name_who_authorised_it_and_on_what_basis(tmp_path):
    for missing in ({"authorized_by": "  "}, {"basis": ""}):
        with pytest.raises(AudioReleaseError, match="neither may be blank"):
            _released(tmp_path, **missing)


def test_an_unreadable_release_file_is_not_read_as_no_releases(tmp_path):
    """Failing open would let audio travel that nobody released; failing closed
    silently would hide a corrupt file. Neither is a state to guess at."""
    (tmp_path / AudioReleases.FILENAME).write_text("{ this is not json")
    with pytest.raises(AudioReleaseError, match="Refusing to treat an unreadable"):
        AudioReleases.load(tmp_path)


def test_an_absent_release_file_means_no_releases(tmp_path):
    assert AudioReleases.load(tmp_path).releases == []
    assert AudioReleases.load(None).releases == []


def test_a_release_records_third_party_terms_without_deciding_them(tmp_path):
    releases = _released(
        tmp_path,
        basis="operator attestation",
        source_terms="Credit the contributor; consult source terms.",
    )
    entry = releases.releases[0].as_dict()
    assert entry["source_terms"]
    assert entry["authorized_by"] and entry["authorized_at"]
    assert "not a rights determination" in releases.as_dict()["note"]


def test_a_recorded_release_preserves_history_and_supersedes_the_same_scope(tmp_path):
    _released(tmp_path, authorized_by="first")
    _released(tmp_path, authorized_by="second")
    releases = AudioReleases.load(tmp_path)
    assert len(releases.releases) == 2
    assert releases.releases[0].authorized_by == "first"
    assert releases.find(ASSET, "editorial", RECORD).authorized_by == "second"
    assert releases.find(ASSET, "editorial", RECORD).revision == 2


def test_an_unknown_audience_is_refused(tmp_path):
    with pytest.raises(AudioReleaseError, match="unknown audience"):
        record_release(
            tmp_path,
            asset_id=ASSET,
            record_id=RECORD,
            audience="the board's friends",
            authorized_by="x",
            basis="y",
        )


def test_the_live_amsterdam_release_is_recorded_as_an_attestation():
    """The actual release written on 15 September, checked for shape rather than
    for a rights conclusion this test has no standing to make."""
    station = (
        Path.home()
        / "Library/Application Support/Centaur Listening Station/workspaces/testing/station"
    )
    path = station / AudioReleases.FILENAME
    if not path.is_file():
        pytest.skip("no workspace release file on this machine")

    entries = json.loads(path.read_text())["releases"]
    amsterdam = [e for e in entries if e["asset_id"] == "seg_42782b1825fe4ecab4ba7b24d8707a6b"]
    if not amsterdam:
        pytest.skip("the Amsterdam release is not present in this workspace")

    release = amsterdam[0]
    assert release["audience"] == "editorial", "editorial only; no public release was made"
    assert release["authorized_by"]
    assert "attestation" in release["basis"], (
        "the basis must say it rests on an attestation, not on a licence reading"
    )
    assert "Locus Sonus" in (release["source_terms"] or "")
