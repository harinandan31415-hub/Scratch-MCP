from __future__ import annotations

import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Scratch MCP.py"
SPEC = importlib.util.spec_from_file_location("scratch_mcp_extension_network_guard_under_test", SOURCE)
assert SPEC is not None and SPEC.loader is not None
LEGACY = importlib.util.module_from_spec(SPEC)
import sys
sys.modules[SPEC.name] = LEGACY
SPEC.loader.exec_module(LEGACY)


class ExtensionNetworkGuardTests(unittest.TestCase):
    def test_screenshot_network_guard_is_context_wide_and_blocks_redirects(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("await context.route('**/*'", source)
        self.assertIn("serviceWorkers: 'block'", source)
        self.assertIn("fetchPinnedExtensionResponse", source)
        self.assertIn("statusCode >= 300 && statusCode < 400", source)
        self.assertIn("route.abort()", source)

    def test_screenshot_guard_uses_pinned_address_and_original_tls_hostname(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("allowedExtensionHosts", source)
        self.assertIn("hostname: pinnedAddress", source)
        self.assertIn("servername: parsed.hostname", source)
        self.assertIn("checkServerIdentity", source)

    def test_screenshot_guard_rejects_unlisted_urls_and_non_get_requests(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("allowedExtensionUrls.has(parsed.href)", source)
        self.assertIn("request.method() !== 'GET'", source)
        self.assertIn("return route.abort()", source)

    def test_persistent_node_vm_allows_only_verified_builtin_extension_ids(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("function installNodeExtensionLoadPolicy(instance)", source)
        self.assertIn("manager.loadExtensionIdSync.bind(manager)", source)
        self.assertIn("manager.isExtensionLoaded.bind(manager)", source)
        self.assertIn("manager.loadExtensionURL = async (identifier)", source)
        self.assertIn("!/^[A-Za-z][A-Za-z0-9]*$/.test(identifier)", source)
        guard = source[source.index("function installNodeExtensionLoadPolicy(instance)"):]
        self.assertNotIn("origLoad", guard)
        self.assertNotIn("return origLoad", guard)
        self.assertIn("connection-pinned worker-script bridge", guard)

    def test_node_vm_extension_plan_has_no_effect_without_custom_urls(self) -> None:
        self.assertEqual(LEGACY._node_vm_extension_load_plan({"extensionURLs": {}}), [])
        self.assertEqual(LEGACY._node_vm_extension_load_plan({"extensionURLs": None}), [])

    def test_node_vm_extension_plan_requires_explicit_remote_intent(self) -> None:
        project = {"extensionURLs": {"custom": "https://extensions.example.org/ext.js"}}
        with self.assertRaisesRegex(PermissionError, "allow_remote_extensions=true"):
            LEGACY._node_vm_extension_load_plan(project)

    def test_node_vm_extension_plan_requires_all_urls_to_be_host_trusted(self) -> None:
        project = {
            "extensionURLs": {
                "trusted": "https://extensions.example.org/ext.js",
                "untrusted": "https://untrusted.example.net/ext.js",
            }
        }
        with patch.object(
            LEGACY, "_validate_extension_url", side_effect=lambda value: value
        ), patch.object(
            LEGACY, "_configured_trusted_extension_urls",
            return_value=frozenset({"https://extensions.example.org/ext.js"}),
        ):
            with self.assertRaisesRegex(PermissionError, "not both host-trusted"):
                LEGACY._node_vm_extension_load_plan(project, enable_remote=True)

    def test_node_vm_extension_plan_intersects_host_trust_with_requested_urls(self) -> None:
        first = "https://extensions.example.org/one.js"
        second = "https://extensions.example.org/two.js"
        project = {"extensionURLs": {"one": first, "two": second}}
        with patch.object(
            LEGACY, "_validate_extension_url", side_effect=lambda value: value
        ), patch.object(
            LEGACY, "_configured_trusted_extension_urls",
            return_value=frozenset({first, second}),
        ), patch.object(
            LEGACY, "_require_trusted_extension_url", side_effect=lambda value: value
        ):
            with self.assertRaisesRegex(PermissionError, "not both host-trusted"):
                LEGACY._node_vm_extension_load_plan(
                    project, requested_urls=[first], enable_remote=True
                )

    def test_node_vm_extension_plan_returns_exact_host_trusted_urls(self) -> None:
        url = "https://extensions.example.org/ext.js"
        project = {"extensionURLs": {"custom": url}}
        with patch.object(
            LEGACY, "_validate_extension_url", side_effect=lambda value: value
        ), patch.object(
            LEGACY, "_configured_trusted_extension_urls", return_value=frozenset({url})
        ):
            self.assertEqual(
                LEGACY._node_vm_extension_load_plan(project, enable_remote=True),
                [url],
            )

    def test_node_vm_extension_plan_rejects_non_http_urls(self) -> None:
        project = {"extensionURLs": {"custom": "data:text/javascript,alert(1)"}}
        with patch.object(
            LEGACY, "_validate_extension_url", side_effect=lambda value: value
        ):
            with self.assertRaisesRegex(PermissionError, "HTTP"):
                LEGACY._node_vm_extension_load_plan(project, enable_remote=True)

    def test_node_vm_extension_plan_rejects_malformed_url_mapping(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be an object"):
            LEGACY._node_vm_extension_load_plan({"extensionURLs": ["https://example.org/ext.js"]})
        with self.assertRaisesRegex(PermissionError, "must be text"):
            LEGACY._node_vm_extension_load_plan(
                {"extensionURLs": {"custom": 42}}, enable_remote=True
            )

    def test_screenshot_disables_non_http_network_transports(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("typeof context.routeWebSocket !== 'function'", source)
        self.assertIn("context.routeWebSocket('**/*'", source)
        self.assertIn("webSocketRoute.close({", source)
        self.assertIn("serviceWorkers: 'block'", source)
        self.assertIn("context.addInitScript", source)
        self.assertIn("'RTCPeerConnection'", source)
        self.assertIn("'WebTransport'", source)


    def test_worker_bootstrap_installs_network_guards_before_loading_worker_script(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("function installNetworkEgressGuards", source)
        self.assertIn("installWorkerGuard('Worker')", source)
        self.assertIn("scope.SharedWorker", source)
        self.assertIn("value: blockedNetworkTransport", source)
        self.assertIn("new scope.Blob", source)
        self.assertIn("importScripts(", source)
        self.assertIn("import(", source)
        self.assertIn("guardSource", source)
        self.assertIn("const workerBootstrap", source)


    def test_worker_bootstrap_does_not_inject_messages_into_extension_protocol(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertNotIn("self.postMessage({__scratchMcpEgressGuardReady", source)
        self.assertIn("URL.revokeObjectURL(location.href)", source)
        self.assertIn("importScripts(' + JSON.stringify(resolvedUrl) + ');", source)
        self.assertIn("import(' + JSON.stringify(resolvedUrl) + ').finally", source)

    def test_classic_worker_relative_imports_resolve_against_original_script_url(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("const originalImportScripts = self.importScripts.bind(self)", source)
        self.assertIn("new URL(url, ' +", source)
        self.assertIn("JSON.stringify(resolvedUrl) + ').href));", source)
        self.assertIn("self.importScripts = (...urls)", source)

    def test_worker_bootstrap_blocks_native_network_transports_recursively(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        for name in (
            "'RTCPeerConnection'",
            "'webkitRTCPeerConnection'",
            "'mozRTCPeerConnection'",
            "'WebTransport'",
            "'WebSocket'",
            "'EventSource'",
        ):
            with self.subTest(name=name):
                self.assertIn(name, source)
        self.assertIn("scope.Object.defineProperty(scope, name", source)
        self.assertIn("Object.prototype.hasOwnProperty.call", source)

    def test_blocked_network_constructors_cannot_be_recovered_from_prototype(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("Object.prototype.hasOwnProperty.call(prototype, 'constructor')", source)
        self.assertIn("scope.Object.defineProperty(prototype, 'constructor'", source)
        self.assertIn("scope.Object.defineProperty(scope, 'Worker'", source)
        self.assertIn("scope.Object.defineProperty(scope.Worker.prototype, 'constructor'", source)
        self.assertIn("const sharedWorkerPrototype = scope.SharedWorker.prototype", source)
        self.assertIn("scope.Object.defineProperty(sharedWorkerPrototype, 'constructor'", source)
        self.assertIn("scope.Object.defineProperty(scope, 'SharedWorker'", source)

    def test_global_worker_constructor_cannot_be_reassigned_after_guard_install(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("scope.Object.defineProperty(scope, 'Worker'", source)
        self.assertIn("configurable: false", source)
        self.assertIn("writable: false", source)


if __name__ == "__main__":
    unittest.main()
