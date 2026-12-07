"""Tests for administrative CLI commands.

Enforces ROADMAP Stage 2 requirement:
- First reviewed seed/CLI provisioning command for initial administrator
- No public registration and no default credentials
"""
from app.models.admin import AdminUser, AdminAuditEvent


def test_cli_create_admin_success(runner, db_session):
    """create-admin CLI command successfully provisions an administrator."""
    result = runner.invoke(
        args=["create-admin", "--email", "superadmin@factboxconsult.com"],
        input="SecretPass2026!\nSecretPass2026!\n",
    )
    assert result.exit_code == 0
    assert "Successfully provisioned administrator: superadmin@factboxconsult.com" in result.output

    user = AdminUser.query.filter_by(email="superadmin@factboxconsult.com").first()
    assert user is not None
    assert user.is_active is True
    assert user.check_password("SecretPass2026!") is True

    # Audit event should be recorded
    audit = AdminAuditEvent.query.filter_by(
        admin_user_id=user.id, event_type="admin_provisioned_cli"
    ).first()
    assert audit is not None


def test_cli_create_admin_duplicate_rejected(runner, db_session, sample_admin):
    """create-admin CLI command rejects creating an administrator with existing email."""
    result = runner.invoke(
        args=["create-admin", "--email", sample_admin.email],
        input="AnotherPassword2026!\nAnotherPassword2026!\n",
    )
    assert result.exit_code != 0
    assert "already exists" in result.output


def test_cli_create_admin_short_password_rejected(runner, db_session):
    """create-admin CLI command rejects passwords shorter than 12 characters."""
    result = runner.invoke(
        args=["create-admin", "--email", "newadmin@factboxconsult.com"],
        input="ElevenChar1\nElevenChar1\n",
    )
    assert result.exit_code != 0
    assert "at least 12 characters" in result.output


def test_cli_upload_showcase_requires_cloudinary_credentials(runner, app, monkeypatch):
    """upload-showcase-to-cloudinary rejects execution if Cloudinary credentials are missing."""
    monkeypatch.setitem(app.config, "CLOUDINARY_CLOUD_NAME", None)
    monkeypatch.setitem(app.config, "CLOUDINARY_API_KEY", None)
    monkeypatch.setitem(app.config, "CLOUDINARY_API_SECRET", None)
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_KEY", raising=False)
    monkeypatch.delenv("CLOUDINARY_API_SECRET", raising=False)

    result = runner.invoke(args=["upload-showcase-to-cloudinary"])
    assert result.exit_code != 0
    assert "Cloudinary credentials" in result.output


def test_cli_upload_showcase_success(runner, app, db_session, monkeypatch, tmp_path):
    """upload-showcase-to-cloudinary uploads photos and saves records when configured."""
    from unittest.mock import patch

    monkeypatch.setitem(app.config, "CLOUDINARY_CLOUD_NAME", "factbox-cloud")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_KEY", "valid_key")
    monkeypatch.setitem(app.config, "CLOUDINARY_API_SECRET", "valid_secret")

    # Create dummy photo in tmp_path
    valid_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\x00" * 100
    test_photo = tmp_path / "photo_25.jpg"
    test_photo.write_bytes(valid_jpeg)

    mock_upload = {
        "public_id": "factbox/home_hero/mock_hero_25",
        "secure_url": "https://res.cloudinary.com/factbox-cloud/image/upload/mock_hero_25.jpg",
        "width": 1920,
        "height": 1080,
        "format": "jpg",
        "bytes": 50000,
    }

    with patch("cloudinary.uploader.upload", return_value=mock_upload):
        result = runner.invoke(args=[
            "upload-showcase-to-cloudinary",
            "--photos-dir", str(tmp_path),
            "--no-upload-partners",
        ])
        assert result.exit_code == 0
        assert "Completed:" in result.output
        assert "1 showcase photos" in result.output

    from app.models.home_photo import HomePagePhoto
    photo = HomePagePhoto.query.filter_by(cloudinary_public_id="factbox/home_hero/mock_hero_25").first()
    assert photo is not None
    assert photo.title == "Documentary Field Unit"


def test_cli_init_admin_requires_credentials_when_none_exist(runner, db_session, monkeypatch):
    """init-admin fails safely when no admin exists and credentials are missing."""
    monkeypatch.delenv("INITIAL_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)

    result = runner.invoke(args=["init-admin"])
    assert result.exit_code != 0
    assert AdminUser.query.count() == 0


def test_cli_init_admin_rejects_weak_password(runner, db_session, monkeypatch):
    """init-admin enforces a minimum 12-character password."""
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "firstadmin@factboxconsult.com")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "ShortPass1!")  # 11 chars

    result = runner.invoke(args=["init-admin"])
    assert result.exit_code != 0
    assert "at least 12 characters" in result.output
    assert "ShortPass1!" not in result.output
    assert AdminUser.query.count() == 0


def test_cli_init_admin_no_insecure_fallback(runner, db_session, monkeypatch):
    """init-admin never provisions with the removed FactBox2026! fallback."""
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "admin@factboxconsult.com")
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)

    result = runner.invoke(args=["init-admin"])
    assert result.exit_code != 0
    assert AdminUser.query.filter_by(email="admin@factboxconsult.com").first() is None


def test_cli_init_admin_provisions_first_admin_with_explicit_credentials(runner, db_session, monkeypatch):
    """init-admin provisions the first admin when valid >=12-char credentials are supplied."""
    secret = "StrongInitialAdminPass2026!"
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "FirstAdmin@factboxconsult.com")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", secret)

    result = runner.invoke(args=["init-admin"])
    assert result.exit_code == 0
    assert "Successfully provisioned initial administrator: firstadmin@factboxconsult.com" in result.output
    assert secret not in result.output

    admin = AdminUser.query.filter_by(email="firstadmin@factboxconsult.com").first()
    assert admin is not None
    assert admin.is_active is True
    assert admin.check_password(secret) is True

    audit = AdminAuditEvent.query.filter_by(
        admin_user_id=admin.id, event_type="admin_provisioned_cli"
    ).first()
    assert audit is not None
    assert secret not in str(audit.safe_metadata)


def test_cli_init_admin_preserves_existing_admin_and_hash(runner, client, db_session, sample_admin, monkeypatch):
    """init-admin never creates a second admin or alters an existing admin's password hash."""
    original_hash = sample_admin.password_hash
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "otheradmin@factboxconsult.com")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "CompletelyDifferentPass2026!")

    result = runner.invoke(args=["init-admin"])
    assert result.exit_code == 0
    assert "already exists" in result.output

    # No second admin created
    assert AdminUser.query.count() == 1
    db_session.refresh(sample_admin)
    assert sample_admin.password_hash == original_hash

    # Existing admin can still authenticate with original password
    login_resp = client.post(
        "/admin/login",
        data={"email": sample_admin.email, "password": "SecurePassword2026!"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    assert "/admin/dashboard" in login_resp.headers["Location"]


def test_cli_init_admin_repeated_invocation_idempotent(runner, db_session, monkeypatch):
    """Repeated init-admin runs do not overwrite existing credentials."""
    first_secret = "FirstStrongPassword2026!"
    second_secret = "SecondStrongPassword2026!"
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "owner@factboxconsult.com")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", first_secret)

    first_res = runner.invoke(args=["init-admin"])
    assert first_res.exit_code == 0

    admin = AdminUser.query.filter_by(email="owner@factboxconsult.com").first()
    original_hash = admin.password_hash

    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", second_secret)
    second_res = runner.invoke(args=["init-admin"])
    assert second_res.exit_code == 0
    assert "already exists" in second_res.output

    db_session.refresh(admin)
    assert admin.password_hash == original_hash
    assert admin.check_password(first_secret) is True
    assert admin.check_password(second_secret) is False


def test_cli_init_admin_explicit_cli_arguments(runner, db_session, monkeypatch):
    """init-admin accepts explicit --email and --password CLI arguments."""
    monkeypatch.delenv("INITIAL_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)

    secret = "Exact12Chars"  # exactly 12 characters
    result = runner.invoke(
        args=["init-admin", "--email", "cliadmin@factboxconsult.com", "--password", secret]
    )
    assert result.exit_code == 0
    assert "Successfully provisioned initial administrator: cliadmin@factboxconsult.com" in result.output
    assert secret not in result.output

    admin = AdminUser.query.filter_by(email="cliadmin@factboxconsult.com").first()
    assert admin is not None
    assert admin.check_password(secret) is True


def test_cli_init_admin_rejects_invalid_and_whitespace_emails(runner, db_session, monkeypatch):
    """init-admin rejects invalid and whitespace-only administrator emails."""
    monkeypatch.delenv("INITIAL_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)

    for bad_email in ("   ", "not-an-email", "bad email@factboxconsult.com"):
        result = runner.invoke(
            args=["init-admin", "--email", bad_email, "--password", "ValidTwelve12!"]
        )
        assert result.exit_code != 0
        assert AdminUser.query.count() == 0


def test_cli_create_admin_exact_12_char_boundary(runner, db_session):
    """create-admin accepts an exact 12-character password."""
    secret = "Boundary12!!"  # 12 characters
    result = runner.invoke(
        args=["create-admin", "--email", "boundary@factboxconsult.com"],
        input=f"{secret}\n{secret}\n",
    )
    assert result.exit_code == 0
    admin = AdminUser.query.filter_by(email="boundary@factboxconsult.com").first()
    assert admin is not None
    assert admin.check_password(secret) is True


