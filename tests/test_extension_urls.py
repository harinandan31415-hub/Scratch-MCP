from __future__ import annotations

import unittest

from scratch_mcp.security.urls import ExtensionURLError, validate_extension_url


class ExtensionURLTests(unittest.TestCase):
    def test_accepts_public_https_url(self) -> None:
        url = "https://extensions.example.org/extension.js"
        self.assertEqual(validate_extension_url(url), url)

    def test_http_requires_explicit_opt_in(self) -> None:
        with self.assertRaises(ExtensionURLError):
            validate_extension_url("http://extensions.example.org/extension.js")
        url = "http://extensions.example.org/extension.js"
        self.assertEqual(validate_extension_url(url, allow_http=True), url)

    def test_rejects_local_and_private_addresses(self) -> None:
        for url in (
            "https://localhost/extension.js",
            "https://printer.local/extension.js",
            "https://127.0.0.1/extension.js",
            "https://10.0.0.4/extension.js",
            "https://192.168.1.10/extension.js",
            "https://[::1]/extension.js",
        ):
            with self.subTest(url=url), self.assertRaises(ExtensionURLError):
                validate_extension_url(url)

    def test_rejects_credentials_and_invalid_hosts(self) -> None:
        for url in (
            "https://user:password@example.org/ext.js",
            "https:///missing-host.js",
            "https://example.org:99999/ext.js",
            "ftp://example.org/ext.js",
            "https://example.org\\evil/ext.js",
            "https://example.org/ext.js\nmalicious",
        ):
            with self.subTest(url=url), self.assertRaises(ExtensionURLError):
                validate_extension_url(url)

    def test_accepts_bounded_data_url(self) -> None:
        value = "data:text/javascript,globalThis.extensionLoaded=true"
        self.assertEqual(validate_extension_url(value), value)

    def test_rejects_empty_and_oversized_data_urls(self) -> None:
        with self.assertRaises(ExtensionURLError):
            validate_extension_url("data:text/javascript,")
        with self.assertRaises(ExtensionURLError):
            validate_extension_url("data:text/javascript," + ("x" * 100), max_data_url_chars=32)

    def test_rejects_non_string_and_overlong_urls(self) -> None:
        with self.assertRaises(ExtensionURLError):
            validate_extension_url(None)  # type: ignore[arg-type]
        with self.assertRaises(ExtensionURLError):
            validate_extension_url("https://example.org/" + ("x" * 9000))



    def test_remote_extension_requires_exact_host_configured_trust(self) -> None:
        import json
        import os
        from unittest.mock import patch

        from scratch_mcp.security.urls import (
            ExtensionTrustError,
            configured_trusted_extension_urls,
            require_trusted_extension_url,
        )

        url = "https://extensions.example.org/extension.js"
        with patch.dict(os.environ, {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": "[]"}):
            self.assertEqual(configured_trusted_extension_urls(), frozenset())
            with self.assertRaises(ExtensionTrustError):
                require_trusted_extension_url(url)

        with patch.dict(
            os.environ,
            {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": json.dumps([url])},
        ):
            self.assertEqual(configured_trusted_extension_urls(), frozenset({url}))
            self.assertEqual(require_trusted_extension_url(url), url)

    def test_extension_trust_policy_fails_closed_on_invalid_configuration(self) -> None:
        import os
        from unittest.mock import patch

        from scratch_mcp.security.urls import (
            ExtensionTrustError,
            configured_trusted_extension_urls,
        )

        for raw in ("not-json", "{}", '["data:text/javascript,alert(1)"]', '[42]'):
            with self.subTest(raw=raw), patch.dict(
                os.environ, {"SCRATCH_MCP_TRUSTED_EXTENSION_URLS": raw}
            ):
                with self.assertRaises(ExtensionTrustError):
                    configured_trusted_extension_urls()


    def test_resolves_and_pins_only_public_extension_addresses(self) -> None:
        import socket
        from scratch_mcp.security.urls import resolve_extension_host_addresses

        calls = []

        def fake_resolver(host, port, *, type):
            calls.append((host, port, type))
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("151.101.1.69", port)),
            ]

        urls = [
            "https://extensions.example.org/extension.js",
            "https://extensions.example.org/another.js",
            "https://cdn.example.net/extension.js",
            "data:text/javascript,globalThis.extensionLoaded=true",
        ]

        def resolver(host, port, *, type):
            if host == "extensions.example.org":
                return fake_resolver(host, port, type=type)
            calls.append((host, port, type))
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("104.18.32.47", port)),
            ]

        self.assertEqual(
            resolve_extension_host_addresses(urls, resolver=resolver),
            {
                "extensions.example.org": "93.184.216.34",
                "cdn.example.net": "104.18.32.47",
            },
        )
        self.assertEqual(
            [item[0] for item in calls],
            ["extensions.example.org", "cdn.example.net"],
            "Each hostname should be resolved exactly once.",
        )

    def test_rejects_mixed_public_and_private_dns_answers(self) -> None:
        import socket
        from scratch_mcp.security.urls import ExtensionNetworkError, resolve_extension_host_addresses

        def fake_resolver(host, port, *, type):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            ]

        with self.assertRaises(ExtensionNetworkError):
            resolve_extension_host_addresses(
                ["https://extensions.example.org/extension.js"],
                resolver=fake_resolver,
            )

    def test_rejects_private_only_dns_answers(self) -> None:
        import socket
        from scratch_mcp.security.urls import ExtensionNetworkError, resolve_extension_host_addresses

        def fake_resolver(host, port, *, type):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", port)),
            ]

        with self.assertRaises(ExtensionNetworkError):
            resolve_extension_host_addresses(
                ["https://extensions.example.org/extension.js"],
                resolver=fake_resolver,
            )

    def test_rejects_literal_non_public_ip_even_when_url_validation_is_bypassed(self) -> None:
        from scratch_mcp.security.urls import ExtensionNetworkError, resolve_extension_host_addresses

        with self.assertRaises(ExtensionNetworkError):
            resolve_extension_host_addresses(["https://127.0.0.1/extension.js"])

    def test_dns_resolution_failure_fails_closed(self) -> None:
        from scratch_mcp.security.urls import ExtensionNetworkError, resolve_extension_host_addresses

        def fake_resolver(host, port, *, type):
            raise OSError("resolver unavailable")

        with self.assertRaises(ExtensionNetworkError):
            resolve_extension_host_addresses(
                ["https://extensions.example.org/extension.js"],
                resolver=fake_resolver,
            )


if __name__ == "__main__":
    unittest.main()
