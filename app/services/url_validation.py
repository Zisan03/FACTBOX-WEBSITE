"""Strict server-side validation for external website URLs.

Prevents stored XSS and unsafe link injection across administrative forms,
service writes, restoration flows, and legacy template rendering:
- Allows only http:// and https:// schemes
- Trims leading/trailing spaces; treats empty/None optional inputs as None
- Rejects internal whitespace, ASCII control characters, backslashes,
  protocol-relative URLs, embedded credentials, missing/invalid hostnames,
  and invalid ports
- Never silently rewrites or converts unsafe inputs into valid URLs
"""
import ipaddress
import re
from urllib.parse import urlsplit
from wtforms.validators import ValidationError

MAX_EXTERNAL_URL_LENGTH = 500
ALLOWED_EXTERNAL_SCHEMES = {"http", "https"}

# Strict RFC-style hostname label regex (ASCII letters, digits, hyphens; no leading/trailing hyphen)
_HOSTNAME_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class URLValidationError(ValueError):
    """Raised when an external website URL fails server-side security validation."""


def _is_valid_hostname(hostname: str) -> bool:
    """Validate that hostname is a well-formed public/domain hostname or IP literal."""
    if not hostname or len(hostname) > 253:
        return False

    # Allow valid IPv4 or IPv6 literals
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass

    # Reject leading/trailing dot or consecutive dots
    if hostname.startswith(".") or hostname.endswith(".") or ".." in hostname:
        return False

    labels = hostname.split(".")
    # External website URLs must have a domain with at least two labels (e.g., example.org)
    if len(labels) < 2:
        return False

    for label in labels:
        if not _HOSTNAME_LABEL_RE.match(label):
            return False

    # Final TLD label must be at least 2 characters and not all-numeric
    tld = labels[-1]
    if len(tld) < 2 or tld.isdigit():
        return False

    return True


def validate_external_url(
    raw_url: str | None,
    max_length: int = MAX_EXTERNAL_URL_LENGTH,
) -> str | None:
    """Validate and normalize an optional external website URL.

    Returns:
        - None if raw_url is None or consists solely of spaces.
        - The trimmed URL string if it passes all security and structural checks.

    Raises:
        URLValidationError: If the URL is malformed or uses an unapproved scheme/pattern.
    """
    if raw_url is None:
        return None

    if not isinstance(raw_url, str):
        raise URLValidationError("Website URL must be a valid text string.")

    # Reject ASCII control characters anywhere in the raw input (including \t, \r, \n, \x00, \x7f)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_url):
        raise URLValidationError("Website URL must not contain control characters or line breaks.")

    cleaned = raw_url.strip(" ")
    if not cleaned:
        return None

    if len(cleaned) > max_length:
        raise URLValidationError(f"Website URL must not exceed {max_length} characters.")

    # Reject any remaining whitespace (internal spaces or Unicode whitespace)
    if any(ch.isspace() for ch in cleaned):
        raise URLValidationError("Website URL must not contain spaces or whitespace.")

    # Reject backslashes (browser normalization ambiguity / scheme confusion)
    if "\\" in cleaned:
        raise URLValidationError("Website URL must not contain backslashes.")

    # Reject protocol-relative URLs
    if cleaned.startswith("//"):
        raise URLValidationError("Protocol-relative URLs are not allowed. Use https:// or http://.")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise URLValidationError("Website URL format is invalid.") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_EXTERNAL_SCHEMES:
        raise URLValidationError("Website URL must start with https:// or http://.")

    if not parsed.netloc:
        raise URLValidationError("Website URL must include a valid domain name.")

    # Reject embedded credentials (user:pass@host)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise URLValidationError("Website URL must not contain embedded credentials.")

    # Reject empty explicit port (e.g., https://example.com:)
    # For IPv6 literals [::1]:port, only check the portion after ']'
    host_port = parsed.netloc
    if host_port.startswith("["):
        closing_idx = host_port.find("]")
        if closing_idx == -1:
            raise URLValidationError("Website URL contains a malformed IPv6 host.")
        remainder = host_port[closing_idx + 1 :]
        if remainder == ":":
            raise URLValidationError("Website URL contains an empty port number.")
    elif host_port.endswith(":"):
        raise URLValidationError("Website URL contains an empty port number.")

    # Validate port range if specified
    try:
        port = parsed.port
    except ValueError as exc:
        raise URLValidationError("Website URL contains an invalid port number.") from exc

    if port is not None and not (1 <= port <= 65535):
        raise URLValidationError("Website URL port must be between 1 and 65535.")

    hostname = (parsed.hostname or "").lower()
    if not _is_valid_hostname(hostname):
        raise URLValidationError("Website URL must contain a valid hostname.")

    return cleaned


def safe_external_url(raw_url: str | None) -> str | None:
    """Return a validated external URL string, or None if unsafe/invalid.

    Intended for Jinja template defense-in-depth so legacy or malformed
    database values can never be rendered into clickable href attributes.
    """
    try:
        return validate_external_url(raw_url)
    except URLValidationError:
        return None


class ExternalURLValidator:
    """WTForms validator enforcing strict external HTTP/HTTPS URL rules."""

    def __init__(self, max_length: int = MAX_EXTERNAL_URL_LENGTH):
        self.max_length = max_length

    def __call__(self, form, field):
        try:
            validate_external_url(field.data, max_length=self.max_length)
        except URLValidationError as exc:
            raise ValidationError(str(exc)) from exc

