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

    def test_persistent_node_vm_allows_only_builtins_and_exact_pinned_scratch_urls(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("function installNodeExtensionLoadPolicy(instance, engine, workerPolicy)", source)
        self.assertIn("manager.loadExtensionIdSync.bind(manager)", source)
        self.assertIn("manager.isExtensionLoaded.bind(manager)", source)
        self.assertIn("manager.loadExtensionURL = async (identifier)", source)
        self.assertIn("workerPolicy.allowedUrls.has(parsed.href)", source)
        self.assertIn("engine !== 'turbowarp'", source)
        guard_start = source.index("function installNodeExtensionLoadPolicy(instance, engine, workerPolicy)")
        guard_end = source.index("function snapshot(what)", guard_start)
        guard = source[guard_start:guard_end]
        self.assertIn("return loadExtensionURL(identifier)", guard)
        self.assertIn("bundled built-in extension", guard)
        self.assertNotIn("connection-pinned worker-script bridge is required", guard)

    def test_scratch_vm_bridge_uses_only_the_pinned_node_worker_bundle(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        bridge_start = source.index("function installScratchVmExtensionWorkerBridge")
        bridge_end = source.index("function loadVM(engine", bridge_start)
        bridge = source[bridge_start:bridge_end]
        self.assertIn("workerScript !== './extension-worker.js'", bridge)
        self.assertIn("resolveScratchVmExtensionWorkerBundle()", bridge)
        self.assertIn("new NodeWorker(", bridge)
        self.assertIn("resourceLimits:", bridge)
        self.assertIn("allowedExtensionUrls", bridge)

        resolver_start = source.index("function resolveScratchVmExtensionWorkerBundle")
        resolver_end = source.index("function fetchPinnedScratchExtensionScript", resolver_start)
        resolver = source[resolver_start:resolver_end]
        self.assertIn("require.resolve('scratch-vm')", resolver)
        self.assertIn("extension-worker.js", resolver)
        self.assertIn("allocateWorker", resolver)
        self.assertIn("onWorkerInit", resolver)
        self.assertIn("importScripts", resolver)

    def test_persistent_scratch_transport_is_get_only_pinned_and_rejects_redirects(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        start = source.index("function fetchPinnedScratchExtensionScript")
        end = source.index("function scratchVmExtensionWorkerMain", start)
        transport = source[start:end]
        for expected in (
            "hostname: pinnedAddress",
            "Host: parsed.host",
            "method: 'GET'",
            "tls.checkServerIdentity(originalHostname, certificate)",
            "statusCode >= 300 && statusCode < 400",
            "statusCode !== 200",
            "content-encoding",
            "SCRATCH_VM_EXTENSION_SCRIPT_LIMIT",
            "request.on('timeout'",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, transport)

    def test_custom_extension_code_runs_without_node_capabilities(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        start = source.index("function scratchVmExtensionWorkerMain")
        end = source.index("function installScratchVmExtensionWorkerBridge", start)
        worker = source[start:end]
        self.assertIn("vm.createContext(Object.create(null)", worker)
        self.assertIn("codeGeneration: {strings: false, wasm: false}", worker)
        self.assertIn("globalThis.__scratchMcpRegisterNative", worker)
        self.assertIn("delete sandboxContext.__scratchMcpRegisterNative", worker)
        setup_start = worker.index("const setupSource = [")
        setup_end = worker.index("].join(", setup_start)
        self.assertGreater(setup_end, setup_start)
        setup = worker[setup_start:setup_end]
        self.assertNotIn("process", setup)
        self.assertNotIn("require", setup)
        self.assertNotIn("fetch", setup)
        self.assertIn("scratch.extensions", setup)
        self.assertIn("setTimeout", setup)


    def test_failed_node_vm_project_load_retires_partial_extension_workers(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        load_start = source.index("case 'load': {", source.index("async function handle(method"))
        load_end = source.index("case 'greenFlag':", load_start)
        load_handler = source[load_start:load_end]
        self.assertIn("catch (loadError)", load_handler)
        self.assertIn("if (typeof vm.stopAll === 'function') vm.stopAll();", load_handler)
        self.assertIn("if (typeof vm.quit === 'function') vm.quit();", load_handler)
        self.assertIn("vm = null;", load_handler)
        self.assertIn("loadedPath = null;", load_handler)
        self.assertIn("await terminateScratchVmExtensionWorkers();", load_handler)
        self.assertLess(
            load_handler.index("vm = null;"),
            load_handler.index("await terminateScratchVmExtensionWorkers();", load_handler.index("catch (loadError)")),
        )

    def test_reloading_node_vm_terminates_previous_scratch_extension_workers(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        self.assertIn("const scratchVmExtensionWorkers = new Set()", source)
        self.assertIn("scratchVmExtensionWorkers.add(this)", source)
        self.assertIn("scratchVmExtensionWorkers.delete(this)", source)
        self.assertIn("await terminateScratchVmExtensionWorkers();", source)
        self.assertIn("this._thread.terminate().finally(() => this._release())", source)
        load_start = source.index("case 'load': {", source.index("async function handle(method"))
        load_end = source.index("case 'greenFlag':", load_start)
        load_handler = source[load_start:load_end]
        self.assertLess(
            load_handler.index("await terminateScratchVmExtensionWorkers();"),
            load_handler.index("vm = loadVM(engine, extensionPolicy);"),
        )
        self.assertIn("if (typeof vm.quit === 'function') vm.quit();", load_handler)

    def test_persistent_scratch_extension_bridge_remains_host_gated_until_ci_validation(self) -> None:
        python_source = SOURCE.read_text(encoding="utf-8")
        vm_load_start = python_source.index("    def vm_load(")
        vm_load_end = python_source.index("\n    @mcp.tool()", vm_load_start)
        vm_load = python_source[vm_load_start:vm_load_end]
        gate = vm_load.index('SCRATCH_MCP_ENABLE_PINNED_SCRATCH_VM_EXTENSION_WORKER')
        dns_pin = vm_load.index("_resolve_extension_host_addresses(trusted_urls)")
        sidecar_send = vm_load.index('NODE_SIDECAR.call("load"')
        self.assertLess(gate, dns_pin)
        self.assertLess(gate, sidecar_send)
        self.assertIn("until the pinned worker integration tests pass on the current head", vm_load)

    def test_penguinmod_custom_extensions_remain_disabled_in_node_vm(self) -> None:
        source = LEGACY._NODE_SIDECAR_JS
        load_start = source.index("function loadVM(engine, extensionPolicy")
        load_end = source.index("function installNodeExtensionLoadPolicy", load_start)
        load_code = source[load_start:load_end]
        self.assertIn("engine === 'penguinmod' && requestedUrls.length", load_code)
        self.assertIn("separate bridge", load_code)
        python_source = SOURCE.read_text(encoding="utf-8")
        vm_load = python_source[python_source.index("    def vm_load("):]
        self.assertIn('if trusted_urls and use_engine == "penguinmod":', vm_load)
        self.assertIn("_resolve_extension_host_addresses(trusted_urls)", vm_load)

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
