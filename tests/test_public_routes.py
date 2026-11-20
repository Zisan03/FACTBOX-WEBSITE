"""Tests for Stage 5 — Public Pages & Stitch Design Implementation.

Validates ROADMAP.md Stage 5 & PRD.md criteria:
- The five approved public pages render with HTTP 200: Home, About Us, Services, Our Work, Contact Us
- Home hero background gallery queries and renders active HomePagePhoto slides (FR-04a, ADR-010)
- Inactive hero photos and draft portfolio projects are strictly isolated from public views
- About Us presents the verified company copy (RC: 7592601) and vision statement
- Services page renders published services with Stitch card styling
- Our Work renders single-page portfolio with category filter pills and media embeds
- Explicitly excluded features (individual project pages, blog, team profiles, quote page) return 404
- SEO essentials (meta title, description, h1 hierarchy) and accessibility (skip-link, alt text)
"""
import uuid
import pytest
from app.models.portfolio import PortfolioCategory, PortfolioProject, PortfolioImage, PortfolioVideo
from app.models.service import Service
from app.models.home_photo import HomePagePhoto


def test_public_pages_render(client):
    """Verify that all five approved public routes render with HTTP 200."""
    routes = ["/", "/about", "/services", "/work", "/contact"]
    for route in routes:
        response = client.get(route)
        assert response.status_code == 200, f"Route {route} failed with status {response.status_code}"
        assert b"FACT BOX CONSULT" in response.data


def test_security_headers_present(client):
    """Verify that mandatory security headers are attached to responses."""
    response = client.get("/")
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert response.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_custom_404_page(client):
    """Verify that 404 returns the branded template without error leak."""
    response = client.get("/non-existent-page-url")
    assert response.status_code == 404
    assert b"Page Not Found" in response.data


def test_home_page_with_active_slideshow_photos(client, db_session):
    """Home hero renders active HomePagePhoto slides while excluding inactive photos (FR-04a)."""
    active_photo = HomePagePhoto(
        title="Active Field Unit",
        cloudinary_public_id="home_hero/active_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/active_01.jpg",
        alt_text="Documentary crew shooting in golden hour",
        display_order=0,
        is_active=True,
    )
    inactive_photo = HomePagePhoto(
        title="Inactive Testing Photo",
        cloudinary_public_id="home_hero/inactive_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/inactive_01.jpg",
        alt_text="Hidden photo not visible publicly",
        display_order=1,
        is_active=False,
    )
    db_session.add_all([active_photo, inactive_photo])
    db_session.commit()

    res = client.get("/")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Active photo must appear in hero slideshow
    assert "https://res.cloudinary.com/factbox/image/upload/v1/active_01.jpg" in html
    assert "Documentary crew shooting in golden hour" in html

    # Inactive photo must NOT appear
    assert "https://res.cloudinary.com/factbox/image/upload/v1/inactive_01.jpg" not in html
    assert "Hidden photo not visible publicly" not in html


def test_about_page_verified_content(client):
    """About Us displays authorized company profile and RC number without placeholder claims."""
    res = client.get("/about")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    assert "RC: 7592601" in html
    assert "Vision Statement" in html
    assert "To create credible, timely, and impactful content" in html
    assert "multicultural environment" in html
    assert "Our Approach" in html


def test_services_page_renders_published_services(client, db_session):
    """Services page renders only published services from database."""
    published_svc = Service(
        title="Investigative Documentary Production",
        slug="investigative-documentary-production",
        summary="High-impact broadcast documentary filmmaking.",
        description="Full end-to-end documentary production from research to color grading.",
        icon_key="film",
        display_order=0,
        is_published=True,
    )
    draft_svc = Service(
        title="Internal Unreleased Service",
        slug="internal-unreleased-service",
        summary="Not ready for public offering.",
        description="Draft service description.",
        icon_key="briefcase",
        display_order=1,
        is_published=False,
    )
    db_session.add_all([published_svc, draft_svc])
    db_session.commit()

    res = client.get("/services")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    assert "Investigative Documentary Production" in html
    assert "High-impact broadcast documentary filmmaking" in html
    # Draft service must be isolated
    assert "Internal Unreleased Service" not in html


def test_work_page_draft_isolation_and_filters(client, db_session):
    """Our Work page displays published projects with category filters while excluding drafts."""
    cat = PortfolioCategory(name="Public Health", slug="public-health", display_order=0, is_active=True)
    db_session.add(cat)
    db_session.commit()

    pub_proj = PortfolioProject(
        title="Maternal Health Community Report",
        slug="maternal-health-community-report",
        summary="Documenting grassroots healthcare delivery in rural clinics.",
        description="Comprehensive documentary investigation into maternal health outcomes.",
        category_id=cat.id,
        client_name="Health Development Initiative",
        status="published",
        display_order=0,
    )
    draft_proj = PortfolioProject(
        title="Confidential Unreleased Investigation",
        slug="confidential-unreleased-investigation",
        summary="Internal confidential draft.",
        description="Not for public release.",
        category_id=cat.id,
        status="draft",
        display_order=1,
    )
    db_session.add_all([pub_proj, draft_proj])
    db_session.commit()

    # Add image to published project
    img = PortfolioImage(
        project_id=pub_proj.id,
        cloudinary_public_id="factbox/portfolio/health_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/health_01.jpg",
        alt_text="Healthcare worker administering vaccine",
        display_order=0,
    )
    db_session.add(img)
    db_session.commit()

    res = client.get("/work")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Published project and category filter must be present
    assert "Maternal Health Community Report" in html
    assert "Health Development Initiative" in html
    assert "Public Health" in html
    assert "https://res.cloudinary.com/factbox/image/upload/v1/health_01.jpg" in html

    # Draft project must NEVER appear
    assert "Confidential Unreleased Investigation" not in html


def test_work_page_modal_and_media_lightbox(client, db_session):
    """Verify Our Work same-page modal, media gallery, YouTube nocookie embeds, and card previews."""
    cat = PortfolioCategory(name="Documentary", slug="documentary", display_order=0, is_active=True)
    db_session.add(cat)
    db_session.commit()

    # Create published project
    project = PortfolioProject(
        title="Community Climate Resilience",
        slug="community-climate-resilience",
        summary="Highlighting pastoralist adaptation strategies in drylands.",
        description="Comprehensive field investigation and 3-part documentary broadcast series on climate impacts.",
        category_id=cat.id,
        client_name="Mercy Corps",
        status="published",
        display_order=0,
    )
    # Create draft project (must remain isolated)
    draft_project = PortfolioProject(
        title="Secret Unreleased Mining Film",
        slug="secret-unreleased-mining-film",
        summary="Confidential draft exploration.",
        description="Internal only.",
        category_id=cat.id,
        client_name="Anonymous Client",
        status="draft",
        display_order=1,
    )
    db_session.add_all([project, draft_project])
    db_session.commit()

    # Add active images and 1 archived image to published project
    img1 = PortfolioImage(
        project_id=project.id,
        cloudinary_public_id="factbox/work/climate_01",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/climate_01.jpg",
        alt_text="Pastoralist elder speaking about water harvesting",
        caption="Elder explaining seasonal migration routes",
        display_order=0,
        is_archived=False,
    )
    img2 = PortfolioImage(
        project_id=project.id,
        cloudinary_public_id="factbox/work/climate_02",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/climate_02.jpg",
        alt_text="Community solar pump installation in dry valley",
        caption="Solar-powered borehole providing clean water",
        display_order=1,
        is_archived=False,
    )
    archived_img = PortfolioImage(
        project_id=project.id,
        cloudinary_public_id="factbox/work/climate_archived",
        secure_url="https://res.cloudinary.com/factbox/image/upload/v1/climate_archived.jpg",
        alt_text="Archived photo that should not be visible",
        display_order=2,
        is_archived=True,
    )
    # Add active videos and 1 archived video to published project
    vid1 = PortfolioVideo(
        project_id=project.id,
        youtube_video_id="dQw4w9WgXcQ",
        title="Main Documentary Feature",
        display_order=0,
        is_archived=False,
    )
    vid2 = PortfolioVideo(
        project_id=project.id,
        youtube_video_id="9bZkp7q19f0",
        title="Fieldwork Behind the Scenes",
        display_order=1,
        is_archived=False,
    )
    archived_vid = PortfolioVideo(
        project_id=project.id,
        youtube_video_id="l482T0yNkeo",
        title="Archived Outtake Reel",
        display_order=2,
        is_archived=True,
    )

    db_session.add_all([img1, img2, archived_img, vid1, vid2, archived_vid])
    db_session.commit()

    res = client.get("/work")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # 1. Published project is visible; draft project is NOT visible
    assert "Community Climate Resilience" in html
    assert "Mercy Corps" in html
    assert "Secret Unreleased Mining Film" not in html
    assert "Anonymous Client" not in html

    # 2. Project card uses image preview, NOT direct YouTube iframe embed
    card_start = html.find('class="portfolio-card"')
    assert card_start != -1
    card_end = html.find("</article>", card_start)
    card_html = html[card_start:card_end]
    # No iframe directly inside the card preview
    assert "<iframe" not in card_html
    assert 'src="https://res.cloudinary.com/factbox/image/upload/v1/climate_01.jpg"' in card_html

    # 3. Same-page modal markup is present with accessibility attributes
    assert 'id="project-modal"' in html
    assert 'role="dialog"' in html
    assert 'aria-modal="true"' in html
    assert 'id="project-modal-close-btn"' in html

    # 4. Project modal template contains title, organization, summary, and description
    tmpl_marker = f'id="project-modal-tmpl-{project.id}"'
    tmpl_start = html.find(tmpl_marker)
    assert tmpl_start != -1
    tmpl_end = html.find("</template>", tmpl_start)
    tmpl_html = html[tmpl_start:tmpl_end]
    assert "Community Climate Resilience" in tmpl_html
    assert "Mercy Corps" in tmpl_html
    assert "Highlighting pastoralist adaptation strategies" in tmpl_html
    assert "Comprehensive field investigation" in tmpl_html

    # 5. Multiple active images are represented in the modal gallery
    assert "https://res.cloudinary.com/factbox/image/upload/v1/climate_01.jpg" in tmpl_html
    assert "https://res.cloudinary.com/factbox/image/upload/v1/climate_02.jpg" in tmpl_html
    assert "Pastoralist elder speaking about water harvesting" in tmpl_html
    assert "Community solar pump installation in dry valley" in tmpl_html
    # Archived image is NOT exposed
    assert "https://res.cloudinary.com/factbox/image/upload/v1/climate_archived.jpg" not in html

    # 6. Multiple YouTube videos are represented with privacy-enhanced embed URLs
    assert "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ" in tmpl_html
    assert "https://www.youtube-nocookie.com/embed/9bZkp7q19f0" in tmpl_html
    assert "Main Documentary Feature" in tmpl_html
    assert "Fieldwork Behind the Scenes" in tmpl_html
    # Fallback watch links are present
    assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ" in tmpl_html
    assert "https://www.youtube.com/watch?v=9bZkp7q19f0" in tmpl_html
    assert "Watch on YouTube" in tmpl_html
    # Archived video is NOT exposed
    assert "l482T0yNkeo" not in html
    assert "Archived Outtake Reel" not in html

    # 7. No individual project navigation is introduced
    assert f"/work/{project.slug}" not in html
    assert f"/projects/{project.slug}" not in html


def test_work_page_empty_states_global_and_organization_specific(client, db_session):
    """Verify Our Work global empty state and dynamic organization empty-state card."""
    # 1. When there are zero published projects in the database:
    res = client.get("/work")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Global empty state must be rendered
    assert 'id="global-empty-state"' in html
    assert "OUR WORK" in html
    assert "Our portfolio is taking shape" in html
    assert "Selected documentary films, fieldwork photography, research productions, and strategic media work will be showcased here." in html
    assert "PARTNER WITH US" in html
    assert "/contact" in html

    # Organization-specific empty state markup must also be present in the DOM
    assert 'id="org-empty-state"' in html
    assert 'id="org-empty-logo"' in html
    assert 'id="org-empty-title"' in html
    assert "Documentary films, fieldwork photography, and research productions created with this organization will be showcased here." in html
    assert "INQUIRE ABOUT THIS COLLABORATION" in html
    assert "View All Work" in html
    assert 'id="org-empty-reset-btn"' in html

    # Organization filter pills must be rendered with logos and names
    assert "work-org-pill" in html
    assert "International Alert" in html
    assert "Mercy Corps" in html

    # 2. When a published project exists:
    cat = PortfolioCategory(name="Field Research", slug="field-research", display_order=0, is_active=True)
    db_session.add(cat)
    db_session.commit()

    proj = PortfolioProject(
        title="Grassroots Conflict Resolution",
        slug="grassroots-conflict-resolution",
        summary="Documenting community-level dialogue in Plateau State.",
        description="Comprehensive case study and broadcast documentary.",
        category_id=cat.id,
        client_name="Mercy Corps",
        status="published",
        display_order=0,
    )
    db_session.add(proj)
    db_session.commit()

    res2 = client.get("/work")
    assert res2.status_code == 200
    html2 = res2.get_data(as_text=True)

    # Published project card renders normally
    assert "Grassroots Conflict Resolution" in html2
    assert "portfolio-card" in html2
    # Global empty state is not rendered when projects exist
    assert 'id="global-empty-state"' not in html2
    # Organization-specific empty state markup remains present for client-side filtering
    assert 'id="org-empty-state"' in html2
    assert "View All Work" in html2
    assert "INQUIRE ABOUT THIS COLLABORATION" in html2


def test_work_page_organization_filter_active_state_markup_and_accessibility(client):
    """Verify Our Work organization filter markup, initial active state, and accessibility attributes."""
    res = client.get("/work")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # 1. "All Organizations" button is active by default with accessible tab roles
    assert 'id="org-filter-all"' in html
    assert 'class="org-filter-btn active"' in html
    assert 'role="tab"' in html
    assert 'aria-selected="true"' in html

    # 2. Organization pills are present and initially inactive (aria-selected="false")
    assert 'class="work-org-pill"' in html
    assert 'data-org="giz"' in html
    assert 'data-org="mercy-corps"' in html
    assert 'data-org="international-alert"' in html
    assert 'aria-selected="false"' in html

    # 3. CSS contains required active styles (green emerald background and bright green focus/active ring)
    with open("app/static/css/main.css", "r", encoding="utf-8") as f:
        css = f.read()
    assert ".work-org-pill.active" in css
    assert "outline: 2px solid var(--color-accent);" in css
    assert ".org-filter-btn.active" in css

    # 4. JS contains robust setOrgActive controller handling click, toggle, query params, and zero-project states
    with open("app/static/js/main.js", "r", encoding="utf-8") as f:
        js = f.read()
    assert "function setOrgActive(" in js
    assert "targetOrgParam.trim().toLowerCase()" in js
    assert "p.classList.toggle('active', isMatch);" in js


def test_no_individual_project_detail_routes(client, db_session):
    """Individual project detail routes are explicitly out of scope (PRD Section 5 / ADR-009)."""
    cat = PortfolioCategory(name="Advocacy", slug="advocacy", is_active=True)
    db_session.add(cat)
    db_session.commit()

    proj = PortfolioProject(
        title="Advocacy Project",
        slug="advocacy-project",
        summary="Advocacy summary",
        description="Full description",
        category_id=cat.id,
        status="published",
    )
    db_session.add(proj)
    db_session.commit()

    # Attempting to access an individual project page must return 404
    assert client.get(f"/work/{proj.slug}").status_code == 404
    assert client.get(f"/work/{proj.id}").status_code == 404
    assert client.get(f"/projects/{proj.slug}").status_code == 404


def test_excluded_pages_return_404(client):
    """Features deferred beyond V1 must not be accessible (PRD Section 5)."""
    excluded_routes = [
        "/blog",
        "/team",
        "/our-team",
        "/quote",
        "/request-a-quote",
        "/clients",
        "/partners",
        "/clients-partners",
        "/register",
        "/signup",
    ]
    for route in excluded_routes:
        res = client.get(route)
        assert res.status_code == 404, f"Excluded route '{route}' should not exist (status {res.status_code})"


def test_contact_page_details_and_form(client):
    """Contact page displays office location (Jos, Plateau State) and durable contact form."""
    res = client.get("/contact")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    assert "Jos, Plateau State, Nigeria" in html
    assert "RC: 7592601" in html
    assert "name=\"full_name\"" in html
    assert "name=\"email\"" in html
    assert "name=\"message\"" in html
    assert "Submit Enquiry" in html



def test_seo_and_accessibility_essentials(client):
    """Each page must include descriptive titles, meta descriptions, semantic h1, and skip navigation."""
    pages = ["/", "/about", "/services", "/work", "/contact"]
    for p in pages:
        res = client.get(p)
        assert res.status_code == 200
        html = res.get_data(as_text=True)

        assert "<title>" in html
        assert "Fact Box Consult" in html
        assert "<meta name=\"description\"" in html
        assert "Skip to main content" in html
        assert "<h1" in html, f"Page {p} missing semantic <h1> heading"
        assert "mobile-drawer" in html
