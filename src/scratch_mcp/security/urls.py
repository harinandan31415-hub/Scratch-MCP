"""Validation for remote extension URLs and browser network allowlists."""
from __future__ import annotations

import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit


class ExtensionURLError(ValueError):
    """An extension URL is invalid or violates the network policy."""


class ExtensionNetworkError(ExtensionURLError):
    """The resolved destination violates connection-time extension network policy."""


def resolve_extension_host_addresses(
    extension_urls: list[str] | tuple[str, ...] | set[str],
    *,
    resolver=socket.getaddrinfo,
    max_answers: int = 32,
) -> dict[str, str]:
    """Resolve each trusted HTTP(S) hostname once and pin its first public IP.

    Every DNS answer must be globally routable. A mixed public/private answer
    set fails closed. The returned numeric addresses are dialled directly by
    the screenshot sidecar; the original host remains the HTTP Host and TLS
    certificate identity.
    """
    if not isinstance(extension_urls, (list, tuple, set, frozenset)) or len(extension_urls) > 100:
        raise ExtensionNetworkError("A bounded list of trusted extension URLs is required.")

    pinned: dict[str, str] = {}
    for raw_url in extension_urls:
        try:
            validated = validate_extension_url(raw_url)
            parsed = urlsplit(validated)
            scheme = parsed.scheme.lower()
            if scheme == "data":
                continue
            hostname = parsed.hostname
            if scheme not in {"http", "https"} or not hostname:
                raise ExtensionNetworkError("Only trusted HTTP(S) extension URLs can be resolved.")
            try:
                literal = ipaddress.ip_address(hostname)
                normalized_host = str(literal)
            except ValueError:
                normalized_host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
                if (
                    not normalized_host
                    or normalized_host.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
                ):
                    raise ExtensionNetworkError("Local and special-use extension hosts are blocked.")
                if all(label.isdigit() or label.startswith("0x") for label in normalized_host.split(".")):
                    raise ExtensionNetworkError("Non-canonical numeric extension hosts are blocked.")
                literal = None
        except ExtensionURLError as exc:
            if isinstance(exc, ExtensionNetworkError):
                raise
            raise ExtensionNetworkError(f"Invalid trusted extension URL: {exc}") from exc
        except (ValueError, UnicodeError) as exc:
            raise ExtensionNetworkError("Invalid trusted extension hostname.") from exc

        if normalized_host in pinned:
            continue
        if literal is not None:
            if not literal.is_global:
                raise ExtensionNetworkError("Non-public extension IP addresses are blocked.")
            pinned[normalized_host] = str(literal)
            continue

        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            answers = resolver(normalized_host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ExtensionNetworkError(
                f"DNS resolution failed for trusted extension host {normalized_host}."
            ) from exc
        if not answers or len(answers) > max_answers:
            raise ExtensionNetworkError(
                f"DNS returned an invalid number of addresses for trusted extension host {normalized_host}."
            )

        first_public_address: str | None = None
        for answer in answers:
            try:
                family, socktype, _protocol, _canonname, sockaddr = answer
                if family not in (socket.AF_INET, socket.AF_INET6) or socktype not in (0, socket.SOCK_STREAM):
                    raise ExtensionNetworkError("Unsupported extension DNS address family.")
                address_text = sockaddr[0]
                if "%" in address_text:
                    raise ExtensionNetworkError("Scoped IPv6 extension destinations are blocked.")
                address = ipaddress.ip_address(address_text)
                expected_family = socket.AF_INET if address.version == 4 else socket.AF_INET6
                if family != expected_family:
                    raise ExtensionNetworkError("Extension DNS returned an inconsistent address family.")
                if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                    if not address.ipv4_mapped.is_global:
                        raise ExtensionNetworkError("Extension DNS returned a non-public mapped address.")
                if not address.is_global:
                    raise ExtensionNetworkError(
                        f"DNS for trusted extension host {normalized_host} returned a non-public IP."
                    )
                if first_public_address is None:
                    first_public_address = str(address)
            except (IndexError, TypeError, ValueError) as exc:
                if isinstance(exc, ExtensionNetworkError):
                    raise
                raise ExtensionNetworkError("Malformed trusted extension DNS answer.") from exc

        if first_public_address is None:
            raise ExtensionNetworkError(
                f"DNS for trusted extension host {normalized_host} returned no usable public IP."
            )
        pinned[normalized_host] = first_public_address

    return pinned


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
