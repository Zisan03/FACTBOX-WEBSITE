"""Comprehensive automated test suite for Central Media Library (Step 2).

Enforces:
1. Authorized access to the Media Library.
2. Unauthorized access rejection.
3. Image upload (server validation & Cloudinary mock).
4. Video upload (YouTube URL validation & storage).
5. Media search (title, caption, public ID).
6. Media type filtering (image vs video).
7. Status filtering (active, unpublished, archived, deleted).
8. Editing media metadata (title, alt text, caption).
9. Publishing media.
10. Unpublishing media.
11. Archiving media (reversible, no tombstone, no Cloudinary destruction).
12. Restoring archived media.
13. Permanent deletion with tombstone creation.
14. Deliberate restoration from tombstone when Cloudinary asset exists.
15. Rejection of restoration when Cloudinary asset is missing.
16. Shared asset protection (Cloudinary asset preserved if referenced elsewhere).
"""
import io
import uuid
from unittest.mock import patch
import pytest

from app.models.home_photo import HomePagePhoto
from app.models.content import PartnerLogo
from app.models.portfolio import PortfolioCategory, PortfolioProject, PortfolioImage, PortfolioVideo
from app.models.media import WebsiteMedia
from app.models.tombstone import MediaDeletionTombstone
from app.services.media import (
    save_website_media_safely,
    delete_website_media_safely,
    restore_deleted_media,
    count_cloudinary_references,
)


@pytest.fixture
def auth_client(client, sample_admin):
    """Authenticate sample admin user via login form."""
    client.post(
        "/admin/login",
        data={
            "email": sample_admin.email,
            "password": "SecurePassword2026!",
        },
        follow_redirects=True,
    )
    return client


@pytest.fixture
def sample_project(db_session):
    """Create a sample portfolio project."""
    cat = PortfolioCategory(name="Environment", slug="environment")
    db_session.add(cat)
    db_session.commit()

    proj = PortfolioProject(
        title="Turkana Documentary",
        slug="turkana-documentary",
        summary="Documentary on renewable energy",
        description="Comprehensive field work description",
        category_id=cat.id,
        status="published",
    )
    db_session.add(proj)
    db_session.commit()
    return proj


def test_1_authorized_access_to_media_library(auth_client, db_session):
    """Authorized administrator can access the Central Media Library."""
    # Seed one active hero photo
    hp = HomePagePhoto(
        title="Field Cinematography",
        cloudinary_public_id="factbox/home_hero/test_cinematography",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/home_hero/test_cinematography.jpg",
        alt_text="Documentary filming in Turkana",
        is_active=True,
    )
    db_session.add(hp)
    db_session.commit()

    response = auth_client.get("/admin/media-library")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert "Central Media Library" in html
    assert "Universal Asset Repository" in html
    assert "Field Cinematography" in html
    assert "Active / Published" in html


def test_2_unauthorized_access_rejected(client):
    """Anonymous visitors are redirected to the admin login page."""
    response = client.get("/admin/media-library", follow_redirects=False)
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]

    upload_resp = client.get("/admin/media-library/upload", follow_redirects=False)
    assert upload_resp.status_code == 302
    assert "/admin/login" in upload_resp.headers["Location"]


def test_3_image_upload_success(auth_client, db_session):
    """Uploading an image registers it in Cloudinary and commits to PostgreSQL."""
    valid_png_header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 50

    mock_upload = {
        "public_id": "factbox/brand/factbox_crest",
        "secure_url": "https://res.cloudinary.com/factbox/image/upload/v1/factbox/brand/factbox_crest.png",
        "width": 800,
        "height": 600,
        "format": "png",
        "bytes": len(valid_png_header),
    }

    with patch("app.services.media.upload_image_to_cloudinary", return_value=mock_upload):
        data = {
            "media_type": "image",
            "destination": "brand_asset",
            "title": "Official Brand Crest",
            "alt_text": "Fact Box Consult Official Crest",
            "caption": "Primary brand identity emblem",
            "display_order": "0",
            "status": "active",
            "image_file": (io.BytesIO(valid_png_header), "crest.png", "image/png"),
        }
        response = auth_client.post("/admin/media-library/upload", data=data, follow_redirects=True)
        assert response.status_code == 200
        html = response.data.decode("utf-8")
        assert "Media asset &#39;Official Brand Crest&#39; registered successfully" in html or "registered successfully" in html

    created = WebsiteMedia.query.filter_by(cloudinary_public_id="factbox/brand/factbox_crest").first()
    assert created is not None
    assert created.title == "Official Brand Crest"
    assert created.status == "active"
    assert created.category == "brand_asset"
    assert created.media_type == "image"


def test_4_video_upload_success(auth_client, sample_project, db_session):
    """Uploading a YouTube video validates the URL and stores video metadata."""
    data = {
        "media_type": "video",
        "destination": "portfolio_video",
        "project_id": str(sample_project.id),
        "title": "Clean Energy Documentary Feature",
        "youtube_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "display_order": "1",
        "status": "active",
    }
    response = auth_client.post("/admin/media-library/upload", data=data, follow_redirects=True)
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert "Portfolio video" in html or "added" in html

    vid = PortfolioVideo.query.filter_by(youtube_video_id="dQw4w9WgXcQ").first()
    assert vid is not None
    assert vid.title == "Clean Energy Documentary Feature"
    assert vid.project_id == sample_project.id


def test_5_media_search(auth_client, db_session):
    """Search queries match titles, alt text, or captions and filter out non-matches."""
    wm1 = WebsiteMedia(
        title="Strategic Governance Framework",
        alt_text="Governance graphic",
        status="active",
        category="brand_asset",
        media_type="image",
    )
    wm2 = WebsiteMedia(
        title="Field Biodiversity Audit",
        alt_text="Wildlife survey photo",
        status="active",
        category="website_media",
        media_type="image",
    )
    db_session.add_all([wm1, wm2])
    db_session.commit()

    # Search for 'governance'
    resp = auth_client.get("/admin/media-library?status=active&q=governance")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "Strategic Governance Framework" in html
    assert "Field Biodiversity Audit" not in html

    # Search for 'wildlife' (in alt text)
    resp2 = auth_client.get("/admin/media-library?status=active&q=wildlife")
    assert resp2.status_code == 200
    html2 = resp2.data.decode("utf-8")
    assert "Field Biodiversity Audit" in html2
    assert "Strategic Governance Framework" not in html2


def test_6_media_type_filtering(auth_client, db_session):
    """Media type filter isolates photographs from documentary videos."""
    img = WebsiteMedia(
        title="Landscape Photo",
        media_type="image",
        status="active",
        category="website_media",
    )
    vid = WebsiteMedia(
        title="Drone Reel Video",
        media_type="video",
        youtube_video_id="abcdefghijk",
        status="active",
        category="homepage_video",
    )
    db_session.add_all([img, vid])
    db_session.commit()

    # Filter: images only
    resp_img = auth_client.get("/admin/media-library?status=active&type=image")
    html_img = resp_img.data.decode("utf-8")
    assert "Landscape Photo" in html_img
    assert "Drone Reel Video" not in html_img

    # Filter: videos only
    resp_vid = auth_client.get("/admin/media-library?status=active&type=video")
    html_vid = resp_vid.data.decode("utf-8")
    assert "Drone Reel Video" in html_vid
    assert "Landscape Photo" not in html_vid


def test_7_status_filtering(auth_client, db_session):
    """Status filtering isolates active, unpublished, and archived media."""
    active_item = WebsiteMedia(title="Active Brand Logo", status="active")
    unpub_item = WebsiteMedia(title="Unpublished Draft Logo", status="unpublished")
    arch_item = WebsiteMedia(title="Archived 2025 Logo", status="archived")
    db_session.add_all([active_item, unpub_item, arch_item])
    db_session.commit()

    # Active Tab
    resp_act = auth_client.get("/admin/media-library?status=active")
    assert "Active Brand Logo" in resp_act.data.decode("utf-8")
    assert "Unpublished Draft Logo" not in resp_act.data.decode("utf-8")
    assert "Archived 2025 Logo" not in resp_act.data.decode("utf-8")

    # Unpublished Tab
    resp_unpub = auth_client.get("/admin/media-library?status=unpublished")
    assert "Unpublished Draft Logo" in resp_unpub.data.decode("utf-8")
    assert "Active Brand Logo" not in resp_unpub.data.decode("utf-8")

    # Archived Tab
    resp_arch = auth_client.get("/admin/media-library?status=archived")
    assert "Archived 2025 Logo" in resp_arch.data.decode("utf-8")
    assert "Active Brand Logo" not in resp_arch.data.decode("utf-8")


def test_8_editing_media_metadata(auth_client, db_session):
    """Updating title, alt text, and caption successfully commits to the database."""
    wm = WebsiteMedia(
        title="Original Title",
        alt_text="Old Alt",
        caption="Old Caption",
        status="unpublished",
    )
    db_session.add(wm)
    db_session.commit()

    edit_data = {
        "title": "Updated Brand Graphic 2026",
        "alt_text": "Updated Alt Text for Accessibility",
        "caption": "Updated editorial notes",
        "display_order": "5",
    }
    resp = auth_client.post(
        f"/admin/media-library/website_media/{wm.id}/edit",
        data=edit_data,
        follow_redirects=True,
    )
    assert resp.status_code == 200

    updated = db_session.get(WebsiteMedia, wm.id)
    assert updated.title == "Updated Brand Graphic 2026"
    assert updated.alt_text == "Updated Alt Text for Accessibility"
    assert updated.caption == "Updated editorial notes"
    assert updated.display_order == 5


def test_9_publishing_media(auth_client, db_session):
    """Publishing moves an unpublished media asset to active status."""
    wm = WebsiteMedia(title="Campaign Banner", status="unpublished")
    db_session.add(wm)
    db_session.commit()

    resp = auth_client.post(f"/admin/media-library/website_media/{wm.id}/publish", follow_redirects=True)
    assert resp.status_code == 200

    updated = db_session.get(WebsiteMedia, wm.id)
    assert updated.status == "active"


def test_10_unpublishing_media(auth_client, db_session):
    """Unpublishing moves an active media asset to unpublished pool."""
    wm = WebsiteMedia(title="Temporary Feature Graphic", status="active")
    db_session.add(wm)
    db_session.commit()

    resp = auth_client.post(f"/admin/media-library/website_media/{wm.id}/unpublish", follow_redirects=True)
    assert resp.status_code == 200

    updated = db_session.get(WebsiteMedia, wm.id)
    assert updated.status == "unpublished"


def test_11_archiving_media(auth_client, db_session):
    """Archiving is reversible, sets archived status, does NOT destroy Cloudinary asset or create tombstone."""
    wm = WebsiteMedia(
        title="Retired Corporate Annual Report",
        cloudinary_public_id="factbox/media/annual_report_2025",
        status="active",
    )
    db_session.add(wm)
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        resp = auth_client.post(f"/admin/media-library/website_media/{wm.id}/archive", follow_redirects=True)
        assert resp.status_code == 200
        # Must NOT destroy Cloudinary file
        mock_destroy.assert_not_called()

    updated = db_session.get(WebsiteMedia, wm.id)
    assert updated.status == "archived"

    # Must NOT create a deletion tombstone
    tombstone = MediaDeletionTombstone.query.filter_by(title_or_name="Retired Corporate Annual Report").first()
    assert tombstone is None


def test_12_restoring_archived_media(auth_client, db_session):
    """Restoring an archived asset returns it to the unpublished pool for review."""
    wm = WebsiteMedia(
        title="Archived Presentation Slide",
        status="archived",
    )
    db_session.add(wm)
    db_session.commit()

    resp = auth_client.post(f"/admin/media-library/website_media/{wm.id}/restore-archive", follow_redirects=True)
    assert resp.status_code == 200

    updated = db_session.get(WebsiteMedia, wm.id)
    assert updated.status == "unpublished"


def test_13_delete_creates_tombstone(auth_client, db_session):
    """Deleting media creates a deletion tombstone record for permanent protection."""
    wm = WebsiteMedia(
        title="Outdated Partner Card",
        cloudinary_public_id="factbox/media/outdated_partner",
        status="active",
    )
    db_session.add(wm)
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary", return_value=True):
        resp = auth_client.post(f"/admin/media-library/website_media/{wm.id}/delete", follow_redirects=True)
        assert resp.status_code == 200

    # PostgreSQL row removed
    assert db_session.get(WebsiteMedia, wm.id) is None

    # Tombstone recorded
    tombstone = MediaDeletionTombstone.query.filter_by(
        asset_type="website_media",
        title_or_name="Outdated Partner Card",
    ).first()
    assert tombstone is not None
    assert tombstone.original_data["title"] == "Outdated Partner Card"


def test_14_restore_deleted_media_from_tombstone(auth_client, db_session):
    """Deliberately restoring from a tombstone recreates the record when Cloudinary asset exists."""
    tombstone = MediaDeletionTombstone(
        asset_type="website_media",
        cloudinary_public_id="factbox/media/restorable_item_01",
        title_or_name="Restorable Climate Infographic",
        original_data={
            "title": "Restorable Climate Infographic",
            "category": "brand_asset",
            "media_type": "image",
            "cloudinary_public_id": "factbox/media/restorable_item_01",
            "secure_url": "https://res.cloudinary.com/factbox/image/upload/v1/factbox/media/restorable_item_01.jpg",
            "alt_text": "Climate infographic chart",
            "status": "unpublished",
            "display_order": 0,
        },
        reason="Manual removal test",
    )
    db_session.add(tombstone)
    db_session.commit()

    # Asset is verified to exist in Cloudinary
    with patch("app.services.media.check_cloudinary_asset_exists", return_value=True):
        resp = auth_client.post(f"/admin/media-library/restore-deleted/{tombstone.id}", follow_redirects=True)
        assert resp.status_code == 200
        html = resp.data.decode("utf-8")
        assert "successfully restored" in html

    # Record recreated in unpublished state for safety
    restored = WebsiteMedia.query.filter_by(cloudinary_public_id="factbox/media/restorable_item_01").first()
    assert restored is not None
    assert restored.title == "Restorable Climate Infographic"
    assert restored.status == "unpublished"

    # Tombstone removed
    assert db_session.get(MediaDeletionTombstone, tombstone.id) is None


def test_15_restore_deleted_media_rejected_when_cloudinary_file_missing(auth_client, db_session):
    """Restoration is refused when the underlying Cloudinary file was destroyed."""
    tombstone = MediaDeletionTombstone(
        asset_type="home_page_photo",
        cloudinary_public_id="factbox/home_hero/missing_file_01",
        title_or_name="Purged Hero Photo",
        original_data={
            "title": "Purged Hero Photo",
            "cloudinary_public_id": "factbox/home_hero/missing_file_01",
        },
        reason="Test purge",
    )
    db_session.add(tombstone)
    db_session.commit()

    # Cloudinary asset does NOT exist
    with patch("app.services.media.check_cloudinary_asset_exists", return_value=False):
        resp = auth_client.post(f"/admin/media-library/restore-deleted/{tombstone.id}", follow_redirects=True)
        assert resp.status_code == 200
        html = resp.data.decode("utf-8")
        assert "no longer available in Cloudinary storage" in html

    # Photo must NOT be restored
    restored = HomePagePhoto.query.filter_by(cloudinary_public_id="factbox/home_hero/missing_file_01").first()
    assert restored is None

    # Tombstone remains intact
    assert db_session.get(MediaDeletionTombstone, tombstone.id) is not None


def test_16_shared_cloudinary_asset_deletion_protection(sample_project, db_session):
    """Deleting one record sharing a Cloudinary public ID does not destroy the file if still used elsewhere."""
    shared_pid = "factbox/shared/community_photo_01"

    # 1. Used in HomePagePhoto
    photo = HomePagePhoto(
        title="Community Photo Hero",
        cloudinary_public_id=shared_pid,
        secure_url=f"https://res.cloudinary.com/factbox/{shared_pid}.jpg",
        alt_text="Community meeting",
    )
    # 2. Used in PortfolioImage
    proj_img = PortfolioImage(
        project_id=sample_project.id,
        cloudinary_public_id=shared_pid,
        secure_url=f"https://res.cloudinary.com/factbox/{shared_pid}.jpg",
        alt_text="Community meeting project photo",
    )
    db_session.add_all([photo, proj_img])
    db_session.commit()

    assert count_cloudinary_references(shared_pid) == 2

    # Delete the HomePagePhoto
    with patch("app.services.media.delete_image_from_cloudinary") as mock_destroy:
        from app.services.media import delete_home_page_photo_safely
        delete_home_page_photo_safely(photo.id)
        # Cloudinary destroy must NOT be called because PortfolioImage still references it!
        mock_destroy.assert_not_called()

    assert count_cloudinary_references(shared_pid) == 1


def test_17_media_library_query_count_bounded_and_batch_references(auth_client, sample_project, db_session):
    """Media library uses bounded O(1) SQL queries and accurately computes shared reference counts."""
    from sqlalchemy import event
    from app.extensions import db
    from app.services.media import count_cloudinary_references_batch

    shared_pid = "factbox/shared/batch_test_01"
    records = [
        HomePagePhoto(
            title="Shared Hero",
            cloudinary_public_id=shared_pid,
            secure_url=f"https://res.cloudinary.com/factbox/{shared_pid}.jpg",
            alt_text="Shared hero",
            is_active=True,
        ),
        PortfolioImage(
            project_id=sample_project.id,
            cloudinary_public_id=shared_pid,
            secure_url=f"https://res.cloudinary.com/factbox/{shared_pid}.jpg",
            alt_text="Shared project photo",
        ),
    ]
    for i in range(12):
        records.append(
            HomePagePhoto(
                title=f"Hero Photo {i}",
                cloudinary_public_id=f"factbox/hero/batch_{i}",
                secure_url=f"https://res.cloudinary.com/factbox/batch_{i}.jpg",
                alt_text=f"Hero {i}",
                is_active=True,
            )
        )
    db_session.add_all(records)
    db_session.commit()

    batch_counts = count_cloudinary_references_batch([shared_pid, "factbox/hero/batch_0"])
    assert batch_counts[shared_pid] == 2
    assert batch_counts["factbox/hero/batch_0"] == 1

    executed_queries = []

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        executed_queries.append(statement)

    event.listen(db.engine, "before_cursor_execute", count_queries)
    try:
        resp = auth_client.get("/admin/media-library")
    finally:
        event.remove(db.engine, "before_cursor_execute", count_queries)

    assert resp.status_code == 200
    assert b"/static/css/main.css?v=3.1" in resp.data
    assert b"/static/img/factbox_logo.png?v=3.1" in resp.data
    assert b"/static/js/main.js?v=3.1" in resp.data
    # 15 media items previously caused ~80+ queries; bounded implementation stays <= 25
    assert len(executed_queries) <= 25

    home_resp = auth_client.get("/")
    assert home_resp.status_code == 200
    assert b"/static/css/main.css?v=3.1" in home_resp.data
    assert b"/static/img/factbox_logo.png?v=3.1" in home_resp.data
    assert b"/static/js/main.js?v=3.1" in home_resp.data


def test_18_cloudinary_video_preview_uses_secure_url_and_video_jpg_thumbnail(auth_client, db_session):
    """Cloudinary WebsiteMedia videos use secure_url for preview and video/jpg poster for thumbnail."""
    video_pid = "factbox/videos/yysipv6v94ru5c4uxmpu"
    video_secure_url = (
        "https://res.cloudinary.com/qvv0ipup/video/upload/v1793829178/"
        "factbox/videos/yysipv6v94ru5c4uxmpu.mp4"
    )
    reel = WebsiteMedia(
        title="Strategic Storytelling Documentary Reel",
        category="homepage_video",
        media_type="video",
        cloudinary_public_id=video_pid,
        secure_url=video_secure_url,
        youtube_video_id=None,
        alt_text="34-second documentary reel",
        status="active",
        display_order=1,
    )
    db_session.add(reel)
    db_session.commit()

    captured_calls = []

    def fake_delivery_url(public_id, **kwargs):
        captured_calls.append((public_id, kwargs))
        r_type = kwargs.get("resource_type", "image")
        fmt = kwargs.get("fetch_format", "auto")
        return f"https://res.cloudinary.com/testcloud/{r_type}/upload/f_{fmt}/{public_id}"

    with patch("app.blueprints.admin.routes.get_optimized_delivery_url", side_effect=fake_delivery_url):
        resp = auth_client.get("/admin/media-library?status=active&type=video")

    assert resp.status_code == 200
    html = resp.data.decode("utf-8")

    # Preview button must pass the Cloudinary secure_url, never 'None'
    assert f"openMediaPreview('{video_secure_url}', 'video', 'Strategic Storytelling Documentary Reel')" in html
    assert "openMediaPreview('None'" not in html

    # Thumbnail must request resource_type='video' and fetch_format='jpg'
    assert len(captured_calls) == 1
    pid_arg, kwargs_arg = captured_calls[0]
    assert pid_arg == video_pid
    assert kwargs_arg["resource_type"] == "video"
    assert kwargs_arg["fetch_format"] == "jpg"
    assert kwargs_arg["width"] == 320
    assert kwargs_arg["height"] == 220
    assert kwargs_arg["crop"] == "fit"
    assert f"https://res.cloudinary.com/testcloud/video/upload/f_jpg/{video_pid}" in html


def test_19_cloudinary_video_without_secure_url_falls_back_to_video_delivery_url(auth_client, db_session):
    """Cloudinary video lacking secure_url falls back to a generated Cloudinary video delivery URL."""
    video_pid = "factbox/videos/fallback_reel_01"
    reel = WebsiteMedia(
        title="Fallback Cloudinary Reel",
        category="homepage_video",
        media_type="video",
        cloudinary_public_id=video_pid,
        secure_url=None,
        youtube_video_id=None,
        status="active",
    )
    db_session.add(reel)
    db_session.commit()

    def fake_delivery_url(public_id, **kwargs):
        r_type = kwargs.get("resource_type", "image")
        fmt = kwargs.get("fetch_format", "auto")
        return f"https://res.cloudinary.com/testcloud/{r_type}/upload/f_{fmt}/{public_id}"

    with patch("app.blueprints.admin.routes.get_optimized_delivery_url", side_effect=fake_delivery_url):
        resp = auth_client.get("/admin/media-library?status=active&type=video")

    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert f"openMediaPreview('https://res.cloudinary.com/testcloud/video/upload/f_auto/{video_pid}', 'video', 'Fallback Cloudinary Reel')" in html
    assert "openMediaPreview('None'" not in html


def test_20_youtube_video_preview_still_uses_embed_url(auth_client, db_session):
    """YouTube WebsiteMedia videos continue using privacy-enhanced embed_url for preview."""
    yt_video = WebsiteMedia(
        title="YouTube Field Feature",
        category="homepage_video",
        media_type="video",
        youtube_video_id="dQw4w9WgXcQ",
        cloudinary_public_id=None,
        secure_url=None,
        status="active",
    )
    db_session.add(yt_video)
    db_session.commit()

    resp = auth_client.get("/admin/media-library?status=active&type=video")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "openMediaPreview('https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ', 'video', 'YouTube Field Feature')" in html


def test_21_missing_preview_url_does_not_render_none_literal(auth_client, db_session):
    """Records with no preview URL render an empty string rather than 'None' and include JS fallback."""
    orphan_vid = WebsiteMedia(
        title="Unlinked Video Placeholder",
        category="website_media",
        media_type="video",
        cloudinary_public_id=None,
        secure_url=None,
        youtube_video_id=None,
        status="active",
    )
    db_session.add(orphan_vid)
    db_session.commit()

    resp = auth_client.get("/admin/media-library?status=active&type=video")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "openMediaPreview('', 'video', 'Unlinked Video Placeholder')" in html
    assert "openMediaPreview('None'" not in html
    assert "Preview is unavailable for this media asset." in html


def test_22_website_media_image_preview_and_thumbnail_unchanged(auth_client, db_session):
    """Existing WebsiteMedia image preview and image thumbnail generation remain unchanged."""
    img_pid = "factbox/brand/official_mark"
    img_url = "https://res.cloudinary.com/qvv0ipup/image/upload/v1/factbox/brand/official_mark.png"
    img = WebsiteMedia(
        title="Official Brand Mark",
        category="brand_asset",
        media_type="image",
        cloudinary_public_id=img_pid,
        secure_url=img_url,
        status="active",
    )
    db_session.add(img)
    db_session.commit()

    captured_calls = []

    def fake_delivery_url(public_id, **kwargs):
        captured_calls.append((public_id, kwargs))
        return f"https://res.cloudinary.com/testcloud/image/upload/c_fit,w_320/{public_id}"

    with patch("app.blueprints.admin.routes.get_optimized_delivery_url", side_effect=fake_delivery_url):
        resp = auth_client.get("/admin/media-library?status=active&type=image")

    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert f"openMediaPreview('{img_url}', 'image', 'Official Brand Mark')" in html
    assert len(captured_calls) == 1
    assert captured_calls[0][0] == img_pid
    assert "resource_type" not in captured_calls[0][1]
    assert "fetch_format" not in captured_calls[0][1]


def test_23_preview_modal_url_validator_rejects_unsafe_patterns(auth_client, db_session):
    """Media library template enforces strict HTTPS / same-origin preview URL validation."""
    resp = auth_client.get("/admin/media-library")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")

    # Strict validator helper must be present and invoked by openMediaPreview
    assert "function isSafePreviewUrl(rawUrl)" in html
    assert "if (!isSafePreviewUrl(safeUrl))" in html
    # Rejects protocol-relative '//' and '/\' paths and requires 'https:' for external URLs
    assert "trimmed.indexOf('//') === 0" in html
    assert "trimmed.indexOf('/\\\\') === 0" in html
    assert "parsed.protocol === 'https:' && Boolean(parsed.hostname)" in html
    # Must no longer allow insecure external http:// URLs
    assert "safeUrl.indexOf('http://') === 0" not in html


def test_24_offline_cloudinary_sdk_video_poster_url_contract(app, monkeypatch):
    """Offline Cloudinary SDK contract test: video poster URL uses /video/upload/ with f_jpg."""
    from app.services.media import get_optimized_delivery_url

    monkeypatch.setitem(app.config, "CLOUDINARY_CLOUD_NAME", "testcloud")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_KEY", "dummy_key")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_SECRET", "dummy_secret")

    with app.app_context():
        poster_url = get_optimized_delivery_url(
            "factbox/videos/yysipv6v94ru5c4uxmpu",
            width=320,
            height=220,
            crop="fit",
            resource_type="video",
            fetch_format="jpg",
        )

    assert poster_url == (
        "https://res.cloudinary.com/testcloud/video/upload/"
        "c_fit,f_jpg,h_220,q_auto,w_320/v1/factbox/videos/yysipv6v94ru5c4uxmpu"
    )


def test_25_edit_home_photo_page_renders_and_submits(auth_client, db_session):
    """Homepage photo Edit page returns HTTP 200 and preserves edit form submission."""
    hp = HomePagePhoto(
        title="Turkana Wind Horizon",
        caption="Opening documentary hero frame",
        cloudinary_public_id="factbox/home_hero/turkana_horizon",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/home_hero/turkana_horizon.jpg",
        alt_text="Wind turbines across Turkana landscape",
        display_order=2,
        is_active=True,
    )
    db_session.add(hp)
    db_session.commit()

    get_resp = auth_client.get(f"/admin/media-library/home_photo/{hp.id}/edit")
    assert get_resp.status_code == 200
    html = get_resp.data.decode("utf-8")
    assert "Edit Media Details" in html
    assert "Turkana Wind Horizon" in html
    assert "factbox/home_hero/turkana_horizon" in html
    assert hp.secure_url in html
    assert 'name="title"' in html
    assert 'name="alt_text"' in html
    assert 'name="caption"' in html
    assert 'name="display_order"' in html

    post_resp = auth_client.post(
        f"/admin/media-library/home_photo/{hp.id}/edit",
        data={
            "title": "Turkana Wind Horizon Updated",
            "alt_text": "Updated Turkana wind alt text",
            "caption": "Updated hero caption",
            "display_order": "4",
        },
        follow_redirects=True,
    )
    assert post_resp.status_code == 200

    updated = db_session.get(HomePagePhoto, hp.id)
    assert updated.title == "Turkana Wind Horizon Updated"
    assert updated.alt_text == "Updated Turkana wind alt text"
    assert updated.caption == "Updated hero caption"
    assert updated.display_order == 4


def test_26_edit_website_media_image_page_returns_200(auth_client, db_session):
    """WebsiteMedia image Edit page returns HTTP 200 with preview and editable fields."""
    img = WebsiteMedia(
        title="Official Brand Banner",
        category="brand_asset",
        media_type="image",
        cloudinary_public_id="factbox/brand/official_banner",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/brand/official_banner.png",
        alt_text="Fact Box Consult official banner",
        caption="Primary visual banner",
        status="active",
        display_order=1,
    )
    db_session.add(img)
    db_session.commit()

    resp = auth_client.get(f"/admin/media-library/website_media/{img.id}/edit")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "Official Brand Banner" in html
    assert "factbox/brand/official_banner" in html
    assert img.secure_url in html
    assert 'name="title"' in html
    assert 'name="alt_text"' in html
    assert 'name="caption"' in html
    assert 'name="display_order"' in html


def test_27_edit_website_media_video_page_returns_200(auth_client, db_session):
    """WebsiteMedia video Edit page returns HTTP 200 with video preview badge and editable fields."""
    vid = WebsiteMedia(
        title="Homepage Documentary Reel",
        category="homepage_video",
        media_type="video",
        cloudinary_public_id="factbox/videos/doc_reel_edit_test",
        secure_url="https://res.cloudinary.com/factbox/video/upload/v1/factbox/videos/doc_reel_edit_test.mp4",
        alt_text="Documentary highlight reel",
        caption="Featured homepage reel",
        status="active",
        display_order=0,
    )
    db_session.add(vid)
    db_session.commit()

    resp = auth_client.get(f"/admin/media-library/website_media/{vid.id}/edit")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "Homepage Documentary Reel" in html
    assert "factbox/videos/doc_reel_edit_test" in html
    assert "▶" in html
    assert 'name="title"' in html
    assert 'name="alt_text"' in html
    assert 'name="caption"' in html
    assert 'name="display_order"' in html


def test_28_edit_page_handles_missing_optional_attributes_and_title_fallbacks(
    auth_client, sample_project, db_session
):
    """Edit template safely renders records with missing optional attributes and applies title fallback order."""
    # 1. HomePagePhoto with title=None -> falls back to alt_text
    hp_no_title = HomePagePhoto(
        title=None,
        caption=None,
        cloudinary_public_id="factbox/home_hero/no_title_photo",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/home_hero/no_title_photo.jpg",
        alt_text="Fallback Alt Text Hero",
        is_active=True,
    )
    # 2. HomePagePhoto with empty title and empty alt_text -> falls back to 'Media Asset'
    hp_empty = HomePagePhoto(
        title="",
        caption=None,
        cloudinary_public_id="factbox/home_hero/empty_labels_photo",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/home_hero/empty_labels_photo.jpg",
        alt_text="",
        is_active=True,
    )
    # 3. WebsiteMedia with optional fields missing (no secure_url, no public_id, no alt_text, empty title)
    wm_minimal = WebsiteMedia(
        title="",
        category="website_media",
        media_type="image",
        cloudinary_public_id=None,
        secure_url=None,
        alt_text=None,
        caption=None,
        status="unpublished",
    )
    # 4. PartnerLogo (uses name, logo_secure_url, logo_cloudinary_public_id; no title/secure_url/cloudinary_public_id)
    partner = PartnerLogo(
        name="UNEP Regional Office",
        logo_cloudinary_public_id="factbox/partners/unep_logo",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/partners/unep_logo.png",
        alt_text="UNEP partner logo",
        website_url="https://www.unep.org",
        is_published=True,
    )
    # 5. PortfolioImage (no title or name attribute -> falls back to alt_text)
    proj_img = PortfolioImage(
        project_id=sample_project.id,
        cloudinary_public_id="factbox/portfolio/turkana_still_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/factbox/portfolio/turkana_still_01.jpg",
        alt_text="Turkana field interview still",
        caption=None,
    )
    # 6. PortfolioVideo (no secure_url, no cloudinary_public_id, no alt_text)
    proj_vid = PortfolioVideo(
        project_id=sample_project.id,
        title="Turkana Field Video",
        youtube_video_id="dQw4w9WgXcQ",
        display_order=0,
    )
    db_session.add_all([hp_no_title, hp_empty, wm_minimal, partner, proj_img, proj_vid])
    db_session.commit()

    resp_hp_no_title = auth_client.get(f"/admin/media-library/home_photo/{hp_no_title.id}/edit")
    assert resp_hp_no_title.status_code == 200
    assert "Fallback Alt Text Hero" in resp_hp_no_title.data.decode("utf-8")

    resp_hp_empty = auth_client.get(f"/admin/media-library/home_photo/{hp_empty.id}/edit")
    assert resp_hp_empty.status_code == 200
    assert "Media Asset" in resp_hp_empty.data.decode("utf-8")

    resp_wm_minimal = auth_client.get(f"/admin/media-library/website_media/{wm_minimal.id}/edit")
    assert resp_wm_minimal.status_code == 200
    assert "Media Asset" in resp_wm_minimal.data.decode("utf-8")

    resp_partner = auth_client.get(f"/admin/media-library/partner_logo/{partner.id}/edit")
    assert resp_partner.status_code == 200
    partner_html = resp_partner.data.decode("utf-8")
    assert "UNEP Regional Office" in partner_html
    assert "factbox/partners/unep_logo" in partner_html
    assert partner.logo_secure_url in partner_html
    assert 'name="website_url"' in partner_html

    resp_proj_img = auth_client.get(f"/admin/media-library/portfolio_image/{proj_img.id}/edit")
    assert resp_proj_img.status_code == 200
    assert "Turkana field interview still" in resp_proj_img.data.decode("utf-8")

    resp_proj_vid = auth_client.get(f"/admin/media-library/portfolio_video/{proj_vid.id}/edit")
    assert resp_proj_vid.status_code == 200
    assert "Turkana Field Video" in resp_proj_vid.data.decode("utf-8")

