from __future__ import annotations

import importlib.util
import unittest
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

    def test_persistent_node_vm_refuses_unpinned_remote_extensions(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("no connection-pinned fetch transport", source)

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
        self.assertIn("'new URL(url, ' +", source)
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
