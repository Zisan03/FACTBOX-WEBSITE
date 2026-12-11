"""Application configuration module.

Implements environment-specific configurations with fail-closed validation.
Enforces ADR-001: PostgreSQL only; SQLite is strictly prohibited.
"""
import os
from urllib.parse import urlparse


def clean_database_url(url: str | None) -> str:
    """Normalize PostgreSQL URL and validate that SQLite is never used."""
    if not url:
        raise ValueError("DATABASE_URL is not configured.")

    if url.startswith("sqlite"):
        raise ValueError(
            "SQLite is prohibited by project architecture (ADR-001). "
            "PostgreSQL is mandatory across all environments."
        )

    # Convert deprecated postgres:// prefix to postgresql://
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)

    return url


class BaseConfig:
    """Base configuration shared by all environments."""
    SECRET_KEY = os.getenv("SECRET_KEY", "insecure-default-change-me")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 300,
    }
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # Cookie security defaults
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Reverse proxy configuration (disabled by default in development and testing)
    TRUST_PROXY_HEADERS = False
    PROXY_FIX_X_FOR = 0
    PROXY_FIX_X_PROTO = 0
    PROXY_FIX_X_HOST = 0
    PROXY_FIX_X_PORT = 0
    PROXY_FIX_X_PREFIX = 0

    # Media & Uploads (ADR-004: Cloudinary is media store, 10MB limit)
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB
    CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME")
    CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY")
    CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET")

    # Email Notifications (ADR-005: Internal enquiry notifications via Gmail SMTP)
    MAIL_SERVER = os.getenv("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.getenv("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() in ("true", "1", "yes")
    MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "false").lower() in ("true", "1", "yes")
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER", os.getenv("MAIL_USERNAME", "noreply@factboxconsult.com"))
    ENQUIRY_RECIPIENT = os.getenv("ENQUIRY_RECIPIENT", "info@factboxconsult.com")
    MAIL_SUPPRESS_SEND = False


class DevelopmentConfig(BaseConfig):
    """Configuration for local development."""
    DEBUG = True
    TESTING = False

    def __init__(self):
        super().__init__()
        raw_url = os.getenv("DATABASE_URL")
        self.SQLALCHEMY_DATABASE_URI = clean_database_url(raw_url)


class TestingConfig(BaseConfig):
    """Configuration for automated test suite.

    Requires an isolated test PostgreSQL database.
    """
    __test__ = False
    DEBUG = False
    TESTING = True
    WTF_CSRF_ENABLED = False  # Allows straightforward testing of endpoints
    RATELIMIT_ENABLED = False  # Disables throttling during automated testing
    MAIL_SUPPRESS_SEND = True  # Prevents actual socket connection during tests

    def __init__(self):
        super().__init__()
        test_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
        self.SQLALCHEMY_DATABASE_URI = clean_database_url(test_url)


class ProductionConfig(BaseConfig):
    """Fail-closed configuration for production deployment."""
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"
    SEND_FILE_MAX_AGE_DEFAULT = 3600

    # Render terminates TLS at its single reverse-proxy hop and forwards client IP and protocol.
    # Only X-Forwarded-For (x_for=1) and X-Forwarded-Proto (x_proto=1) are trusted by default;
    # X-Forwarded-Host/Port/Prefix remain untrusted (0) to prevent header injection.
    TRUST_PROXY_HEADERS = True
    PROXY_FIX_X_FOR = 1
    PROXY_FIX_X_PROTO = 1
    PROXY_FIX_X_HOST = 0
    PROXY_FIX_X_PORT = 0
    PROXY_FIX_X_PREFIX = 0

    def __init__(self):
        super().__init__()
        # Validate SECRET_KEY
        secret = os.getenv("SECRET_KEY")
        if not secret or secret in ("insecure-default-change-me", "dev-secret-key-replace-in-prod-factbox-consult-2026"):
            raise ValueError("Production requires a strong, non-default SECRET_KEY.")
        self.SECRET_KEY = secret

        # Validate PostgreSQL URL
        prod_url = os.getenv("DATABASE_URL")
        cleaned_url = clean_database_url(prod_url)

        parsed = urlparse(cleaned_url)
        if parsed.hostname in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("Production DATABASE_URL must not point to localhost.")

        self.SQLALCHEMY_DATABASE_URI = cleaned_url

        for env_name, attr_name, default in (
            ("PROXY_FIX_X_FOR", "PROXY_FIX_X_FOR", 1),
            ("PROXY_FIX_X_PROTO", "PROXY_FIX_X_PROTO", 1),
            ("PROXY_FIX_X_HOST", "PROXY_FIX_X_HOST", 0),
            ("PROXY_FIX_X_PORT", "PROXY_FIX_X_PORT", 0),
            ("PROXY_FIX_X_PREFIX", "PROXY_FIX_X_PREFIX", 0),
        ):
            raw_val = os.getenv(env_name)
            if raw_val is not None:
                val = int(raw_val)
                if val < 0:
                    raise ValueError(f"{env_name} must be a non-negative integer.")
                setattr(self, attr_name, val)
            else:
                setattr(self, attr_name, default)


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(config_name: str | None = None) -> BaseConfig:
    """Retrieve and instantiate configuration by environment name."""
    name = config_name or os.getenv("FLASK_CONFIG", "development").lower()
    config_class = CONFIG_MAP.get(name)
    if not config_class:
        raise ValueError(f"Unknown configuration environment: '{name}'. Choose from: {list(CONFIG_MAP.keys())}")
    return config_class()
