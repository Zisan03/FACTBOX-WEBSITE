"""Regression test suite for Cloudinary Shared/System Asset Deletion Protection (Security Batch 2, Step 3).

Verifies:
- Centralized delete_cloudinary_asset_if_safe() protects SYSTEM_SHOWCASE_PIDS,
  SYSTEM_PARTNER_LOGO_PIDS, SYSTEM_VIDEO_PIDS, and cross-table references across
  HomePagePhoto, PartnerLogo, PortfolioImage, and WebsiteMedia
- delete_project() preserves shared and system assets and never deletes on DB commit failure
- edit_partner_logo() commits PostgreSQL BEFORE deleting old Cloudinary asset, cleans up newly
  uploaded orphan on DB commit failure while preserving old asset, preserves shared/system old
  assets, and keeps DB consistent if remote Cloudinary deletion fails
- delete_project_image() enforces project-image ownership (404 on cross-project mismatch)
- Existing safe delete wrappers preserve shared/system assets, record tombstones, and pass
  resource_type="video" for WebsiteMedia videos
"""
import io
from unittest.mock import patch
import pytest

from app.extensions import db
from app.models.content import PartnerLogo
from app.models.home_photo import HomePagePhoto
from app.models.media import WebsiteMedia
from app.models.portfolio import PortfolioCategory, PortfolioImage, PortfolioProject
from app.models.tombstone import MediaDeletionTombstone
from app.services.media import (
    SYSTEM_PARTNER_LOGO_PIDS,
    SYSTEM_SHOWCASE_PIDS,
    SYSTEM_VIDEO_PIDS,
    delete_cloudinary_asset_if_safe,
    delete_home_page_photo_safely,
    delete_partner_logo_safely,
    delete_portfolio_image_safely,
    delete_website_media_safely,
)

VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 100


def login_admin(client, sample_admin):
    """Authenticate test client as sample administrator."""
    return client.post(
        "/admin/login",
        data={
            "email": sample_admin.email,
            "password": "SecurePassword2026!",
        },
        follow_redirects=True,
    )


def _create_project_with_image(db_session, slug_suffix: str, public_id: str) -> tuple[PortfolioProject, PortfolioImage]:
    """Create a PortfolioCategory, PortfolioProject, and attached PortfolioImage."""
    cat = PortfolioCategory.query.filter_by(slug="del-prot-cat").first()
    if not cat:
        cat = PortfolioCategory(name="Deletion Protection Cat", slug="del-prot-cat", is_active=True)
        db_session.add(cat)
        db_session.flush()

    proj = PortfolioProject(
        title=f"Project {slug_suffix}",
        slug=f"project-{slug_suffix}",
        summary="Test project summary",
        description="Test project description",
        category_id=cat.id,
        status="draft",
    )
    db_session.add(proj)
    db_session.flush()

    img = PortfolioImage(
        project_id=proj.id,
        cloudinary_public_id=public_id,
        secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{public_id}.jpg",
        alt_text=f"Alt for {slug_suffix}",
        display_order=0,
    )
    db_session.add(img)
    db_session.commit()
    return proj, img


# ============================================================================
# A. Shared Assets Protection (Project Deletion & Cross-Table References)
# ============================================================================

def test_delete_project_preserves_asset_shared_with_home_page_photo(client, sample_admin, db_session):
    """Deleting a project preserves Cloudinary asset still referenced by HomePagePhoto."""
    login_admin(client, sample_admin)
    shared_pid = "factbox/shared/proj_and_home_01"

    proj, _ = _create_project_with_image(db_session, "shared-home", shared_pid)
    hp = HomePagePhoto(
        title="Shared Home Photo",
        cloudinary_public_id=shared_pid,
        secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_pid}.jpg",
        alt_text="Shared home alt",
        is_active=True,
    )
    db_session.add(hp)
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        res = client.post(f"/admin/projects/{proj.id}/delete", follow_redirects=True)
        assert res.status_code == 200
        mock_destroy.assert_not_called()

    assert db_session.get(PortfolioProject, proj.id) is None
    assert db_session.get(HomePagePhoto, hp.id) is not None


def test_delete_project_preserves_asset_shared_with_partner_logo(client, sample_admin, db_session):
    """Deleting a project preserves Cloudinary asset still referenced by PartnerLogo."""
    login_admin(client, sample_admin)
    shared_pid = "factbox/shared/proj_and_partner_01"

    proj, _ = _create_project_with_image(db_session, "shared-partner", shared_pid)
    logo = PartnerLogo(
        name="Shared Logo Org",
        logo_cloudinary_public_id=shared_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_pid}.png",
        alt_text="Shared logo alt",
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        res = client.post(f"/admin/projects/{proj.id}/delete", follow_redirects=True)
        assert res.status_code == 200
        mock_destroy.assert_not_called()

    assert db_session.get(PortfolioProject, proj.id) is None
    assert db_session.get(PartnerLogo, logo.id) is not None


def test_delete_project_preserves_asset_shared_with_website_media(client, sample_admin, db_session):
    """Deleting a project preserves Cloudinary asset still referenced by WebsiteMedia."""
    login_admin(client, sample_admin)
    shared_pid = "factbox/shared/proj_and_wm_01"

    proj, _ = _create_project_with_image(db_session, "shared-wm", shared_pid)
    wm = WebsiteMedia(
        title="Shared Website Media",
        category="website_media",
        media_type="image",
        cloudinary_public_id=shared_pid,
        secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_pid}.jpg",
        status="active",
    )
    db_session.add(wm)
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        res = client.post(f"/admin/projects/{proj.id}/delete", follow_redirects=True)
        assert res.status_code == 200
        mock_destroy.assert_not_called()

    assert db_session.get(PortfolioProject, proj.id) is None
    assert db_session.get(WebsiteMedia, wm.id) is not None


def test_safe_deletion_helper_preserves_asset_referenced_by_portfolio_image(db_session):
    """delete_cloudinary_asset_if_safe() preserves an asset still referenced by a PortfolioImage."""
    pid = "factbox/shared/still_in_portfolio_01"
    _create_project_with_image(db_session, "still-ref", pid)

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        result = delete_cloudinary_asset_if_safe(pid, resource_type="image")
        assert result is False
        mock_destroy.assert_not_called()


def test_delete_project_destroys_unshared_non_system_asset_after_commit(client, sample_admin, db_session):
    """Deleting a project with an unshared, non-system image removes it from Cloudinary after commit."""
    login_admin(client, sample_admin)
    unique_pid = "factbox/portfolio/unshared_project_img_01"
    proj, _ = _create_project_with_image(db_session, "unshared", unique_pid)

    with patch("app.services.media.delete_image_from_cloudinary", return_value=True) as mock_destroy:
        res = client.post(f"/admin/projects/{proj.id}/delete", follow_redirects=True)
        assert res.status_code == 200
        mock_destroy.assert_called_once_with(unique_pid)

    assert db_session.get(PortfolioProject, proj.id) is None


# ============================================================================
# B. System Assets Protection
# ============================================================================

@pytest.mark.parametrize(
    "system_pid, resource_type",
    [
        (next(iter(SYSTEM_SHOWCASE_PIDS)), "image"),
        (next(iter(SYSTEM_PARTNER_LOGO_PIDS)), "image"),
        (next(iter(SYSTEM_VIDEO_PIDS)), "video"),
        ("  " + next(iter(SYSTEM_SHOWCASE_PIDS)) + "  ", "image"),
    ],
)
def test_centralized_helper_never_deletes_system_assets(db_session, system_pid, resource_type):
    """delete_cloudinary_asset_if_safe() never deletes SYSTEM_SHOWCASE_PIDS, SYSTEM_PARTNER_LOGO_PIDS, or SYSTEM_VIDEO_PIDS."""
    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        result = delete_cloudinary_asset_if_safe(system_pid, resource_type=resource_type)
        assert result is False
        mock_destroy.assert_not_called()


def test_delete_project_preserves_system_showcase_asset(client, sample_admin, db_session):
    """Deleting a project whose image points to a SYSTEM_SHOWCASE_PIDS asset preserves it in Cloudinary."""
    login_admin(client, sample_admin)
    system_pid = next(iter(SYSTEM_SHOWCASE_PIDS))
    proj, _ = _create_project_with_image(db_session, "sys-showcase", system_pid)

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        res = client.post(f"/admin/projects/{proj.id}/delete", follow_redirects=True)
        assert res.status_code == 200
        mock_destroy.assert_not_called()

    assert db_session.get(PortfolioProject, proj.id) is None


# ============================================================================
# C. Partner Logo Replacement (edit_partner_logo Transaction Ordering & Safety)
# ============================================================================

def test_edit_partner_logo_deletes_old_unique_asset_only_after_db_commit(client, sample_admin, db_session):
    """edit_partner_logo() commits PostgreSQL first, then deletes unshared non-system old asset."""
    login_admin(client, sample_admin)
    old_pid = "factbox/partner_logos/custom_old_unique_01"
    new_pid = "factbox/partner_logos/custom_new_unique_02"

    logo = PartnerLogo(
        name="Custom Unique Partner",
        logo_cloudinary_public_id=old_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{old_pid}.png",
        alt_text="Custom unique alt",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    call_order = []
    original_commit = db.session.commit

    def tracked_commit():
        call_order.append("db_commit")
        return original_commit()

    def tracked_destroy(public_id, *args, **kwargs):
        call_order.append(("cloudinary_destroy", public_id))
        return True

    mock_upload = {
        "public_id": new_pid,
        "secure_url": f"https://res.cloudinary.com/factbox/image/upload/v1/{new_pid}.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.blueprints.admin.routes.upload_image_to_cloudinary", return_value=mock_upload):
        with patch.object(db.session, "commit", side_effect=tracked_commit):
            with patch("app.services.media.delete_image_from_cloudinary", side_effect=tracked_destroy):
                res = client.post(
                    f"/admin/partner-logos/{logo.id}/edit",
                    data={
                        "logo_file": (io.BytesIO(VALID_PNG_BYTES), "new_logo.png", "image/png"),
                        "name": "Custom Unique Partner Updated",
                        "website_url": "https://partner.example.org",
                        "alt_text": "Updated alt",
                        "display_order": "1",
                        "is_published": "y",
                    },
                    content_type="multipart/form-data",
                    follow_redirects=True,
                )

    assert res.status_code == 200
    assert "db_commit" in call_order
    assert ("cloudinary_destroy", old_pid) in call_order
    # First DB commit (the logo update) MUST occur before Cloudinary destroy
    assert call_order.index("db_commit") < call_order.index(("cloudinary_destroy", old_pid))

    db_session.refresh(logo)
    assert logo.logo_cloudinary_public_id == new_pid


def test_edit_partner_logo_preserves_old_shared_asset(client, sample_admin, db_session):
    """Replacing a partner logo preserves the old Cloudinary asset when shared with another record."""
    login_admin(client, sample_admin)
    shared_old_pid = "factbox/partner_logos/shared_old_01"
    new_pid = "factbox/partner_logos/replacement_new_01"

    logo = PartnerLogo(
        name="Shared Replace Partner",
        logo_cloudinary_public_id=shared_old_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_old_pid}.png",
        alt_text="Shared replace alt",
        display_order=1,
        is_published=True,
    )
    wm = WebsiteMedia(
        title="Brand Archive Copy",
        category="brand_asset",
        media_type="image",
        cloudinary_public_id=shared_old_pid,
        secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_old_pid}.png",
        status="active",
    )
    db_session.add_all([logo, wm])
    db_session.commit()

    mock_upload = {
        "public_id": new_pid,
        "secure_url": f"https://res.cloudinary.com/factbox/image/upload/v1/{new_pid}.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.blueprints.admin.routes.upload_image_to_cloudinary", return_value=mock_upload):
        with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
            res = client.post(
                f"/admin/partner-logos/{logo.id}/edit",
                data={
                    "logo_file": (io.BytesIO(VALID_PNG_BYTES), "new_logo.png", "image/png"),
                    "name": "Shared Replace Partner",
                    "alt_text": "Shared replace alt",
                    "display_order": "1",
                    "is_published": "y",
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )

    assert res.status_code == 200
    mock_destroy.assert_not_called()
    db_session.refresh(logo)
    assert logo.logo_cloudinary_public_id == new_pid


def test_edit_partner_logo_preserves_old_system_partner_asset(client, sample_admin, db_session):
    """Replacing a seeded system partner logo preserves the canonical SYSTEM_PARTNER_LOGO_PIDS asset."""
    login_admin(client, sample_admin)
    system_pid = next(iter(SYSTEM_PARTNER_LOGO_PIDS))
    new_pid = "factbox/partner_logos/custom_mercy_override_01"

    logo = PartnerLogo(
        name="Mercy Corps",
        logo_cloudinary_public_id=system_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{system_pid}.png",
        alt_text="Mercy Corps official emblem",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    mock_upload = {
        "public_id": new_pid,
        "secure_url": f"https://res.cloudinary.com/factbox/image/upload/v1/{new_pid}.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.blueprints.admin.routes.upload_image_to_cloudinary", return_value=mock_upload):
        with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
            res = client.post(
                f"/admin/partner-logos/{logo.id}/edit",
                data={
                    "logo_file": (io.BytesIO(VALID_PNG_BYTES), "new_mercy.png", "image/png"),
                    "name": "Mercy Corps",
                    "alt_text": "Mercy Corps updated emblem",
                    "display_order": "1",
                    "is_published": "y",
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )

    assert res.status_code == 200
    mock_destroy.assert_not_called()
    db_session.refresh(logo)
    assert logo.logo_cloudinary_public_id == new_pid


def test_edit_partner_logo_db_commit_failure_preserves_old_and_cleans_new_orphan(client, sample_admin, db_session):
    """If PostgreSQL commit fails during partner logo replacement, old asset is preserved and new orphan is cleaned up."""
    login_admin(client, sample_admin)
    old_pid = "factbox/partner_logos/commit_fail_old_01"
    new_pid = "factbox/partner_logos/commit_fail_new_orphan_02"

    logo = PartnerLogo(
        name="Commit Fail Partner",
        logo_cloudinary_public_id=old_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{old_pid}.png",
        alt_text="Commit fail alt",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    mock_upload = {
        "public_id": new_pid,
        "secure_url": f"https://res.cloudinary.com/factbox/image/upload/v1/{new_pid}.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.blueprints.admin.routes.upload_image_to_cloudinary", return_value=mock_upload):
        with patch("app.blueprints.admin.routes.delete_image_from_cloudinary", return_value=True) as mock_orphan_cleanup:
            with patch("app.services.media.delete_image_from_cloudinary") as mock_old_destroy:
                with patch.object(db.session, "commit", side_effect=RuntimeError("Simulated PostgreSQL commit error")):
                    res = client.post(
                        f"/admin/partner-logos/{logo.id}/edit",
                        data={
                            "logo_file": (io.BytesIO(VALID_PNG_BYTES), "new_logo.png", "image/png"),
                            "name": "Commit Fail Partner Updated",
                            "alt_text": "Commit fail alt",
                            "display_order": "1",
                            "is_published": "y",
                        },
                        content_type="multipart/form-data",
                        follow_redirects=True,
                    )

    assert res.status_code == 200
    assert "unexpected error" in res.get_data(as_text=True).lower()
    # Newly uploaded orphan was cleaned up; old asset was NEVER destroyed
    mock_orphan_cleanup.assert_called_once_with(new_pid)
    mock_old_destroy.assert_not_called()

    db_session.expire_all()
    persisted = db_session.get(PartnerLogo, logo.id)
    assert persisted.logo_cloudinary_public_id == old_pid
    assert persisted.name == "Commit Fail Partner"


def test_edit_partner_logo_cloudinary_delete_failure_keeps_committed_db_record(client, sample_admin, db_session):
    """If remote Cloudinary deletion of old asset returns False, the committed PostgreSQL update remains intact."""
    login_admin(client, sample_admin)
    old_pid = "factbox/partner_logos/remote_fail_old_01"
    new_pid = "factbox/partner_logos/remote_fail_new_02"

    logo = PartnerLogo(
        name="Remote Fail Partner",
        logo_cloudinary_public_id=old_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{old_pid}.png",
        alt_text="Remote fail alt",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    mock_upload = {
        "public_id": new_pid,
        "secure_url": f"https://res.cloudinary.com/factbox/image/upload/v1/{new_pid}.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.blueprints.admin.routes.upload_image_to_cloudinary", return_value=mock_upload):
        with patch("app.services.media.delete_image_from_cloudinary", return_value=False) as mock_destroy:
            res = client.post(
                f"/admin/partner-logos/{logo.id}/edit",
                data={
                    "logo_file": (io.BytesIO(VALID_PNG_BYTES), "new_logo.png", "image/png"),
                    "name": "Remote Fail Partner Updated",
                    "alt_text": "Remote fail alt updated",
                    "display_order": "2",
                    "is_published": "y",
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )

    assert res.status_code == 200
    assert "updated successfully" in res.get_data(as_text=True)
    mock_destroy.assert_called_once_with(old_pid)

    db_session.refresh(logo)
    assert logo.logo_cloudinary_public_id == new_pid
    assert logo.name == "Remote Fail Partner Updated"


# ============================================================================
# D. Project-Image Ownership Verification (delete_project_image)
# ============================================================================

def test_delete_project_image_enforces_project_ownership(client, sample_admin, db_session):
    """Deleting an image via another project's route returns 404 and leaves the unrelated image intact."""
    login_admin(client, sample_admin)

    proj_a, img_a = _create_project_with_image(db_session, "owner-a", "factbox/portfolio/owner_a_01")
    proj_b, img_b = _create_project_with_image(db_session, "owner-b", "factbox/portfolio/owner_b_01")

    # 1. Cross-project delete attempt MUST return 404 and touch neither DB nor Cloudinary
    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        bad_res = client.post(f"/admin/projects/{proj_a.id}/images/{img_b.id}/delete")
        assert bad_res.status_code == 404
        mock_destroy.assert_not_called()

    assert db_session.get(PortfolioImage, img_b.id) is not None

    # 2. Matching project/image delete succeeds
    with patch("app.services.media.delete_image_from_cloudinary", return_value=True) as mock_destroy:
        ok_res = client.post(
            f"/admin/projects/{proj_a.id}/images/{img_a.id}/delete",
            follow_redirects=True,
        )
        assert ok_res.status_code == 200
        mock_destroy.assert_called_once_with("factbox/portfolio/owner_a_01")

    assert db_session.get(PortfolioImage, img_a.id) is None
    assert db_session.get(PortfolioImage, img_b.id) is not None


# ============================================================================
# E. Safe Deletion Wrappers (Shared, System, Tombstone & Video Resource Type)
# ============================================================================

def test_safe_delete_wrappers_preserve_system_and_shared_assets_and_keep_tombstones(db_session):
    """All safe delete wrappers preserve system/shared assets, record tombstones, and pass video resource_type."""
    # 1. System video in WebsiteMedia -> tombstone created, Cloudinary NOT destroyed
    sys_video_pid = next(iter(SYSTEM_VIDEO_PIDS))
    sys_vid = WebsiteMedia(
        title="System Video Guard Test",
        category="homepage_video",
        media_type="video",
        cloudinary_public_id=sys_video_pid,
        secure_url=f"https://res.cloudinary.com/factbox/video/upload/v1/{sys_video_pid}.mp4",
        status="active",
    )
    # 2. Non-system video in WebsiteMedia -> tombstone created, Cloudinary destroyed with resource_type='video'
    custom_video_pid = "factbox/videos/custom_unshared_video_99"
    custom_vid = WebsiteMedia(
        title="Custom Video Delete Test",
        category="homepage_video",
        media_type="video",
        cloudinary_public_id=custom_video_pid,
        secure_url=f"https://res.cloudinary.com/factbox/video/upload/v1/{custom_video_pid}.mp4",
        status="active",
    )
    # 3. Shared PortfolioImage & HomePagePhoto -> deleting PortfolioImage preserves Cloudinary asset
    shared_pid = "factbox/shared/wrapper_shared_01"
    _, proj_img = _create_project_with_image(db_session, "wrapper-shared", shared_pid)
    hp = HomePagePhoto(
        title="Wrapper Shared Home",
        cloudinary_public_id=shared_pid,
        secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{shared_pid}.jpg",
        alt_text="Wrapper shared alt",
        is_active=True,
    )
    # 4. System PartnerLogo -> deleting PartnerLogo records tombstone and preserves Cloudinary asset
    sys_logo_pid = next(iter(SYSTEM_PARTNER_LOGO_PIDS))
    sys_logo = PartnerLogo(
        name="System Logo Guard Test",
        logo_cloudinary_public_id=sys_logo_pid,
        logo_secure_url=f"https://res.cloudinary.com/factbox/image/upload/v1/{sys_logo_pid}.png",
        alt_text="System logo alt",
        is_published=True,
    )
    db_session.add_all([sys_vid, custom_vid, hp, sys_logo])
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary", return_value=True) as mock_destroy:
        assert delete_website_media_safely(sys_vid.id, admin_email="admin@factbox.com") is True
        mock_destroy.assert_not_called()

        assert delete_website_media_safely(custom_vid.id, admin_email="admin@factbox.com") is True
        mock_destroy.assert_called_once_with(custom_video_pid, resource_type="video")
        mock_destroy.reset_mock()

        assert delete_portfolio_image_safely(proj_img.id, admin_email="admin@factbox.com") is True
        mock_destroy.assert_not_called()

        assert delete_partner_logo_safely(sys_logo.id, admin_email="admin@factbox.com") is True
        mock_destroy.assert_not_called()

        # Deleting the last remaining HomePagePhoto reference to shared_pid now cleans it up
        assert delete_home_page_photo_safely(hp.id, admin_email="admin@factbox.com") is True
        mock_destroy.assert_called_once_with(shared_pid)

    # Confirm tombstones recorded
    assert MediaDeletionTombstone.query.filter_by(asset_type="website_media", cloudinary_public_id=sys_video_pid).first() is not None
    assert MediaDeletionTombstone.query.filter_by(asset_type="website_media", cloudinary_public_id=custom_video_pid).first() is not None
    assert MediaDeletionTombstone.query.filter_by(asset_type="portfolio_image", cloudinary_public_id=shared_pid).first() is not None
    assert MediaDeletionTombstone.query.filter_by(asset_type="partner_logo", cloudinary_public_id=sys_logo_pid).first() is not None
    assert MediaDeletionTombstone.query.filter_by(asset_type="home_page_photo", cloudinary_public_id=shared_pid).first() is not None

