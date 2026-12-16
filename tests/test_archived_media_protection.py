"""Regression test suite for Archived Media Protection (Security Batch 2, Step 2).

Verifies:
- Public exclusion of archived HomePagePhoto records (hero, CTA, About Us editorial,
  Services hero, and global get_showcase_photo() fallback)
- Public exclusion of archived PartnerLogo records in global footer context
- Public exclusion of archived PortfolioImage records in homepage Featured Documentary Spotlight
- Backward compatibility for non-archived reserve-pool editorial photos (is_active=False, is_archived=False)
- Admin auto-replenishment skips archived photos and promotes only eligible non-archived reserve photos
- Admin toggle and edit endpoints prevent activating/publishing archived records or creating inconsistent states
- Admin listings and dashboard counters clearly distinguish and exclude archived records
"""
from unittest.mock import patch
from app.models.content import PartnerLogo
from app.models.home_photo import HomePagePhoto
from app.models.portfolio import PortfolioCategory, PortfolioImage, PortfolioProject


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


# ============================================================================
# 1. Public Route & Global Context Archival Isolation
# ============================================================================

def test_archived_home_hero_and_services_photos_excluded_even_if_is_active_true(client, db_session):
    """Archived HomePagePhoto records are excluded from / and /services regardless of is_active."""
    active_photo = HomePagePhoto(
        title="Visible Hero Shot",
        cloudinary_public_id="factbox/home_hero/visible_hero_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/visible_hero_01.jpg",
        alt_text="Visible active documentary scene",
        display_order=1,
        is_active=True,
        is_archived=False,
    )
    archived_inactive = HomePagePhoto(
        title="Archived Inactive Hero",
        cloudinary_public_id="factbox/home_hero/arch_inactive_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_inactive_01.jpg",
        alt_text="Archived inactive alt",
        display_order=2,
        is_active=False,
        is_archived=True,
    )
    # Simulate legacy/corrupted inconsistent state (is_active=True AND is_archived=True)
    archived_but_active = HomePagePhoto(
        title="Archived Corrupt Active Hero",
        cloudinary_public_id="factbox/home_hero/arch_corrupt_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_corrupt_01.jpg",
        alt_text="Archived corrupt active alt",
        display_order=3,
        is_active=True,
        is_archived=True,
    )
    db_session.add_all([active_photo, archived_inactive, archived_but_active])
    db_session.commit()

    for route in ("/", "/services"):
        res = client.get(route)
        assert res.status_code == 200
        html = res.get_data(as_text=True)
        assert "https://res.cloudinary.com/factbox/image/upload/v1/visible_hero_01.jpg" in html
        assert "arch_inactive_01.jpg" not in html
        assert "arch_corrupt_01.jpg" not in html
        assert "Archived corrupt active alt" not in html


def test_archived_cta_and_about_editorial_photos_excluded(client, db_session):
    """Archiving designated CTA and About Us editorial photos suppresses them from / and /about."""
    editorial_photos = [
        HomePagePhoto(
            title="Audiovisual Production Setup",
            cloudinary_public_id="factbox/home_hero/arch_cta_setup",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_cta_setup.jpg",
            alt_text="Archived CTA setup alt",
            display_order=18,
            is_active=False,
            is_archived=True,
        ),
        HomePagePhoto(
            title="Media Strategy & Dialogue",
            cloudinary_public_id="factbox/home_hero/arch_about_strategy",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_about_strategy.jpg",
            alt_text="Archived strategy alt",
            display_order=20,
            is_active=False,
            is_archived=True,
        ),
        HomePagePhoto(
            title="Production Field Logistics",
            cloudinary_public_id="factbox/home_hero/arch_about_logistics",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_about_logistics.jpg",
            alt_text="Archived logistics alt",
            display_order=28,
            is_active=False,
            is_archived=True,
        ),
        HomePagePhoto(
            title="Environmental Field Cinematography",
            cloudinary_public_id="factbox/home_hero/arch_about_env",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_about_env.jpg",
            alt_text="Archived env alt",
            display_order=30,
            is_active=False,
            is_archived=True,
        ),
    ]
    db_session.add_all(editorial_photos)
    db_session.commit()

    home_html = client.get("/").get_data(as_text=True)
    assert "arch_cta_setup.jpg" not in home_html
    assert "Archived CTA setup alt" not in home_html

    about_html = client.get("/about").get_data(as_text=True)
    assert "arch_about_strategy.jpg" not in about_html
    assert "arch_about_logistics.jpg" not in about_html
    assert "arch_about_env.jpg" not in about_html
    # Safe static fallback renders when no active non-archived photos exist
    assert "/static/img/hero_fallback.jpg" in about_html


def test_non_archived_reserve_editorial_photos_remain_visible(client, db_session):
    """Backward compatibility: non-archived reserve-pool editorial photos (is_active=False) still display."""
    editorial_photos = [
        HomePagePhoto(
            title="Audiovisual Production Setup",
            cloudinary_public_id="factbox/home_hero/live_cta_setup",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/live_cta_setup.jpg",
            alt_text="Live CTA setup alt",
            display_order=18,
            is_active=False,
            is_archived=False,
        ),
        HomePagePhoto(
            title="Media Strategy & Dialogue",
            cloudinary_public_id="factbox/home_hero/live_about_strategy",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/live_about_strategy.jpg",
            alt_text="Live strategy alt",
            display_order=20,
            is_active=False,
            is_archived=False,
        ),
        HomePagePhoto(
            title="Production Field Logistics",
            cloudinary_public_id="factbox/home_hero/live_about_logistics",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/live_about_logistics.jpg",
            alt_text="Live logistics alt",
            display_order=28,
            is_active=False,
            is_archived=False,
        ),
        HomePagePhoto(
            title="Environmental Field Cinematography",
            cloudinary_public_id="factbox/home_hero/live_about_env",
            secure_url="https://res.cloudinary.com/factbox/image/upload/v1/live_about_env.jpg",
            alt_text="Live env alt",
            display_order=30,
            is_active=False,
            is_archived=False,
        ),
    ]
    db_session.add_all(editorial_photos)
    db_session.commit()

    home_html = client.get("/").get_data(as_text=True)
    assert "https://res.cloudinary.com/factbox/image/upload/v1/live_cta_setup.jpg" in home_html

    about_html = client.get("/about").get_data(as_text=True)
    assert "https://res.cloudinary.com/factbox/image/upload/v1/live_about_strategy.jpg" in about_html
    assert "https://res.cloudinary.com/factbox/image/upload/v1/live_about_logistics.jpg" in about_html
    assert "https://res.cloudinary.com/factbox/image/upload/v1/live_about_env.jpg" in about_html


def test_archived_showcase_photo_excluded_across_all_public_pages(client, db_session):
    """get_showcase_photo() excludes archived photos even if is_active=True across all public pages."""
    corrupt_archived = HomePagePhoto(
        title="Archived Showcase Leak",
        cloudinary_public_id="factbox/home_hero/archived_showcase_leak",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/archived_showcase_leak.jpg",
        alt_text="Should never appear in showcase",
        display_order=0,
        is_active=True,
        is_archived=True,
    )
    db_session.add(corrupt_archived)
    db_session.commit()

    for route in ("/", "/about", "/services", "/work", "/contact"):
        res = client.get(route)
        assert res.status_code == 200
        html = res.get_data(as_text=True)
        assert "archived_showcase_leak.jpg" not in html
        assert "Should never appear in showcase" not in html


def test_archived_partner_logo_excluded_from_public_footer(client, db_session):
    """Archived PartnerLogo records never appear in the public footer even if is_published=True."""
    live_logo = PartnerLogo(
        name="Visible Footer Partner",
        logo_cloudinary_public_id="factbox/partner_logos/visible_footer",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/visible_footer.png",
        alt_text="Visible Footer Partner alt",
        display_order=1,
        is_published=True,
        is_archived=False,
    )
    archived_published_logo = PartnerLogo(
        name="Archived Footer Leak Partner",
        logo_cloudinary_public_id="factbox/partner_logos/archived_footer_leak",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/archived_footer_leak.png",
        alt_text="Archived Footer Leak alt",
        display_order=2,
        is_published=True,
        is_archived=True,
    )
    db_session.add_all([live_logo, archived_published_logo])
    db_session.commit()

    for route in ("/", "/about", "/services", "/work", "/contact"):
        res = client.get(route)
        assert res.status_code == 200
        html = res.get_data(as_text=True)
        assert "Visible Footer Partner" in html
        assert "Archived Footer Leak Partner" not in html
        assert "archived_footer_leak.png" not in html


def test_homepage_featured_project_excludes_archived_portfolio_images(client, db_session):
    """Homepage Featured Documentary Spotlight uses active_images and excludes archived images."""
    cat = PortfolioCategory(name="Spotlight Cat", slug="spotlight-cat", is_active=True)
    db_session.add(cat)
    db_session.flush()

    proj = PortfolioProject(
        title="Featured Documentary Project",
        slug="featured-documentary-project",
        summary="Featured summary text",
        description="Featured full description",
        category_id=cat.id,
        status="published",
        is_featured=True,
        display_order=0,
    )
    db_session.add(proj)
    db_session.flush()

    archived_first = PortfolioImage(
        project_id=proj.id,
        cloudinary_public_id="factbox/portfolio/archived_spotlight_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/archived_spotlight_01.jpg",
        alt_text="Archived first image",
        display_order=0,
        is_archived=True,
    )
    active_second = PortfolioImage(
        project_id=proj.id,
        cloudinary_public_id="factbox/portfolio/active_spotlight_02",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/active_spotlight_02.jpg",
        alt_text="Active second image",
        display_order=1,
        is_archived=False,
    )
    db_session.add_all([archived_first, active_second])
    db_session.commit()

    # Active second image renders; archived first image does not
    html1 = client.get("/").get_data(as_text=True)
    assert "active_spotlight_02.jpg" in html1
    assert "archived_spotlight_01.jpg" not in html1

    # When all project images are archived, fallback showcase photo renders and neither archived image leaks
    active_second.is_archived = True
    db_session.commit()

    html2 = client.get("/").get_data(as_text=True)
    assert "archived_spotlight_01.jpg" not in html2
    assert "active_spotlight_02.jpg" not in html2
    assert "/static/img/hero_fallback.jpg" in html2


# ============================================================================
# 2. Admin Auto-Replenishment, State Guardrails, Listings & Dashboard Counts
# ============================================================================

def test_delete_home_photo_auto_replenish_skips_archived_and_promotes_reserve(client, sample_admin, db_session):
    """Deleting an active photo never promotes an archived photo; promotes only non-archived reserve."""
    login_admin(client, sample_admin)

    active_photo = HomePagePhoto(
        title="Active To Delete",
        cloudinary_public_id="factbox/home_hero/del_active_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/del_active_01.jpg",
        alt_text="Active to delete",
        display_order=1,
        is_active=True,
        is_archived=False,
    )
    # Lower display_order than eligible reserve, but archived -> MUST be skipped
    archived_photo = HomePagePhoto(
        title="Archived Should Not Promote",
        cloudinary_public_id="factbox/home_hero/arch_skip_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_skip_01.jpg",
        alt_text="Archived photo",
        display_order=2,
        is_active=False,
        is_archived=True,
    )
    eligible_reserve = HomePagePhoto(
        title="Eligible Reserve Photo",
        cloudinary_public_id="factbox/home_hero/eligible_reserve_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/eligible_reserve_01.jpg",
        alt_text="Eligible reserve photo",
        display_order=10,
        is_active=False,
        is_archived=False,
    )
    db_session.add_all([active_photo, archived_photo, eligible_reserve])
    db_session.commit()

    with patch("app.services.media.delete_image_from_cloudinary", return_value=True):
        res = client.post(f"/admin/home-photos/{active_photo.id}/delete", follow_redirects=True)
    assert res.status_code == 200

    db_session.expire_all()
    archived_refreshed = db_session.get(HomePagePhoto, archived_photo.id)
    reserve_refreshed = db_session.get(HomePagePhoto, eligible_reserve.id)
    assert archived_refreshed.is_active is False
    assert archived_refreshed.is_archived is True
    assert reserve_refreshed.is_active is True
    assert reserve_refreshed.is_archived is False


def test_archived_home_photo_cannot_be_activated_via_toggle_or_edit(client, sample_admin, db_session):
    """Archived HomePagePhoto cannot be activated via toggle or edit without unarchiving first."""
    login_admin(client, sample_admin)

    archived_photo = HomePagePhoto(
        title="Archived Hero Locked",
        cloudinary_public_id="factbox/home_hero/arch_locked_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_locked_01.jpg",
        alt_text="Archived locked alt",
        display_order=5,
        is_active=False,
        is_archived=True,
    )
    db_session.add(archived_photo)
    db_session.commit()

    # 1. Toggle must reject activation
    toggle_res = client.post(f"/admin/home-photos/{archived_photo.id}/toggle", follow_redirects=True)
    assert toggle_res.status_code == 200
    assert "Cannot activate archived photo" in toggle_res.get_data(as_text=True)
    db_session.refresh(archived_photo)
    assert archived_photo.is_active is False
    assert archived_photo.is_archived is True

    # 2. Edit with is_active=True must reject with 400 and leave DB unchanged
    edit_bad = client.post(
        f"/admin/home-photos/{archived_photo.id}/edit",
        data={
            "title": "Archived Hero Locked",
            "alt_text": "Archived locked alt",
            "caption": "Updated caption",
            "display_order": "5",
            "is_active": "y",
        },
    )
    assert edit_bad.status_code == 400
    assert "Archived photographs cannot be activated" in edit_bad.get_data(as_text=True)
    db_session.refresh(archived_photo)
    assert archived_photo.is_active is False
    assert archived_photo.is_archived is True

    # 3. Editing metadata with is_active unchecked succeeds while keeping archived state intact
    edit_ok = client.post(
        f"/admin/home-photos/{archived_photo.id}/edit",
        data={
            "title": "Archived Hero Renamed",
            "alt_text": "Archived locked alt updated",
            "caption": "Metadata updated",
            "display_order": "6",
        },
        follow_redirects=True,
    )
    assert edit_ok.status_code == 200
    db_session.refresh(archived_photo)
    assert archived_photo.title == "Archived Hero Renamed"
    assert archived_photo.is_active is False
    assert archived_photo.is_archived is True


def test_archived_partner_logo_cannot_be_published_via_toggle_or_edit(client, sample_admin, db_session):
    """Archived PartnerLogo cannot be published via toggle or edit without unarchiving first."""
    login_admin(client, sample_admin)

    archived_logo = PartnerLogo(
        name="Archived Partner Locked",
        logo_cloudinary_public_id="factbox/partner_logos/arch_partner_locked",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/arch_partner_locked.png",
        website_url="https://archived.example.org",
        alt_text="Archived partner alt",
        display_order=3,
        is_published=False,
        is_archived=True,
    )
    db_session.add(archived_logo)
    db_session.commit()

    # 1. Toggle must reject publishing
    toggle_res = client.post(f"/admin/partner-logos/{archived_logo.id}/toggle", follow_redirects=True)
    assert toggle_res.status_code == 200
    assert "Cannot publish archived partner logo" in toggle_res.get_data(as_text=True)
    db_session.refresh(archived_logo)
    assert archived_logo.is_published is False
    assert archived_logo.is_archived is True

    # 2. Edit with is_published=True must reject with 400 and leave DB unchanged
    edit_bad = client.post(
        f"/admin/partner-logos/{archived_logo.id}/edit",
        data={
            "name": "Archived Partner Locked",
            "website_url": "https://archived.example.org",
            "alt_text": "Archived partner alt",
            "display_order": "3",
            "is_published": "y",
        },
    )
    assert edit_bad.status_code == 400
    assert "Archived partner logos cannot be published" in edit_bad.get_data(as_text=True)
    db_session.refresh(archived_logo)
    assert archived_logo.is_published is False
    assert archived_logo.is_archived is True


def test_admin_listings_and_dashboard_distinguish_and_exclude_archived_counts(client, sample_admin, db_session):
    """Admin listings label archived records distinctly and dashboard/tab counts exclude them from active/reserve."""
    login_admin(client, sample_admin)

    hp_active = HomePagePhoto(
        title="Dash Active Photo",
        cloudinary_public_id="factbox/home_hero/dash_active",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/dash_active.jpg",
        alt_text="Dash active",
        display_order=1,
        is_active=True,
        is_archived=False,
    )
    hp_reserve = HomePagePhoto(
        title="Dash Reserve Photo",
        cloudinary_public_id="factbox/home_hero/dash_reserve",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/dash_reserve.jpg",
        alt_text="Dash reserve",
        display_order=2,
        is_active=False,
        is_archived=False,
    )
    hp_archived = HomePagePhoto(
        title="Dash Archived Photo",
        cloudinary_public_id="factbox/home_hero/dash_archived",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/dash_archived.jpg",
        alt_text="Dash archived",
        display_order=3,
        is_active=False,
        is_archived=True,
    )
    pl_published = PartnerLogo(
        name="Dash Published Logo",
        logo_cloudinary_public_id="factbox/partner_logos/dash_pub",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/dash_pub.png",
        alt_text="Dash pub",
        display_order=1,
        is_published=True,
        is_archived=False,
    )
    pl_archived = PartnerLogo(
        name="Dash Archived Logo",
        logo_cloudinary_public_id="factbox/partner_logos/dash_arch",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/dash_arch.png",
        alt_text="Dash arch",
        display_order=2,
        is_published=True,  # even if legacy DB flag was True
        is_archived=True,
    )
    db_session.add_all([hp_active, hp_reserve, hp_archived, pl_published, pl_archived])
    db_session.commit()

    # 1. /admin/home-photos tabs and counts
    hp_all_html = client.get("/admin/home-photos?status=all").get_data(as_text=True)
    assert "Active in Hero (1)" in hp_all_html
    assert "Reserve Pool (1)" in hp_all_html
    assert "Archived (1)" in hp_all_html

    hp_reserve_html = client.get("/admin/home-photos?status=reserve").get_data(as_text=True)
    assert "Dash Reserve Photo" in hp_reserve_html
    assert "Dash Archived Photo" not in hp_reserve_html

    hp_archived_html = client.get("/admin/home-photos?status=archived").get_data(as_text=True)
    assert "Dash Archived Photo" in hp_archived_html
    assert "Dash Reserve Photo" not in hp_archived_html
    assert "Archived" in hp_archived_html

    # 2. /admin/partner-logos distinguishes Archived badge
    pl_html = client.get("/admin/partner-logos").get_data(as_text=True)
    assert "Dash Published Logo" in pl_html
    assert "Dash Archived Logo" in pl_html
    assert "Archived" in pl_html

    # 3. /admin/dashboard counters exclude archived records
    dash_html = client.get("/admin/dashboard").get_data(as_text=True)
    assert "1 active in gallery" in dash_html
    assert "1 published in footer" in dash_html

