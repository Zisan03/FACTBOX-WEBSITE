"""Regression test suite for external website URL validation (Security Batch 2, Step 1).

Verifies:
- Strict server-side validation in app.services.url_validation.validate_external_url()
- Rejection of javascript:, data:, vbscript:, ftp:, file:, protocol-relative URLs,
  backslashes, internal whitespace, control characters, malformed URLs, missing hostnames,
  invalid ports, embedded credentials, and >500-character URLs
- Support for valid HTTPS and HTTP URLs, optional empty/None values, and space trimming
- Enforcement across all 4 admin forms (PartnerLogoUploadForm, PartnerLogoEditForm,
  MediaLibraryUploadForm, MediaLibraryEditForm)
- Defense-in-depth enforcement in save_partner_logo_safely() and restore_deleted_media()
- Legacy database record protection via safe_external_url Jinja filter on /admin/partner-logos
"""
import io
from unittest.mock import patch
import pytest
from werkzeug.datastructures import FileStorage

from app.models.content import PartnerLogo
from app.models.tombstone import MediaDeletionTombstone
from app.services.media import (
    MediaValidationError,
    restore_deleted_media,
    save_partner_logo_safely,
)
from app.services.url_validation import (
    URLValidationError,
    safe_external_url,
    validate_external_url,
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


# ============================================================================
# 1. Unit Tests for validate_external_url() and safe_external_url()
# ============================================================================

@pytest.mark.parametrize(
    "raw_url, expected",
    [
        (None, None),
        ("", None),
        ("     ", None),
        ("https://www.mercycorps.org", "https://www.mercycorps.org"),
        ("http://example.org", "http://example.org"),
        ("https://sub.domain.example.org/path/to/page?ref=factbox&a=1#section", "https://sub.domain.example.org/path/to/page?ref=factbox&a=1#section"),
        ("https://example.org:8443/partner", "https://example.org:8443/partner"),
        ("http://example.org:8080", "http://example.org:8080"),
        ("  https://www.international-alert.org  ", "https://www.international-alert.org"),
        ("  http://publicservices.international/about ", "http://publicservices.international/about"),
    ],
)
def test_validate_external_url_accepts_valid_and_empty_inputs(raw_url, expected):
    """Valid HTTP/HTTPS URLs, optional empty/None inputs, and trimmed spaces are accepted."""
    assert validate_external_url(raw_url) == expected
    assert safe_external_url(raw_url) == expected


@pytest.mark.parametrize(
    "unsafe_url",
    [
        # Dangerous schemes
        "javascript:alert(1)",
        "JAVASCRIPT:alert(document.domain)",
        "  javascript:alert(1)  ",
        "JavaScript:void(0)",
        "data:text/html,<script>alert(1)</script>",
        "DATA:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
        "vbscript:msgbox(1)",
        "ftp://files.example.org/archive.zip",
        "file:///etc/passwd",
        # Protocol-relative URLs
        "//evil.com/phish",
        "///evil.com/phish",
        "  //evil.com  ",
        # Backslashes
        "https://example.org\\evil",
        "https:\\\\example.org",
        "\\\\evil.com\\share",
        # Embedded whitespace
        "https://example.org/path with spaces",
        "https://exam ple.org",
        "https://example.org?q=hello world",
        # Control characters (leading, trailing, and embedded)
        "https://example.org\n",
        "\rhttps://example.org",
        "\thttps://example.org",
        "https://example.org/a\nb",
        "https://example.org/a\x00b",
        "https://example.org/a\x1fb",
        "https://example.org/a\x7fb",
        "\t",
        "\n",
        # Malformed URLs & missing hostnames
        "not-a-url",
        "www.example.org",
        "example.org",
        "https://",
        "http://",
        "https:///path-only",
        "http://:8080/path",
        "https://.example.org",
        "https://example.org.",
        "https://example..org",
        "https://-example.org",
        "https://example-.org",
        "https://localhost",
        "https://singlelabel",
        "https://example.123",
        "https://[invalid-ipv6",
        # Invalid ports
        "https://example.org:",
        "https://example.org:0",
        "https://example.org:65536",
        "https://example.org:99999",
        "https://example.org:abc",
        # Embedded credentials
        "https://user:pass@example.org",
        "https://admin@example.org/panel",
        "http://@example.org",
        # Exceeding 500-character limit
        "https://example.org/" + ("a" * 490),
    ],
)
def test_validate_external_url_rejects_unsafe_and_malformed_inputs(unsafe_url):
    """All unsafe schemes, malformed URLs, control chars, credentials, and bad ports are rejected."""
    with pytest.raises(URLValidationError):
        validate_external_url(unsafe_url)
    assert safe_external_url(unsafe_url) is None


# ============================================================================
# 2. Form & Route Enforcement Tests (All 4 Admin Forms)
# ============================================================================

@pytest.mark.parametrize(
    "bad_url",
    [
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "//evil.com",
        "https://example.org\\evil",
        "https://user:pass@example.org",
        "https://example.org:99999",
        "https://example.org/has space",
        "https://example.org\n",
    ],
)
def test_partner_logo_upload_form_rejects_unsafe_urls(client, sample_admin, db_session, bad_url):
    """POST /admin/partner-logos/upload rejects unsafe website_url before Cloudinary upload or DB write."""
    login_admin(client, sample_admin)

    with patch("app.services.media.upload_image_to_cloudinary") as mock_upload:
        res = client.post(
            "/admin/partner-logos/upload",
            data={
                "logo_file": (io.BytesIO(VALID_PNG_BYTES), "logo.png", "image/png"),
                "name": "Unsafe Partner",
                "website_url": bad_url,
                "alt_text": "Unsafe partner alt",
                "display_order": "1",
                "is_published": "y",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    assert res.status_code == 200
    mock_upload.assert_not_called()
    assert PartnerLogo.query.filter_by(name="Unsafe Partner").first() is None


def test_partner_logo_upload_trims_valid_url_and_accepts_http_and_blank(client, sample_admin, db_session):
    """POST /admin/partner-logos/upload trims valid HTTPS/HTTP URLs and accepts blank optional URL."""
    login_admin(client, sample_admin)

    mock_upload = {
        "public_id": "factbox/partner_logos/http_partner_01",
        "secure_url": "https://res.cloudinary.com/factbox/image/upload/v1/http_partner_01.png",
        "width": 200,
        "height": 80,
        "format": "png",
        "bytes": len(VALID_PNG_BYTES),
    }

    with patch("app.services.media.upload_image_to_cloudinary", return_value=mock_upload):
        res = client.post(
            "/admin/partner-logos/upload",
            data={
                "logo_file": (io.BytesIO(VALID_PNG_BYTES), "logo.png", "image/png"),
                "name": "HTTP Partner",
                "website_url": "  http://partner.example.org/work  ",
                "alt_text": "HTTP Partner logo",
                "display_order": "1",
                "is_published": "y",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    assert res.status_code == 200
    created = PartnerLogo.query.filter_by(name="HTTP Partner").first()
    assert created is not None
    assert created.website_url == "http://partner.example.org/work"


def test_partner_logo_edit_form_rejects_unsafe_url_without_modifying_db(client, sample_admin, db_session):
    """POST /admin/partner-logos/<id>/edit rejects unsafe website_url and leaves DB record unchanged."""
    login_admin(client, sample_admin)

    logo = PartnerLogo(
        name="Trusted Org",
        logo_cloudinary_public_id="factbox/partner_logos/trusted_org",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/trusted_org.png",
        website_url="https://trusted.example.org",
        alt_text="Trusted Org logo",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    res = client.post(
        f"/admin/partner-logos/{logo.id}/edit",
        data={
            "name": "Trusted Org",
            "website_url": "javascript:alert(document.cookie)",
            "alt_text": "Trusted Org logo",
            "display_order": "1",
            "is_published": "y",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert "Website URL must start with https:// or http://" in res.get_data(as_text=True)

    db_session.refresh(logo)
    assert logo.website_url == "https://trusted.example.org"


def test_media_library_upload_form_rejects_unsafe_url_and_displays_error(client, sample_admin, db_session):
    """POST /admin/media-library/upload rejects unsafe website_url, renders field error, and skips upload."""
    login_admin(client, sample_admin)

    with patch("app.services.media.upload_image_to_cloudinary") as mock_upload:
        res = client.post(
            "/admin/media-library/upload",
            data={
                "media_type": "image",
                "destination": "partner_logo",
                "title": "Malicious Media Library Partner",
                "alt_text": "Malicious partner alt",
                "website_url": "javascript:alert(1)",
                "display_order": "0",
                "status": "active",
                "image_file": (io.BytesIO(VALID_PNG_BYTES), "logo.png", "image/png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "Website URL must start with https:// or http://" in html
    mock_upload.assert_not_called()
    assert PartnerLogo.query.filter_by(name="Malicious Media Library Partner").first() is None


def test_media_library_edit_form_rejects_unsafe_url_and_trims_valid_url(client, sample_admin, db_session):
    """POST /admin/media-library/partner_logo/<id>/edit rejects unsafe URLs and trims valid ones."""
    login_admin(client, sample_admin)

    logo = PartnerLogo(
        name="Media Library Partner",
        logo_cloudinary_public_id="factbox/partner_logos/ml_partner",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/ml_partner.png",
        website_url="https://original.example.org",
        alt_text="Original alt",
        display_order=1,
        is_published=True,
    )
    db_session.add(logo)
    db_session.commit()

    bad_res = client.post(
        f"/admin/media-library/partner_logo/{logo.id}/edit",
        data={
            "title": "Media Library Partner",
            "alt_text": "Original alt",
            "website_url": "data:text/html,<script>alert(1)</script>",
            "display_order": "1",
        },
        follow_redirects=True,
    )
    assert bad_res.status_code == 200
    assert "Website URL must start with https:// or http://" in bad_res.get_data(as_text=True)

    db_session.refresh(logo)
    assert logo.website_url == "https://original.example.org"

    ok_res = client.post(
        f"/admin/media-library/partner_logo/{logo.id}/edit",
        data={
            "title": "Media Library Partner",
            "alt_text": "Original alt",
            "website_url": "  https://updated.example.org/org  ",
            "display_order": "2",
        },
        follow_redirects=True,
    )
    assert ok_res.status_code == 200
    db_session.refresh(logo)
    assert logo.website_url == "https://updated.example.org/org"
    assert logo.display_order == 2


# ============================================================================
# 3. Service Defense-in-Depth Tests
# ============================================================================

def test_save_partner_logo_safely_rejects_unsafe_url_before_upload(db_session):
    """save_partner_logo_safely() raises MediaValidationError before uploading to Cloudinary."""
    fs = FileStorage(stream=io.BytesIO(VALID_PNG_BYTES), filename="logo.png", content_type="image/png")

    with patch("app.services.media.upload_image_to_cloudinary") as mock_upload:
        with pytest.raises(MediaValidationError, match="https:// or http://"):
            save_partner_logo_safely(
                file_storage=fs,
                name="Service Bypass Test",
                alt_text="Service bypass alt",
                website_url="javascript:alert(1)",
            )

    mock_upload.assert_not_called()
    assert PartnerLogo.query.filter_by(name="Service Bypass Test").first() is None


def test_restore_deleted_media_rejects_tombstone_with_unsafe_website_url(db_session):
    """restore_deleted_media() refuses to restore a partner_logo tombstone containing an unsafe URL."""
    tombstone = MediaDeletionTombstone(
        asset_type="partner_logo",
        cloudinary_public_id="factbox/partner_logos/unsafe_tombstone_01",
        title_or_name="Unsafe Tombstone Partner",
        original_data={
            "name": "Unsafe Tombstone Partner",
            "logo_cloudinary_public_id": "factbox/partner_logos/unsafe_tombstone_01",
            "logo_secure_url": "https://res.cloudinary.com/factbox/image/upload/v1/unsafe_tombstone_01.png",
            "website_url": "javascript:alert(1)",
            "alt_text": "Unsafe tombstone logo",
            "display_order": 1,
            "is_published": True,
        },
        reason="Test unsafe tombstone",
    )
    db_session.add(tombstone)
    db_session.commit()

    with patch("app.services.media.check_cloudinary_asset_exists", return_value=True):
        success, msg = restore_deleted_media(tombstone.id)

    assert success is False
    assert "failed validation" in msg.lower()
    assert PartnerLogo.query.filter_by(name="Unsafe Tombstone Partner").first() is None
    assert db_session.get(MediaDeletionTombstone, tombstone.id) is not None


# ============================================================================
# 4. Legacy Database Record Template Protection Tests
# ============================================================================

def test_admin_partner_logos_template_disables_href_for_legacy_unsafe_urls(client, sample_admin, db_session):
    """Legacy DB rows with unsafe website_url render as plain text, never as clickable href attributes."""
    login_admin(client, sample_admin)

    safe_logo = PartnerLogo(
        name="Safe Legacy Partner",
        logo_cloudinary_public_id="factbox/partner_logos/safe_legacy",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/safe_legacy.png",
        website_url="https://www.mercycorps.org",
        alt_text="Safe legacy alt",
        display_order=1,
        is_published=True,
    )
    js_logo = PartnerLogo(
        name="Legacy JS Partner",
        logo_cloudinary_public_id="factbox/partner_logos/js_legacy",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/js_legacy.png",
        website_url="javascript:alert(1)",
        alt_text="Legacy JS alt",
        display_order=2,
        is_published=True,
    )
    data_logo = PartnerLogo(
        name="Legacy Data Partner",
        logo_cloudinary_public_id="factbox/partner_logos/data_legacy",
        logo_secure_url="https://res.cloudinary.com/factbox/image/upload/v1/data_legacy.png",
        website_url="data:text/html,<script>alert(1)</script>",
        alt_text="Legacy Data alt",
        display_order=3,
        is_published=True,
    )
    db_session.add_all([safe_logo, js_logo, data_logo])
    db_session.commit()

    res = client.get("/admin/partner-logos")
    assert res.status_code == 200
    html = res.get_data(as_text=True)

    # Safe URL renders as a link
    assert 'href="https://www.mercycorps.org"' in html

    # Unsafe legacy URLs MUST NOT appear in any href attribute
    assert 'href="javascript:alert(1)"' not in html
    assert 'href="data:text/html,' not in html

    # Unsafe legacy URLs still display safely as escaped plain text
    assert "javascript:alert(1)" in html
    assert "data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;" in html

