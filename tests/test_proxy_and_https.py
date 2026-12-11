"""Tests for Render reverse-proxy handling (ProxyFix) and HTTPS behavior."""
from werkzeug.middleware.proxy_fix import ProxyFix

from app import create_app
from app.config import ProductionConfig, DevelopmentConfig, TestingConfig, get_config
from app.extensions import mail
from app.models.admin import AdminAuditEvent


def test_production_proxy_configuration(monkeypatch):
    """ProductionConfig enables ProxyFix with Render's single-hop IP and proto trust."""
    from app.extensions import limiter

    original_enabled = limiter.enabled
    monkeypatch.setenv("SECRET_KEY", "super-secret-unique-production-key-999")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://prod_user:secret@dpg-abc123.oregon-postgres.render.com/factbox_prod",
    )

    try:
        prod_app = create_app("production")
        assert prod_app.config["TRUST_PROXY_HEADERS"] is True
        assert prod_app.config["PREFERRED_URL_SCHEME"] == "https"
        assert isinstance(prod_app.wsgi_app, ProxyFix)
        assert prod_app.wsgi_app.x_for == 1
        assert prod_app.wsgi_app.x_proto == 1
        assert prod_app.wsgi_app.x_host == 0
        assert prod_app.wsgi_app.x_port == 0
        assert prod_app.wsgi_app.x_prefix == 0
    finally:
        limiter.enabled = original_enabled


def test_development_and_testing_do_not_trust_forwarded_headers(app):
    """Development and Testing configs do not wrap wsgi_app in ProxyFix."""
    dev_cfg = get_config("development")
    test_cfg = get_config("testing")

    assert isinstance(dev_cfg, DevelopmentConfig)
    assert dev_cfg.TRUST_PROXY_HEADERS is False
    assert isinstance(test_cfg, TestingConfig)
    assert test_cfg.TRUST_PROXY_HEADERS is False
    assert not isinstance(app.wsgi_app, ProxyFix)


def test_development_ignores_forwarded_headers_on_request(client, db_session, sample_admin):
    """Without ProxyFix, spoofed X-Forwarded-For and X-Forwarded-Proto are ignored."""
    resp = client.post(
        "/admin/login",
        data={"email": sample_admin.email, "password": "SecurePassword2026!"},
        headers={
            "X-Forwarded-For": "203.0.113.99",
            "X-Forwarded-Proto": "https",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    event = (
        AdminAuditEvent.query.filter_by(
            admin_user_id=sample_admin.id, event_type="login_success"
        )
        .order_by(AdminAuditEvent.occurred_at.desc())
        .first()
    )
    assert event is not None
    assert event.safe_metadata["ip"] != "203.0.113.99"


def test_proxy_fix_https_password_reset_url_and_host_not_spoofable(
    app, db_session, sample_admin, monkeypatch
):
    """With Production ProxyFix settings, password-reset URLs use HTTPS and ignore X-Forwarded-Host."""
    sent_emails = []
    monkeypatch.setattr(mail, "send", lambda msg: sent_emails.append(msg))

    original_wsgi = app.wsgi_app
    app.wsgi_app = ProxyFix(
        original_wsgi,
        x_for=ProductionConfig.PROXY_FIX_X_FOR,
        x_proto=ProductionConfig.PROXY_FIX_X_PROTO,
        x_host=ProductionConfig.PROXY_FIX_X_HOST,
        x_port=ProductionConfig.PROXY_FIX_X_PORT,
        x_prefix=ProductionConfig.PROXY_FIX_X_PREFIX,
    )
    try:
        proxy_client = app.test_client()
        resp = proxy_client.post(
            "/admin/forgot-password",
            data={"email": sample_admin.email},
            headers={
                "Host": "factboxconsult.com",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "198.51.100.5, 203.0.113.42",
                "X-Forwarded-Host": "attacker.example.com",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert len(sent_emails) == 1
        body = sent_emails[0].body
        assert "https://factboxconsult.com/admin/reset-password/" in body
        assert "attacker.example.com" not in body

        event = (
            AdminAuditEvent.query.filter_by(
                admin_user_id=sample_admin.id, event_type="password_reset_requested"
            )
            .order_by(AdminAuditEvent.occurred_at.desc())
            .first()
        )
        assert event is not None
        # Rightmost single hop from X-Forwarded-For is used; spoofed leftmost IP is ignored
        assert event.safe_metadata["ip"] == "203.0.113.42"
    finally:
        app.wsgi_app = original_wsgi


def test_proxy_fix_client_ip_rate_limiting_and_audit_logging(db_session, sample_admin, monkeypatch):
    """Rate limiting and audit logging use the real client IP resolved by ProxyFix."""
    from app.extensions import limiter

    original_enabled = limiter.enabled
    monkeypatch.setattr(TestingConfig, "RATELIMIT_ENABLED", True)
    rate_app = create_app("testing")
    rate_app.wsgi_app = ProxyFix(
        rate_app.wsgi_app,
        x_for=ProductionConfig.PROXY_FIX_X_FOR,
        x_proto=ProductionConfig.PROXY_FIX_X_PROTO,
        x_host=ProductionConfig.PROXY_FIX_X_HOST,
        x_port=ProductionConfig.PROXY_FIX_X_PORT,
        x_prefix=ProductionConfig.PROXY_FIX_X_PREFIX,
    )
    limiter.reset()
    try:
        proxy_client = rate_app.test_client()

        # 10 failed login attempts from client IP A (with spoofed leftmost IP)
        for _ in range(10):
            r = proxy_client.post(
                "/admin/login",
                data={"email": sample_admin.email, "password": "WrongPassword!"},
                headers={"X-Forwarded-For": "192.0.2.1, 198.51.100.10"},
            )
            assert r.status_code == 401

        # 11th request from same real client IP A is rate-limited
        r_limited = proxy_client.post(
            "/admin/login",
            data={"email": sample_admin.email, "password": "WrongPassword!"},
            headers={"X-Forwarded-For": "192.0.2.2, 198.51.100.10"},
        )
        assert r_limited.status_code == 429

        # Request from a different real client IP B is NOT rate-limited
        r_other = proxy_client.post(
            "/admin/login",
            data={"email": sample_admin.email, "password": "SecurePassword2026!"},
            headers={"X-Forwarded-For": "198.51.100.10, 198.51.100.20"},
            follow_redirects=False,
        )
        assert r_other.status_code == 302

        with rate_app.app_context():
            audit = (
                AdminAuditEvent.query.filter_by(
                    admin_user_id=sample_admin.id, event_type="login_success"
                )
                .order_by(AdminAuditEvent.occurred_at.desc())
                .first()
            )
            assert audit is not None
            assert audit.safe_metadata["ip"] == "198.51.100.20"
    finally:
        limiter.reset()
        limiter.enabled = original_enabled


def test_production_proxy_fix_rejects_negative_and_non_integer_values(monkeypatch):
    """ProductionConfig rejects negative or non-integer PROXY_FIX_X_* values."""
    import pytest

    monkeypatch.setenv("SECRET_KEY", "super-secret-unique-production-key-999")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://prod_user:secret@dpg-abc123.oregon-postgres.render.com/factbox_prod",
    )

    monkeypatch.setenv("PROXY_FIX_X_FOR", "-1")
    with pytest.raises(ValueError, match="non-negative integer"):
        ProductionConfig()

    monkeypatch.setenv("PROXY_FIX_X_FOR", "abc")
    with pytest.raises(ValueError):
        ProductionConfig()


def test_proxy_fix_sets_request_is_secure_and_secure_session_cookie(
    db_session, sample_admin, monkeypatch
):
    """Under production HTTPS proxy headers, request.is_secure is True and session cookie has Secure."""
    from flask import request
    from app.extensions import limiter

    original_enabled = limiter.enabled
    monkeypatch.setattr(TestingConfig, "RATELIMIT_ENABLED", False)
    monkeypatch.setattr(
        TestingConfig,
        "SESSION_COOKIE_SECURE",
        ProductionConfig.SESSION_COOKIE_SECURE,
        raising=False,
    )
    https_app = create_app("testing")
    https_app.wsgi_app = ProxyFix(
        https_app.wsgi_app,
        x_for=ProductionConfig.PROXY_FIX_X_FOR,
        x_proto=ProductionConfig.PROXY_FIX_X_PROTO,
        x_host=ProductionConfig.PROXY_FIX_X_HOST,
        x_port=ProductionConfig.PROXY_FIX_X_PORT,
        x_prefix=ProductionConfig.PROXY_FIX_X_PREFIX,
    )

    observed_is_secure = []

    @https_app.before_request
    def capture_is_secure():
        observed_is_secure.append((request.is_secure, request.scheme))

    try:
        https_client = https_app.test_client()
        resp = https_client.post(
            "/admin/login",
            data={"email": sample_admin.email, "password": "SecurePassword2026!"},
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "203.0.113.55",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert observed_is_secure == [(True, "https")]

        set_cookies = resp.headers.getlist("Set-Cookie")
        assert any("Secure" in cookie for cookie in set_cookies)
    finally:
        limiter.enabled = original_enabled


def test_production_static_assets_cached_and_served_under_proxy(monkeypatch):
    """ProductionConfig serves core static assets with 200 OK and max-age=3600 under ProxyFix."""
    from app.extensions import limiter

    original_enabled = limiter.enabled
    monkeypatch.setenv("SECRET_KEY", "super-secret-unique-production-key-999")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://prod_user:secret@dpg-abc123.oregon-postgres.render.com/factbox_prod",
    )

    try:
        prod_app = create_app("production")
        assert prod_app.config["SEND_FILE_MAX_AGE_DEFAULT"] == 3600

        client = prod_app.test_client()
        for path, expected_ct in (
            ("/static/css/main.css?v=3.1", "text/css"),
            ("/static/img/factbox_logo.png?v=3.1", "image/png"),
            ("/static/js/main.js?v=3.1", "text/javascript"),
        ):
            resp = client.get(
                path,
                headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.10"},
            )
            assert resp.status_code == 200
            assert len(resp.data) > 0
            assert expected_ct in resp.headers.get("Content-Type", "")
            assert "max-age=3600" in resp.headers.get("Cache-Control", "")
    finally:
        limiter.enabled = original_enabled

