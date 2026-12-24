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


if __name__ == "__main__":
    unittest.main()
