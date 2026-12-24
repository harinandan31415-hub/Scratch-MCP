"""Validation for remote extension URLs and browser network allowlists."""
from __future__ import annotations

import ipaddress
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
