from __future__ import annotations

import socket
import unittest
from unittest.mock import patch

try:
    from scratch_mcp.security import network as NETWORK
except ImportError:
    NETWORK = None


class ExtensionNetworkBoundaryTests(unittest.TestCase):
    @staticmethod
    def _addrinfo(address: str, family: int, port: int):
        sockaddr = (address, port) if family == socket.AF_INET else (address, port, 0, 0)
        return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)

    def _network(self):
        self.assertIsNotNone(
            NETWORK,
            "The connection-time extension network policy module must be implemented.",
        )
        return NETWORK

    def test_dns_rejects_a_mixed_public_and_private_answer_set(self) -> None:
        network = self._network()

        def resolver(host, port, *, type):
            return [
                self._addrinfo("8.8.8.8", socket.AF_INET, port),
                self._addrinfo("127.0.0.1", socket.AF_INET, port),
            ]

        with self.assertRaises(network.ExtensionNetworkError):
            network.resolve_public_addresses(
                "extensions.example.org", 443, resolver=resolver
            )

    def test_dns_returns_only_numeric_public_addresses(self) -> None:
        network = self._network()

        def resolver(host, port, *, type):
            return [
                self._addrinfo("8.8.8.8", socket.AF_INET, port),
                self._addrinfo("2001:4860:4860::8888", socket.AF_INET6, port),
            ]

        addresses = network.resolve_public_addresses(
            "extensions.example.org", 443, resolver=resolver
        )
        self.assertEqual(
            addresses,
            (
                (socket.AF_INET, "8.8.8.8"),
                (socket.AF_INET6, "2001:4860:4860::8888"),
            ),
        )

    def test_connection_dials_the_validated_numeric_ip_without_a_second_lookup(self) -> None:
        network = self._network()
        calls = []
        marker = object()

        def resolver(host, port, *, type):
            calls.append(("resolve", host))
            return [self._addrinfo("8.8.8.8", socket.AF_INET, port)]

        def connector(address, *, timeout):
            calls.append(("connect", address))
            return marker

        result = network.connect_public_host(
            "extensions.example.org", 443,
            resolver=resolver, connector=connector,
        )

        self.assertIs(result, marker)
        self.assertEqual(calls, [
            ("resolve", "extensions.example.org"),
            ("connect", ("8.8.8.8", 443)),
        ])

    def test_each_new_connection_rechecks_dns_and_rejects_rebinding(self) -> None:
        network = self._network()
        resolutions = iter([
            [self._addrinfo("8.8.8.8", socket.AF_INET, 443)],
            [self._addrinfo("127.0.0.1", socket.AF_INET, 443)],
        ])
        connects = []

        def resolver(host, port, *, type):
            return next(resolutions)

        def connector(address, *, timeout):
            connects.append(address)
            return object()

        network.connect_public_host(
            "extensions.example.org", 443,
            resolver=resolver, connector=connector,
        )
        with self.assertRaises(network.ExtensionNetworkError):
            network.connect_public_host(
                "extensions.example.org", 443,
                resolver=resolver, connector=connector,
            )
        self.assertEqual(connects, [("8.8.8.8", 443)])

    def test_proxy_only_accepts_origins_from_the_host_trust_set(self) -> None:
        network = self._network()
        proxy = network.ExtensionNetworkProxy([
            "https://extensions.example.org/extension.js",
            "http://legacy.example.org:8080/extension.js",
        ])

        self.assertTrue(
            proxy.is_allowed_origin("https", "extensions.example.org", 443)
        )
        self.assertFalse(
            proxy.is_allowed_origin("https", "other.example.org", 443)
        )
        self.assertTrue(
            proxy.is_allowed_origin("http", "legacy.example.org", 8080)
        )
        self.assertFalse(
            proxy.is_allowed_origin("http", "legacy.example.org", 80)
        )

    def test_proxy_is_loopback_bound_and_uses_per_instance_credentials(self) -> None:
        network = self._network()
        with network.ExtensionNetworkProxy([
            "https://extensions.example.org/extension.js"
        ]) as first:
            self.assertTrue(first["server"].startswith("http://127.0.0.1:"))
            self.assertTrue(first["username"])
            self.assertTrue(first["password"])
            with network.ExtensionNetworkProxy([
                "https://extensions.example.org/extension.js"
            ]) as second:
                self.assertNotEqual(
                    (first["username"], first["password"]),
                    (second["username"], second["password"]),
                )

    def test_screenshot_browser_uses_the_authenticated_proxy(self) -> None:
        import importlib.util
        from pathlib import Path
        import sys

        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "scratch_mcp_extension_proxy_source_test", root / "Scratch MCP.py"
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        legacy = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = legacy
        spec.loader.exec_module(legacy)

        source = legacy._NODE_SIDECAR_JS
        self.assertIn("params.networkProxy", source)
        self.assertIn("username: params.networkProxy.username", source)
        self.assertIn("password: params.networkProxy.password", source)
        self.assertIn("allowedExtensionUrls.has(new URL(url).href)", source)
        self.assertIn("return route.abort()", source)


if __name__ == "__main__":
    unittest.main()
