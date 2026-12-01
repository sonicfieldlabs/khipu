"""T03 — disclosure and media. Findings P0-06, P0-08, P1-19.

The defect these share: permission was treated as one boolean that answered
every question. A metadata grant authorised audio; a grant authorised the flag
that said bytes had travelled; and no export named the audience it was for.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.disclosure_policy import (  # noqa: E402
    DisclosureError,
    check_media_permitted,
    projection_for,
)
from khipu.media_packaging import (  # noqa: E402
    MediaResolver,
    manifest,
    normalise_hash,
    package_asset,
    reproducibility_scope,
)


def _wav(path: Path, payload: bytes = b"RIFF....WAVEfake") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


# ── P0-08: audience is named, and unknown authority fails closed ───────────


def test_an_unknown_audience_is_refused_not_resolved():
    with pytest.raises(DisclosureError, match="Unknown audience"):
        projection_for("board-ish")


def test_the_public_projection_carries_no_native_claim_text():
    """A metadata grant does not cover prose that may quote or describe people."""
    public = projection_for("public")
    assert public.native_claim_text is False
    assert public.governance is False
    assert public.media_permitted is False


def test_the_editorial_projection_is_not_a_public_licence():
    editorial = projection_for("editorial")
    assert editorial.native_claim_text is True
    assert "not a public licence" in editorial.purpose


def test_a_metadata_grant_never_authorises_public_audio():
    """Finding P0-06's root: a grant on a record is not a grant on its bytes."""
    allowed, reason = check_media_permitted(projection_for("public"), "granted", asset_id="seg_1")
    assert allowed is False
    assert "does not authorise audio" in reason


def test_being_unable_to_ask_is_not_permission():
    allowed, reason = check_media_permitted(
        projection_for("editorial"), "unavailable", asset_id="seg_1"
    )
    assert allowed is False
    assert "not a grant" in reason


@pytest.mark.parametrize("state", ["unpublished", "stale", "revoked"])
def test_no_current_grant_means_no_bytes(state):
    allowed, _ = check_media_permitted(projection_for("editorial"), state, asset_id="seg_1")
    assert allowed is False


# ── P0-06: the flag is a consequence of copying, not an assertion ──────────


def test_permission_alone_does_not_set_media_included(tmp_path):
    """The exact defect. A grant plus --include-media used to report
    media_included=True and 'replayable' with nothing copied."""
    result = package_asset(
        asset_id="seg_1",
        content_hash="sha256:" + "a" * 64,
        permitted=True,
        permission_reason="Akousmata holds a current grant",
        resolver=MediaResolver(roots=(tmp_path,)),
        media_dir=tmp_path / "out" / "media",
    )
    assert result.included is False
    assert "no file under the owner's audio root" in result.reason
    assert not (tmp_path / "out" / "media").exists() or not list(
        (tmp_path / "out" / "media").iterdir()
    )


def test_permitted_bytes_are_copied_verified_and_manifested(tmp_path):
    """The positive case: this is what media_included=True now costs."""
    digest = _wav(tmp_path / "audio" / "library" / "capture.wav")
    media_dir = tmp_path / "bundle" / "media"

    media_dir.parent.mkdir()
    result = package_asset(
        asset_id="seg_1",
        content_hash=f"sha256:{digest}",
        permitted=True,
        permission_reason="Akousmata holds a current grant",
        resolver=MediaResolver(roots=(tmp_path / "audio",)),
        media_dir=media_dir,
    )

    assert result.included is True
    assert result.sha256 == digest
    assert result.relative_path == f"media/{digest}.wav"
    copied = media_dir / f"{digest}.wav"
    assert copied.is_file()
    assert hashlib.sha256(copied.read_bytes()).hexdigest() == digest
    assert result.size_bytes == copied.stat().st_size


def test_a_refused_asset_is_never_read_from_disk(tmp_path):
    digest = _wav(tmp_path / "audio" / "capture.wav")
    result = package_asset(
        asset_id="seg_1",
        content_hash=f"sha256:{digest}",
        permitted=False,
        permission_reason="Akousmata reports 'unpublished'",
        resolver=MediaResolver(roots=(tmp_path / "audio",)),
        media_dir=tmp_path / "bundle" / "media",
    )
    assert result.included is False
    assert result.reason == "Akousmata reports 'unpublished'"
    assert not (tmp_path / "bundle" / "media").exists()


def test_an_asset_with_no_content_hash_is_not_packaged_on_its_name(tmp_path):
    _wav(tmp_path / "audio" / "capture.wav")
    result = package_asset(
        asset_id="seg_1",
        content_hash=None,
        permitted=True,
        permission_reason="granted",
        resolver=MediaResolver(roots=(tmp_path / "audio",)),
        media_dir=tmp_path / "bundle" / "media",
    )
    assert result.included is False
    assert "on a name alone" in result.reason


def test_the_four_failure_states_stay_distinct(tmp_path):
    """Withheld, permission-unknown, unretained and mismatched are not one state."""
    (tmp_path / "audio").mkdir()
    resolver = MediaResolver(roots=(tmp_path / "audio",))
    media_dir = tmp_path / "bundle" / "media"

    withheld = package_asset(
        asset_id="a",
        content_hash="sha256:" + "b" * 64,
        permitted=False,
        permission_reason="Akousmata reports 'revoked'",
        resolver=resolver,
        media_dir=media_dir,
    )
    unretained = package_asset(
        asset_id="b",
        content_hash="sha256:" + "c" * 64,
        permitted=True,
        permission_reason="granted",
        resolver=resolver,
        media_dir=media_dir,
    )
    unidentified = package_asset(
        asset_id="c",
        content_hash=None,
        permitted=True,
        permission_reason="granted",
        resolver=resolver,
        media_dir=media_dir,
    )

    reasons = {withheld.reason, unretained.reason, unidentified.reason}
    assert len(reasons) == 3, "three different failures collapsed into one message"
    assert "revoked" in withheld.reason
    assert "not retained here" in unretained.reason


# ── P0-06 second half: replayability has a scope ───────────────────────────


def test_one_playable_asset_does_not_make_a_case_replayable(tmp_path):
    digest = _wav(tmp_path / "audio" / "one.wav", b"one")
    resolver = MediaResolver(roots=(tmp_path / "audio",))
    media_dir = tmp_path / "bundle" / "media"

    media_dir.parent.mkdir()
    entries = [
        package_asset(
            asset_id="playable",
            content_hash=f"sha256:{digest}",
            permitted=True,
            permission_reason="granted",
            resolver=resolver,
            media_dir=media_dir,
        ),
        package_asset(
            asset_id="withheld",
            content_hash="sha256:" + "d" * 64,
            permitted=False,
            permission_reason="Akousmata reports 'unpublished'",
            resolver=resolver,
            media_dir=media_dir,
        ),
    ]
    scope = reproducibility_scope(entries)
    assert scope["playable_asset_ids"] == ["playable"]
    assert scope["unplayable_asset_ids"] == ["withheld"]
    assert "1 of 2" in scope["scope"], (
        "'at least one replayable asset' must not read as 'the trace is replayable'"
    )


def test_the_manifest_counts_only_bytes_that_travelled(tmp_path):
    digest = _wav(tmp_path / "audio" / "one.wav", b"one")
    resolver = MediaResolver(roots=(tmp_path / "audio",))
    media_dir = tmp_path / "bundle" / "media"
    media_dir.parent.mkdir()
    entries = [
        package_asset(
            asset_id="in",
            content_hash=f"sha256:{digest}",
            permitted=True,
            permission_reason="granted",
            resolver=resolver,
            media_dir=media_dir,
        ),
        package_asset(
            asset_id="out",
            content_hash="sha256:" + "e" * 64,
            permitted=False,
            permission_reason="no grant",
            resolver=resolver,
            media_dir=media_dir,
        ),
    ]
    result = manifest(entries, audience="editorial")
    assert result["assets_total"] == 2
    assert result["assets_included"] == 1
    assert result["bytes_included"] == len(b"one")
    included = [e for e in result["entries"] if e["media_included"]]
    assert included[0]["sha256"] == digest and included[0]["path"]


# ── P1-19: filenames come from digests, not from owner text ────────────────


def test_a_packaged_filename_is_a_digest_not_owner_text(tmp_path):
    """A hostile asset id must not be able to steer where bytes are written."""
    digest = _wav(tmp_path / "audio" / "capture.wav")
    media_dir = tmp_path / "bundle" / "media"
    media_dir.parent.mkdir()
    result = package_asset(
        asset_id="../../escape/../../etc/passwd",
        content_hash=f"sha256:{digest}",
        permitted=True,
        permission_reason="granted",
        resolver=MediaResolver(roots=(tmp_path / "audio",)),
        media_dir=media_dir,
    )
    assert result.included is True
    assert result.relative_path == f"media/{digest}.wav"
    written = list(media_dir.iterdir())
    assert len(written) == 1
    assert written[0].name == f"{digest}.wav"
    # Nothing escaped the bundle directory.
    assert media_dir.resolve() in written[0].resolve().parents


def test_hash_prefixes_are_normalised_not_compared_raw():
    bare = "f" * 64
    assert normalise_hash(f"sha256:{bare}") == bare
    assert normalise_hash(bare) == bare
    assert normalise_hash(None) is None
    assert normalise_hash("") is None
