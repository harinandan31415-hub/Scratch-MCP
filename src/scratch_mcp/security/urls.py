"""Validation for remote extension URLs and browser network allowlists."""
from __future__ import annotations

import ipaddress
import json
import os
from urllib.parse import urlsplit


class ExtensionURLError(ValueError):
    """An extension URL is invalid or violates the network policy."""


def validate_extension_url(value: str, *, allow_http: bool | None = None,
                           max_data_url_chars: int = 2 * 1024 * 1024) -> str:
    """Validate one remote extension URL without making a network request.

    HTTPS is the default for remote URLs. Plain HTTP requires the explicit
    SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP=true setting. Literal private,
    loopback, link-local, reserved and non-global IPs plus local hostnames are
    rejected. This does not resolve DNS; it is not a defense against DNS
    rebinding or a compromised public host.
    """
    if (
        not isinstance(value, str) or not value or len(value) > 8192
        or any(ord(char) <= 32 or ord(char) == 127 or char == chr(92) for char in value)
    ):
        raise ExtensionURLError("Extension URL must be a bounded string without whitespace, controls, or backslashes.")
    if value.lower().startswith("data:"):
        if len(value) > max_data_url_chars:
            raise ExtensionURLError("Inline data extension exceeds the configured size limit.")
        if "," not in value or not value.split(",", 1)[1]:
            raise ExtensionURLError("Inline data extension is empty or malformed.")
        return value

    try:
        parsed = urlsplit(value)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        # Accessing .port validates malformed/out-of-range port values.
        _ = parsed.port
    except ValueError as exc:
        raise ExtensionURLError(f"Malformed extension URL: {exc}") from exc

    if scheme not in {"https", "http"}:
        raise ExtensionURLError("Extension URL must use https:// (or an allowed data: URL).")
    if scheme == "http":
        if allow_http is None:
            allow_http = os.environ.get("SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP", "").strip().lower() in {
                "1", "true", "yes", "on"
            }
        if not allow_http:
            raise ExtensionURLError(
                "Plain HTTP extension URLs are disabled. Use HTTPS or explicitly set "
                "SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP=true."
            )
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise ExtensionURLError("Extension URL must have a host and must not contain credentials.")

    if "%" in hostname:
        raise ExtensionURLError("Percent-encoded hostnames are not allowed.")
    try:
        address = ipaddress.ip_address(hostname)
        host = str(address)
    except ValueError:
        try:
            host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ExtensionURLError("Invalid internationalized hostname.") from exc
        if not host or len(host) > 253:
            raise ExtensionURLError("Invalid hostname length.")
        labels = host.split(".")
        if any(
            not label or len(label) > 63
            or not (label[0].isalnum() and label[-1].isalnum())
            or any(not (char.isalnum() or char == "-") for char in label)
            for label in labels
        ):
            raise ExtensionURLError("Invalid hostname syntax.")
        # Block unusual numeric host spellings that browsers may interpret as
        # IPv4 addresses even though ipaddress does not accept their notation.
        if all(label.isdigit() or label.startswith("0x") for label in labels):
            raise ExtensionURLError("Non-canonical numeric hostnames are not allowed.")
        if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
            raise ExtensionURLError("Local and internal hostnames are not allowed for remote extensions.")
        address = None

    if address is not None and not address.is_global:
        raise ExtensionURLError("Non-public IP addresses are not allowed for remote extensions.")
    return value


class ExtensionTrustError(PermissionError):
    """A custom extension URL is not explicitly trusted by the host."""


TRUSTED_EXTENSION_URLS_ENV = "SCRATCH_MCP_TRUSTED_EXTENSION_URLS"


def configured_trusted_extension_urls() -> frozenset[str]:
    """Read the host-owned exact-URL trust policy.

    The environment value must be a JSON array of public HTTPS URLs (or HTTP
    URLs only when the separate insecure-HTTP opt-in is enabled). Model/tool
    arguments cannot modify this policy. Empty or unset configuration trusts
    no custom extensions. Inline data URLs are never eligible for this policy.
    """
    raw = os.environ.get(TRUSTED_EXTENSION_URLS_ENV, "[]")
    try:
        values = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ExtensionTrustError(
            f"{TRUSTED_EXTENSION_URLS_ENV} must be a JSON array of exact URLs."
        ) from exc
    if not isinstance(values, list) or len(values) > 100:
        raise ExtensionTrustError(
            f"{TRUSTED_EXTENSION_URLS_ENV} must contain at most 100 exact URLs."
        )

    trusted: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise ExtensionTrustError("Trusted extension URL entries must be strings.")
        try:
            validated = validate_extension_url(value)
        except ExtensionURLError as exc:
            raise ExtensionTrustError(f"Invalid trusted extension URL: {exc}") from exc
        if urlsplit(validated).scheme.lower() not in {"https", "http"}:
            raise ExtensionTrustError(
                "Host trust policy only accepts remote HTTP(S) URLs; data URLs cannot be trusted."
            )
        trusted.add(validated)
    return frozenset(trusted)


def require_trusted_extension_url(value: str) -> str:
    """Validate a URL and require an exact match in the host-owned trust policy."""
    try:
        validated = validate_extension_url(value)
    except ExtensionURLError as exc:
        raise ExtensionTrustError(str(exc)) from exc
    if urlsplit(validated).scheme.lower() not in {"https", "http"}:
        raise ExtensionTrustError("Inline data extension URLs are not eligible for host trust.")
    trusted = configured_trusted_extension_urls()
    if validated not in trusted:
        raise ExtensionTrustError(
            "Custom extension URL is not in the host trust policy. "
            f"Add its exact URL to {TRUSTED_EXTENSION_URLS_ENV} outside the model/tool request."
        )
    return validated
