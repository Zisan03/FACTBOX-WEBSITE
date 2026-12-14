"""Regression tests for Media Harmonization Phase 2: Safe Cloudinary Reference Reconciliation.

Exercises the real verification logic by mocking at the Cloudinary SDK/API boundary
(`cloudinary.api.resource`) rather than bypassing the verification helper.

Covers:
- Original Phase 2 core requirements (tests 1–10)
- Audit hardening requirements (tests 11–24):
  1. Duplicate title/slot matches
  2. Duplicate title fallback ambiguity
  3. Strict image-only Cloudinary verification
  4. Cloudinary authentication failure
  5. Cloudinary timeout/network failure
  6. Missing Cloudinary credentials
  7. Replacement public ID already used by another record
  8. Database rollback and CLI exit code
  9. Renamed title with obsolete public ID
  10. Reordered slot with safe title matching
  11. Exact old-to-new mapping enforcement in seed_home_photos
  12. Duplicate-title cleanup limited to seeded titles
  13. Secret non-leakage in CLI output and logs
  14. All-or-nothing behaviour when one of five assets fails verification
"""
import logging
from datetime import datetime, timezone
from unittest.mock import patch

import cloudinary.exceptions
import pytest
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models.home_photo import HomePagePhoto
from app.services.media import (
    HOME_PHOTO_RECONCILIATION_MAPPINGS,
    reconcile_home_photo_cloudinary_refs,
    verify_cloudinary_image_asset,
)


EXPECTED_MAPPINGS = {
    "Visual Storytelling Unit": (
        22,
        "factbox/home_hero/ztowroteennxanfaz77q",
        "factbox/home_hero/gh9oyi8yzicb9a8myb3r",
    ),
    "Community Consultation Forum": (
        16,
        "factbox/home_hero/hcdz2x3fxtztfhkuvet9",
        "factbox/home_hero/egkekisvgqkhfzevfyvm",
    ),
    "Camera Operations & Lighting": (
        4,
        "factbox/home_hero/xfx85kgr4mjtucwdim4b",
        "factbox/home_hero/gk5kxanaxpc5ex6hhi0i",
    ),
    "Community Dialogue": (
        5,
        "factbox/home_hero/zswgxxhygc4unwibalsy",
        "factbox/home_hero/ted4vj2hmpgyhxegqskw",
    ),
    "Empirical Fieldwork": (
        12,
        "factbox/home_hero/hb8e8lltox5qgkw41uj0",
        "factbox/home_hero/bn7vasfbmfxmumrpitvp",
    ),
}


@pytest.fixture
def configured_cloudinary(app, monkeypatch):
    """Ensure Cloudinary credentials are configured in app.config for SDK boundary tests."""
    monkeypatch.setitem(app.config, "CLOUDINARY_CLOUD_NAME", "qvv0ipup")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_KEY", "test_api_key_12345")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_SECRET", "SUPER_SECRET_CLD_KEY_DO_NOT_LEAK")


def _fake_cloudinary_resource_ok(public_id, resource_type="image", **kwargs):
    """Simulate a valid Cloudinary Admin API image resource response."""
    assert resource_type == "image"
    return {
        "public_id": public_id,
        "resource_type": "image",
        "type": "upload",
        "format": "jpg",
        "secure_url": f"https://res.cloudinary.com/qvv0ipup/image/upload/v1/{public_id}.jpg",
    }


def _seed_five_obsolete_records(db_session):
    """Insert all five HomePagePhoto records with their obsolete public IDs."""
    records = {}
    for title, (slot, old_pid, _) in EXPECTED_MAPPINGS.items():
        photo = HomePagePhoto(
            title=title,
            caption=f"Original caption for {title}",
            cloudinary_public_id=old_pid,
            secure_url=f"https://res.cloudinary.com/qvv0ipup/image/upload/v1/{old_pid}.jpg",
            alt_text=f"Original alt text for {title}",
            display_order=slot,
            is_active=(slot <= 14),
            is_archived=False,
        )
        db_session.add(photo)
        records[title] = photo
    db_session.commit()
    return records


# ============================================================================
# Core Phase 2 Regression Tests (1–10)
# ============================================================================


def test_1_all_five_corrected_seed_mappings(runner, db_session, configured_cloudinary):
    """seed-home-photos registers all five corrected replacement public IDs and none of the obsolete IDs."""
    result = runner.invoke(args=["seed-home-photos"])
    assert result.exit_code == 0

    assert len(HOME_PHOTO_RECONCILIATION_MAPPINGS) == 5

    for title, (slot, old_pid, new_pid) in EXPECTED_MAPPINGS.items():
        photo = HomePagePhoto.query.filter_by(title=title).first()
        assert photo is not None, f"Missing seeded photo for '{title}'"
        assert photo.display_order == slot
        assert photo.cloudinary_public_id == new_pid
        assert new_pid in photo.secure_url
        assert HomePagePhoto.query.filter_by(cloudinary_public_id=old_pid).first() is None


def test_2_dry_run_performs_no_database_writes(runner, db_session, configured_cloudinary):
    """Default CLI invocation runs in dry-run mode and performs zero database writes."""
    records = _seed_five_obsolete_records(db_session)

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok) as mock_api:
        result = runner.invoke(args=["reconcile-home-photo-refs"])

    assert result.exit_code == 0
    assert "DRY-RUN" in result.output
    assert "would_update=5" in result.output
    assert mock_api.call_count == 5

    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        refreshed = db_session.get(HomePagePhoto, records[title].id)
        assert refreshed.cloudinary_public_id == old_pid
        assert old_pid in refreshed.secure_url


def test_3_apply_updates_only_matching_records(runner, db_session, configured_cloudinary):
    """--apply updates only records matching the expected obsolete ID and leaves unrelated records untouched."""
    records = _seed_five_obsolete_records(db_session)
    unrelated = HomePagePhoto(
        title="Documentary Field Unit",
        cloudinary_public_id="factbox/home_hero/vobloojextsk2ucwsmsi",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/factbox/home_hero/vobloojextsk2ucwsmsi.jpg",
        alt_text="Field unit",
        display_order=1,
        is_active=True,
    )
    db_session.add(unrelated)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    assert "Mode: APPLY" in result.output
    assert "updated=5" in result.output
    assert "failed=0" in result.output

    for title, (_, _, new_pid) in EXPECTED_MAPPINGS.items():
        refreshed = db_session.get(HomePagePhoto, records[title].id)
        assert refreshed.cloudinary_public_id == new_pid
        assert new_pid in refreshed.secure_url
        assert refreshed.secure_url.startswith("https://res.cloudinary.com/qvv0ipup/")

    unrelated_refreshed = db_session.get(HomePagePhoto, unrelated.id)
    assert unrelated_refreshed.cloudinary_public_id == "factbox/home_hero/vobloojextsk2ucwsmsi"
    assert unrelated_refreshed.secure_url == (
        "https://res.cloudinary.com/qvv0ipup/image/upload/v1/factbox/home_hero/vobloojextsk2ucwsmsi.jpg"
    )


def test_4_already_reconciled_record_is_safely_skipped(runner, db_session, configured_cloudinary):
    """A record already holding its replacement public ID is safely skipped without modification."""
    original_url = "https://res.cloudinary.com/qvv0ipup/image/upload/v1794581733/factbox/home_hero/gh9oyi8yzicb9a8myb3r.jpg"
    already_good = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/gh9oyi8yzicb9a8myb3r",
        secure_url=original_url,
        alt_text="Already fixed",
        display_order=22,
        is_active=False,
    )
    db_session.add(already_good)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok) as mock_api:
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    assert "already_reconciled" in result.output
    assert "updated=0" in result.output
    assert "skipped=1" in result.output
    assert "missing=4" in result.output
    mock_api.assert_not_called()

    refreshed = db_session.get(HomePagePhoto, already_good.id)
    assert refreshed.cloudinary_public_id == "factbox/home_hero/gh9oyi8yzicb9a8myb3r"
    assert refreshed.secure_url == original_url


def test_5_unexpected_public_id_is_not_overwritten(runner, db_session, configured_cloudinary):
    """A matching title/slot holding an unexpected public ID is skipped and never overwritten."""
    custom_pid = "factbox/home_hero/custom_admin_uploaded_999"
    custom_url = f"https://res.cloudinary.com/qvv0ipup/image/upload/v1/{custom_pid}.jpg"
    custom_photo = HomePagePhoto(
        title="Community Consultation Forum",
        cloudinary_public_id=custom_pid,
        secure_url=custom_url,
        alt_text="Admin custom photo",
        display_order=16,
        is_active=True,
    )
    db_session.add(custom_photo)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok) as mock_api:
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    assert "unexpected_public_id" in result.output
    assert "updated=0" in result.output
    assert "skipped=1" in result.output
    mock_api.assert_not_called()

    refreshed = db_session.get(HomePagePhoto, custom_photo.id)
    assert refreshed.cloudinary_public_id == custom_pid
    assert refreshed.secure_url == custom_url


def test_6_missing_records_are_reported(runner, db_session, configured_cloudinary):
    """When target records do not exist in the database, they are clearly reported as missing."""
    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs"])

    assert result.exit_code == 0
    assert "missing=5" in result.output
    assert "[MISSING]" in result.output
    for title in EXPECTED_MAPPINGS:
        assert title in result.output


def test_7_failed_cloudinary_verification_aborts_all_modifications(runner, db_session, configured_cloudinary):
    """All-or-nothing: if one of five replacements fails Cloudinary verification, zero DB records are modified."""
    records = _seed_five_obsolete_records(db_session)

    def fake_resource_one_missing(public_id, resource_type="image", **kwargs):
        if public_id == "factbox/home_hero/gh9oyi8yzicb9a8myb3r":
            raise cloudinary.exceptions.NotFound("Resource not found")
        return _fake_cloudinary_resource_ok(public_id, resource_type=resource_type)

    with patch("cloudinary.api.resource", side_effect=fake_resource_one_missing):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "cloudinary_asset_not_found" in result.output
    assert "ABORTED" in result.output
    assert "updated=0" in result.output
    assert "failed=1" in result.output
    assert "aborted=True" in result.output

    # ALL five records must retain their original obsolete public IDs (strict all-or-nothing)
    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        refreshed = db_session.get(HomePagePhoto, records[title].id)
        assert refreshed.cloudinary_public_id == old_pid


def test_8_other_metadata_remains_unchanged(runner, db_session, configured_cloudinary):
    """Reconciliation updates only cloudinary_public_id and secure_url, preserving all other fields."""
    fixed_created_at = datetime(2026, 10, 30, 12, 0, 0, tzinfo=timezone.utc)
    photo = HomePagePhoto(
        title="Empirical Fieldwork",
        caption="Custom admin caption that must survive",
        cloudinary_public_id="factbox/home_hero/hb8e8lltox5qgkw41uj0",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/factbox/home_hero/hb8e8lltox5qgkw41uj0.jpg",
        alt_text="Custom accessibility alt text",
        display_order=12,
        is_active=False,
        is_archived=True,
        created_at=fixed_created_at,
    )
    db_session.add(photo)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    refreshed = db_session.get(HomePagePhoto, photo.id)
    assert refreshed.cloudinary_public_id == "factbox/home_hero/bn7vasfbmfxmumrpitvp"
    assert "bn7vasfbmfxmumrpitvp" in refreshed.secure_url
    assert refreshed.title == "Empirical Fieldwork"
    assert refreshed.caption == "Custom admin caption that must survive"
    assert refreshed.alt_text == "Custom accessibility alt text"
    assert refreshed.display_order == 12
    assert refreshed.is_active is False
    assert refreshed.is_archived is True
    assert refreshed.created_at == fixed_created_at


def test_9_database_transaction_rollback_and_cli_exit_code(runner, db_session, configured_cloudinary):
    """If the database commit fails during --apply, the entire transaction rolls back and CLI exits non-zero."""
    records = _seed_five_obsolete_records(db_session)

    with (
        patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok),
        patch.object(
            db.session,
            "commit",
            side_effect=OperationalError("UPDATE home_page_photo", {}, Exception("connection lost")),
        ),
    ):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "rolled_back=True" in result.output
    assert "updated=0" in result.output
    assert "failed=5" in result.output

    db.session.expire_all()
    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        refreshed = db_session.get(HomePagePhoto, records[title].id)
        assert refreshed.cloudinary_public_id == old_pid


def test_10_repeated_execution_is_idempotent(runner, db_session, configured_cloudinary):
    """Running --apply repeatedly is safe: second run performs 0 updates and skips all 5 records."""
    _seed_five_obsolete_records(db_session)

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        res1 = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])
        assert res1.exit_code == 0
        assert "updated=5" in res1.output

        res2 = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])
        assert res2.exit_code == 0
        assert "updated=0" in res2.output
        assert "skipped=5" in res2.output
        assert "already_reconciled" in res2.output

    assert HomePagePhoto.query.count() == 5


# ============================================================================
# Audit Hardening Regression Tests (11–24)
# ============================================================================


def test_11_duplicate_title_slot_match_reported_ambiguous_and_untouched(runner, db_session, configured_cloudinary):
    """Duplicate rows matching the exact (title, display_order) are reported ambiguous and never modified."""
    dup1 = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/ztowroteennxanfaz77q",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old1.jpg",
        alt_text="Duplicate 1",
        display_order=22,
        is_active=False,
    )
    dup2 = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/some_other_dup_pid",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old2.jpg",
        alt_text="Duplicate 2",
        display_order=22,
        is_active=False,
    )
    db_session.add_all([dup1, dup2])
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok) as mock_api:
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "ambiguous_duplicate_match" in result.output
    assert "updated=0" in result.output
    mock_api.assert_not_called()

    assert db_session.get(HomePagePhoto, dup1.id).cloudinary_public_id == "factbox/home_hero/ztowroteennxanfaz77q"
    assert db_session.get(HomePagePhoto, dup2.id).cloudinary_public_id == "factbox/home_hero/some_other_dup_pid"


def test_12_duplicate_title_fallback_ambiguity_untouched(runner, db_session, configured_cloudinary):
    """When no exact slot matches and multiple rows share the title, ambiguity is reported and nothing is modified."""
    dup1 = HomePagePhoto(
        title="Community Consultation Forum",
        cloudinary_public_id="factbox/home_hero/hcdz2x3fxtztfhkuvet9",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old1.jpg",
        alt_text="Reordered dup 1",
        display_order=50,
        is_active=False,
    )
    dup2 = HomePagePhoto(
        title="Community Consultation Forum",
        cloudinary_public_id="factbox/home_hero/other_reordered_dup",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old2.jpg",
        alt_text="Reordered dup 2",
        display_order=51,
        is_active=False,
    )
    db_session.add_all([dup1, dup2])
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok) as mock_api:
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "ambiguous_duplicate_match" in result.output
    assert "updated=0" in result.output
    mock_api.assert_not_called()

    assert db_session.get(HomePagePhoto, dup1.id).cloudinary_public_id == "factbox/home_hero/hcdz2x3fxtztfhkuvet9"
    assert db_session.get(HomePagePhoto, dup2.id).cloudinary_public_id == "factbox/home_hero/other_reordered_dup"


def test_13_strict_image_only_cloudinary_verification(app, configured_cloudinary):
    """Strict verification only queries resource_type='image', never falls back to video, and rejects non-images."""
    called_types = []

    def fake_not_found(public_id, resource_type="image", **kwargs):
        called_types.append(resource_type)
        raise cloudinary.exceptions.NotFound("Not found")

    with app.app_context(), patch("cloudinary.api.resource", side_effect=fake_not_found):
        ok, url, err = verify_cloudinary_image_asset("factbox/home_hero/gh9oyi8yzicb9a8myb3r")
        assert ok is False
        assert url is None
        assert err == "cloudinary_asset_not_found"
        # Must NOT fall back to video!
        assert called_types == ["image"]

    # Non-image resource_type returned in payload must be rejected
    def fake_video_payload(public_id, resource_type="image", **kwargs):
        return {"public_id": public_id, "resource_type": "video"}

    with app.app_context(), patch("cloudinary.api.resource", side_effect=fake_video_payload):
        ok, url, err = verify_cloudinary_image_asset("factbox/home_hero/gh9oyi8yzicb9a8myb3r")
        assert ok is False
        assert url is None
        assert err == "cloudinary_invalid_resource_type"


def test_14_cloudinary_authentication_failure_fails_closed(runner, db_session, configured_cloudinary):
    """Cloudinary authentication error fails closed and performs zero database updates."""
    records = _seed_five_obsolete_records(db_session)

    with patch(
        "cloudinary.api.resource",
        side_effect=cloudinary.exceptions.AuthorizationRequired("Invalid API key or secret"),
    ):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "cloudinary_auth_failed" in result.output
    assert "updated=0" in result.output
    assert "failed=5" in result.output

    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        assert db_session.get(HomePagePhoto, records[title].id).cloudinary_public_id == old_pid


def test_15_cloudinary_timeout_network_failure_fails_closed(runner, db_session, configured_cloudinary):
    """Cloudinary timeout/network errors fail closed and perform zero database updates."""
    records = _seed_five_obsolete_records(db_session)

    with patch("cloudinary.api.resource", side_effect=TimeoutError("Read timed out")):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "cloudinary_network_error" in result.output
    assert "updated=0" in result.output
    assert "failed=5" in result.output

    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        assert db_session.get(HomePagePhoto, records[title].id).cloudinary_public_id == old_pid


def test_16_missing_cloudinary_credentials_fails_closed_even_in_testing(runner, app, db_session, monkeypatch):
    """Missing Cloudinary credentials fail closed even when TESTING=True, with zero DB writes."""
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "CLOUDINARY_CLOUD_NAME", None)
    monkeypatch.setitem(app.config, "CLOUDINARY_API_KEY", None)
    monkeypatch.setitem(app.config, "CLOUDINARY_API_SECRET", None)
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_SECRET", raising=False)

    records = _seed_five_obsolete_records(db_session)

    result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "cloudinary_credentials_missing" in result.output
    assert "updated=0" in result.output
    assert "failed=5" in result.output

    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        assert db_session.get(HomePagePhoto, records[title].id).cloudinary_public_id == old_pid


def test_17_replacement_public_id_already_used_by_another_record(runner, db_session, configured_cloudinary):
    """If another row already holds the replacement public ID, reconciliation fails safely and aborts."""
    obsolete_row = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/ztowroteennxanfaz77q",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old.jpg",
        alt_text="Obsolete row",
        display_order=22,
        is_active=False,
    )
    other_row = HomePagePhoto(
        title="Unrelated Custom Title",
        cloudinary_public_id="factbox/home_hero/gh9oyi8yzicb9a8myb3r",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/new.jpg",
        alt_text="Already using replacement ID",
        display_order=99,
        is_active=True,
    )
    db_session.add_all([obsolete_row, other_row])
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "replacement_public_id_already_in_use" in result.output
    assert "updated=0" in result.output

    assert db_session.get(HomePagePhoto, obsolete_row.id).cloudinary_public_id == "factbox/home_hero/ztowroteennxanfaz77q"
    assert db_session.get(HomePagePhoto, other_row.id).cloudinary_public_id == "factbox/home_hero/gh9oyi8yzicb9a8myb3r"


def test_18_renamed_title_with_obsolete_public_id_not_modified(runner, db_session, configured_cloudinary):
    """A record whose title was renamed by an admin is reported missing and not modified silently."""
    renamed = HomePagePhoto(
        title="Admin Renamed Storytelling Feature",
        cloudinary_public_id="factbox/home_hero/ztowroteennxanfaz77q",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old.jpg",
        alt_text="Renamed record",
        display_order=22,
        is_active=True,
    )
    db_session.add(renamed)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    assert "missing=5" in result.output
    assert "updated=0" in result.output

    refreshed = db_session.get(HomePagePhoto, renamed.id)
    assert refreshed.cloudinary_public_id == "factbox/home_hero/ztowroteennxanfaz77q"
    assert refreshed.title == "Admin Renamed Storytelling Feature"


def test_19_reordered_slot_safe_title_matching(runner, db_session, configured_cloudinary):
    """An admin-reordered display_order still matches safely by unique title + expected old public ID."""
    reordered = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/ztowroteennxanfaz77q",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/old.jpg",
        alt_text="Reordered storytelling photo",
        display_order=77,
        is_active=True,
    )
    db_session.add(reordered)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 0
    assert "updated=1" in result.output
    assert "slot=77" in result.output

    refreshed = db_session.get(HomePagePhoto, reordered.id)
    assert refreshed.cloudinary_public_id == "factbox/home_hero/gh9oyi8yzicb9a8myb3r"
    assert refreshed.display_order == 77
    assert refreshed.is_active is True


def test_20_seed_home_photos_exact_old_to_new_mapping_enforcement(runner, db_session, configured_cloudinary):
    """seed-home-photos only replaces an obsolete ID when it maps to that title's exact target replacement."""
    # Place Slot 22's obsolete ID under Slot 4's title (wrong pairing!)
    mismatched = HomePagePhoto(
        title="Camera Operations & Lighting",
        cloudinary_public_id="factbox/home_hero/ztowroteennxanfaz77q",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/wrong_pair.jpg",
        alt_text="Mismatched obsolete ID",
        display_order=4,
        is_active=True,
    )
    db_session.add(mismatched)
    db_session.commit()

    result = runner.invoke(args=["seed-home-photos"])
    assert result.exit_code == 0

    refreshed = db_session.get(HomePagePhoto, mismatched.id)
    # Must NOT have been rewritten to Slot 4's replacement because ztowroteennxanfaz77q does not map to gk5kxanaxpc5ex6hhi0i
    assert refreshed.cloudinary_public_id == "factbox/home_hero/ztowroteennxanfaz77q"


def test_21_seed_home_photos_duplicate_cleanup_scoped_to_seeded_titles(runner, db_session, configured_cloudinary):
    """seed-home-photos duplicate-title cleanup must never delete unrelated admin-created records."""
    admin_1 = HomePagePhoto(
        title="Custom Admin Event Gallery",
        cloudinary_public_id="factbox/home_hero/custom_admin_event_01",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/custom_admin_event_01.jpg",
        alt_text="Admin event photo 1",
        display_order=90,
        is_active=True,
    )
    admin_2 = HomePagePhoto(
        title="Custom Admin Event Gallery",
        cloudinary_public_id="factbox/home_hero/custom_admin_event_02",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/custom_admin_event_02.jpg",
        alt_text="Admin event photo 2",
        display_order=91,
        is_active=True,
    )
    db_session.add_all([admin_1, admin_2])
    db_session.commit()

    result = runner.invoke(args=["seed-home-photos"])
    assert result.exit_code == 0

    custom_rows = HomePagePhoto.query.filter_by(title="Custom Admin Event Gallery").all()
    assert len(custom_rows) == 2
    assert {r.cloudinary_public_id for r in custom_rows} == {
        "factbox/home_hero/custom_admin_event_01",
        "factbox/home_hero/custom_admin_event_02",
    }


def test_22_secret_non_leakage_in_cli_output_and_logs(runner, app, db_session, configured_cloudinary, caplog):
    """Cloudinary API secrets and database URLs must never appear in CLI output or log records."""
    secret_val = app.config["CLOUDINARY_API_SECRET"]
    db_uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    _seed_five_obsolete_records(db_session)

    # Simulate an exception whose message contains sensitive values (to verify sanitized logging)
    leaking_exc = RuntimeError(f"Upstream failure with api_secret={secret_val} db={db_uri}")

    with caplog.at_level(logging.DEBUG), patch("cloudinary.api.resource", side_effect=leaking_exc):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert secret_val not in result.output
    if db_uri:
        assert db_uri not in result.output

    for rec in caplog.records:
        msg = rec.getMessage()
        assert secret_val not in msg
        if db_uri:
            assert db_uri not in msg


def test_23_all_or_nothing_abort_on_ambiguity_with_other_valid_records(runner, db_session, configured_cloudinary):
    """If 1 mapping is ambiguous and 4 are valid, --apply aborts all 4 so zero DB rows change."""
    records = _seed_five_obsolete_records(db_session)
    # Add a duplicate for Visual Storytelling Unit
    extra_dup = HomePagePhoto(
        title="Visual Storytelling Unit",
        cloudinary_public_id="factbox/home_hero/extra_ambiguous_pid",
        secure_url="https://res.cloudinary.com/qvv0ipup/image/upload/v1/extra.jpg",
        alt_text="Extra duplicate",
        display_order=22,
        is_active=False,
    )
    db_session.add(extra_dup)
    db_session.commit()

    with patch("cloudinary.api.resource", side_effect=_fake_cloudinary_resource_ok):
        result = runner.invoke(args=["reconcile-home-photo-refs", "--apply"])

    assert result.exit_code == 1
    assert "ambiguous_duplicate_match" in result.output
    assert "ABORTED" in result.output
    assert "updated=0" in result.output

    for title, (_, old_pid, _) in EXPECTED_MAPPINGS.items():
        assert db_session.get(HomePagePhoto, records[title].id).cloudinary_public_id == old_pid


def test_24_unexpected_cloudinary_api_payload_fails_closed(app, configured_cloudinary):
    """Unexpected or mismatched Cloudinary API responses fail closed without generating a URL."""
    with app.app_context(), patch("cloudinary.api.resource", return_value={"public_id": "wrong/id"}):
        ok, url, err = verify_cloudinary_image_asset("factbox/home_hero/gh9oyi8yzicb9a8myb3r")
        assert ok is False
        assert url is None
        assert err == "cloudinary_unexpected_response"
