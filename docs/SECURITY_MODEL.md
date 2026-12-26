# Security Model

Scratch MCP processes untrusted project files and may invoke third-party runtimes. Security controls must be enforced below the MCP tool layer so alternate tools and transaction helpers cannot bypass them.

## Default-deny principles

- Only explicitly configured workspace roots are accessible.
- Read, write, output, and runtime directories have distinct policies.
- Network access is disabled unless a specific feature has a narrowly scoped policy.
- Custom extensions and arbitrary project code are not trusted by default.
- External processes use fixed executable/argument structures, deadlines, bounded I/O, and restricted environments.
- A model-supplied field such as approved_by_user=true is not proof of approval.

## Filesystem policy

- Resolve paths and symlinks, then verify containment against configured roots.
- Apply the same policy to source paths, output paths, temporary files, backups, checkpoints, notes, and sidecar files. Derived sibling paths (including notes files and backup directories) must be resolved and authorized too; an in-workspace symlink must not make an external target writable or readable. Project-notes reads now consume the authorized-input stream and writes use the atomic-output stream. Strict-workspace tests reproduce and block a post-authorization notes-file symlink swap and a parent-directory swap during notes publication.
- Reject device files, pipes, sockets, unexpected directories, and dangerous path forms when a regular file is expected.
- Folder-based project enumeration must accept filename-only glob patterns, never descend through symlinked directories or Windows junctions, and authorize each matched file beneath the selected root before returning or inspecting it. The shared legacy scanner applies these rules to batch diff and both similarity paths.
- Checkpoint listing skips symbolic links and Windows reparse-point entries. Each remaining candidate is resolved and authorized as a regular file that remains beneath the canonical backup directory before it can be listed, restored, or pruned. The Python 3.11 fallback checks lstat metadata for FILE_ATTRIBUTE_REPARSE_POINT and has a synthetic metadata regression test.
- External process working directories must be explicit. sb2gs decompilation uses the canonical authorized source project's parent; goboscript build uses its authorized project directory. npm and Node sidecar processes use the retained runtime-root cwd where supported; POSIX passes an inherited directory descriptor through `/proc/self/fd`, while Windows keeps the complete ancestor handle chain open through process creation. Unsupported non-strict platforms use the documented pathname fallback.
- Use atomic temporary files in the destination directory; validate destination policy before creating directories. User-facing `.sprite3`, project-report, stage-SVG, extracted-asset, and generated-WAV exports now use the shared atomic-output stream; `.sprite3` archives are CRC-checked before publication.
- Read imported `.sprite3` archives and costume/sound/font source files through authorized open handles rather than reopening their paths after authorization. Project fingerprinting and the metadata-only cached project reader also hash/parse from authorized open streams; cache metadata comes from fstat on the opened handle. Transaction begin copies source bytes from the authorized stream into an exclusive staging file. POSIX uses descriptor-relative no-follow operations; Windows uses native handle-relative opens.
- On Windows, normal input/output helpers open each path component relative to a retained directory handle with `FILE_OPEN_REPARSE_POINT`, then inspect the opened handle's metadata and reject reparse points, devices, and unexpected object types. Retained directory handles deny delete-sharing, preventing an in-use workspace directory from being moved or renamed during the operation. The dedicated `unlink_file_in_directory()` helper intentionally permits a final file reparse entry, opens that entry itself (not its target), validates it as a non-directory file object, and marks the opened handle for deletion.
- Windows atomic outputs create a temporary file relative to the retained destination-directory handle, publish through `NtSetInformationFile` with `FileRenameInformation` relative to that handle, and clean failures through the file handle. Exclusive outputs use handle-relative `FILE_CREATE` and handle-based cleanup. Strict workspace mode fails closed if the native Windows APIs are unavailable.
- `unlink_file_in_directory()` removes one child relative to a retained parent: POSIX uses a directory descriptor and unlinkat semantics; Windows uses a retained parent handle and handle-based deletion of the opened entry. Recursive transaction-directory cleanup is a separate operation implemented by `remove_tree_in_directory()`. Transactions create the private staging directory relative to a retained `DirectoryAnchor` and keep that anchor in the session. On POSIX, cleanup delegates to `shutil.rmtree(child, dir_fd=parent_fd)` only when `shutil.rmtree.avoids_symlink_attacks` confirms CPython's fd-based implementation; otherwise it fails closed. On Windows, the helper enumerates a retained directory handle using `NtQueryDirectoryFile`, opens each child relative to its parent with `FILE_OPEN_REPARSE_POINT`, inspects the opened handle, deletes reparse entries themselves without traversing them, and recurses only into ordinary directories. The root transaction directory is marked for deletion by its opened handle. The retained Windows parent handle denies delete-sharing while cleanup runs. A POSIX directory descriptor remains attached to the original parent directory if the parent pathname is renamed or replaced, so cleanup operates under that original directory object rather than a replacement at the old path; it does not prevent that parent from being renamed. Platforms without either safe backend fail closed rather than using pathname recursion. `path_policy_status()` discloses the active filesystem I/O backend. These guarantees apply only to operations routed through the shared helpers and do not amount to application-wide TOCTOU protection.
- Avoid accidental overwrite; require a deliberate overwrite policy.
- Protect runtime/package directories from project-controlled writes. An explicit runtime root is authorized through the configured path policy before creation; the default app-data root is treated as host-managed. On supported POSIX systems, `open_directory_anchor(create=True)` walks from the filesystem root using descriptor-relative `O_NOFOLLOW` directory opens, creates missing components relative to the opened parent, and uses mode 0700 for newly created components. On Windows, native relative opens create components without following reparse points; the retained anchor holds the entire ancestor chain and denies delete-sharing while in use. Python-generated sidecar.js and package.json are atomically published relative to that same root anchor. npm lockfile generation and `npm ci` now run in one random private staging directory created relative to the retained runtime-root anchor. Existing lockfiles are opened no-follow through the root anchor and copied to staging; missing lockfiles are generated in staging, opened no-follow, and atomically published to the root. `npm ci` reads the staged lockfile and creates the complete `node_modules` tree in staging rather than touching the live runtime root. After successful installation, the old runtime `node_modules` is removed relative to the retained root anchor and the staged directory is published with `rename_directory_in_directory()`: POSIX uses descriptor-relative rename and verifies the destination device/inode against the opened staging directory; Windows renames the opened source directory handle relative to the retained destination handle. A raced symlink/reparse entry at the live destination causes cleanup to fail closed rather than traverse it. npm/Node subprocess cwd remains directory-anchored: POSIX uses `/proc/self/fd/<fd>` with the fd inherited via `pass_fds`; Windows retains the ancestor handle chain through process creation. Node sidecar startup uses the same cwd and relative `sidecar.js` entry. If no safe cwd mechanism is available, strict mode fails closed; legacy/warn modes retain a documented pathname compatibility fallback. This is not an OS sandbox: npm package lifecycle scripts still execute under the server's identity, and another process with the same identity may have access to the private staging tree or other writable paths. Stronger containment requires a restricted process identity or OS-level sandbox. Unsupported non-strict fallbacks remain weaker by design; these guarantees are operation-specific and do not amount to application-wide TOCTOU protection.
- For archive reads and writes, do not resolve a path and later reopen/replace it by name. On supported POSIX systems, use `open_authorized_file()` to walk directories with `dir_fd` and `O_NOFOLLOW`; parse ZIPs from the returned open handle. Use `atomic_output_file()` to create a temporary file under the opened destination directory, verify it, then publish with a directory-relative rename. Use `exclusive_output_file()` for unique backups and never fall back to path-based cleanup after a descriptor-relative creation. On Windows, these shared helpers use retained directory handles and relative NT opens; atomic publication uses `NtSetInformationFile` with a relative parent handle, while failed output cleanup stays handle-based.
- Project backups must copy from the authorized source handle and compare SHA-256 hashes of the source before/after copying and the actual backup handle.
- The best-effort fallback used on platforms without POSIX descriptor-relative or native Windows handle-relative support reauthorizes and compares open-file identity, but does not fully eliminate races involving swapped ancestor directories. Do not treat it as equivalent to either native backend.
- Re-check authorization immediately before commit.

## Archive and parser limits

Define independent limits for compressed bytes, total decompressed bytes, individual members, entry count, project JSON, asset bytes, compression ratio, targets, blocks, comments, and recursion/depth where relevant. Enforce limits before allocating full member contents. Reject duplicate canonical names and suspicious path forms. Validate CRCs and expected archive structure. Apply the same parser policy to SB3, PMP, and sprite3 inputs.

## Network and extensions

- No remote extension loads by default.
- Custom extension registration requires an explicit request plus exact host-owned trust configured through SCRATCH_MCP_TRUSTED_EXTENSION_URLS, a JSON array of public HTTP(S) URLs. Empty configuration trusts nothing; malformed configuration fails closed; inline data URLs cannot be trusted.
- Model-provided approved_by_user and allow_unsandboxed fields are not trust grants. allow_unsandboxed expresses that the custom extension operation was requested; the host policy makes the authorization decision.
- HTTPS is required by default. HTTP additionally requires SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP=true and an exact host-policy entry.
- Parse and validate URLs; reject credentials, local/internal hosts, non-global literal IPs, malformed host forms, controls, and unsafe schemes.
- For vm_screenshot, the host resolves each unique trusted HTTP(S) hostname once and rejects the full DNS answer set if any answer is not globally routable. The screenshot sidecar dials the pinned numeric address directly while preserving the original Host header, TLS SNI, and certificate identity check.
- The screenshot Playwright BrowserContext intercepts HTTP(S) requests, fulfils only exact host-trusted GET URLs, and rejects 3xx responses rather than following redirects. Service workers are blocked, WebSockets are closed, and WebRTC/WebTransport/EventSource constructors are disabled in page and dedicated-worker contexts; global and prototype constructor paths are sealed. Dedicated Worker scripts run through a recursive Blob bootstrap that rebases classic importScripts relative URLs to the original worker script URL. SharedWorker is blocked. Older Playwright without WebSocket routing fails closed.
- The persistent Node VM rejects remote HTTP(S) extension loads because it does not have a connection-pinned fetch transport. Do not interpret the host trust list as permission to load remote extensions through vm_load.
- The worker bootstrap still presents self.location.href as the temporary Blob URL; classic importScripts base paths are rebased, but runtime code that inspects its own location may observe a different URL. No live runtime/editor conformance test has been performed.
- These controls are scoped to vm_screenshot. They are not a process-wide egress firewall, OS network sandbox, or proof that every worker/engine-specific or sidecar network path is covered. DNS and Node routing tests use mocked resolver results and source-contract assertions. Record extension IDs, URLs, trust state, and the approval decision in the operation report.

## Process and runtime isolation

- Pin third-party dependencies and use lockfiles.
- Prefer non-root execution and OS-level sandboxing for real VMs and packagers.
- Apply CPU, memory, wall-clock, output, and file-access budgets.
- Use private temporary directories and clean them on success, failure, timeout, and cancellation. Transaction-begin source staging uses an authorized input stream and exclusive destination creation. Batch snapshots copy from an authorized staged-project handle into an exclusive file; failed batches restore from an authorized snapshot stream through atomic publication anchored to the private transaction directory. Snapshot files are deleted through `unlink_file_in_directory()`; the transaction directory is recursively removed with `remove_tree_in_directory()` through the retained parent anchor. Rollback cleanup failures leave the session registered; expired-session pruning logs and retains failures for retry; a cleanup error after a successful save is reported separately from the committed status. If initialization itself fails and cleanup also fails, the original error is preserved with the cleanup failure attached and logged.
- Continuously drain subprocess output; cap retained logs; validate response IDs and sizes.
- Do not expose internal sidecar control methods to untrusted clients.
- Keep process-wide VM objects only as CLI/self-test fallbacks. Server requests must bind an owner/project RuntimeSession; each session owns its NodeSidecarClient and active engine value. Do not add model-visible owner/session parameters to the frozen v4 tool signatures; SDK Context is injected by the server framework.

## HTTP and client isolation

- Stdio is the simplest local mode.
- HTTP binds to loopback by default.
- Non-loopback binding requires authentication, origin checks, and explicit configuration.
- Isolate client workspaces, transactions, runtime sessions, and logs.
- Derive stateful operation ownership from the MCP SDK's verified OAuth identity for HTTP; do not use caller-supplied client ID headers or _meta as identity. Stdio uses a process-local scope. Anonymous/stateless HTTP requests without a verified token fail closed for transactions and VM state. The standalone server does not configure an OAuth verifier itself; the host must supply verified auth context.
- Project-edit transaction IDs are bound to their creating owner. VM runtime sessions are keyed by owner_scope and canonical_project_path and each owns an independent built-in VM, Node sidecar, engine selection, and session lock. ContextVar-backed compatibility proxies route legacy VM code to the session bound to the current SDK-injected request context.
- Pathless VM controls resolve only the current owner's active project. The active pointer changes only after the load/tool body succeeds; failed loads do not replace the prior active project. Session pruning/eviction acquires the session lock before disposing a sidecar, and server shutdown closes all remaining sessions.
- The frozen v4 tool surface has no explicit runtime-session selector, so one project is active per owner at a time. This is owner/project isolation within one server process, not an OS sandbox; sidecar processes still run under the server's OS identity. Current CI proves unit/regression owner routing, not isolation across two live transport connections.
- Apply request-size and rate limits.
- Never assume a process-global VM or transaction ID is safe to share between clients.

## Edit safety and recovery

- Default to preview before committing broad or destructive changes.
- Use transactions, optimistic concurrency, per-project locks, unique backups, and verified restore. Project-edit fingerprint verification and atomic replacement share one canonical-path lock; automatic and manual backup copies are created exclusively and SHA-256 verified before use.
- Keep original project bytes until the replacement has been written and verified.
- Preserve unknown project fields and archive members.
- Record a concise audit trail: project fingerprint, operation list, validation outcome, tests, backup, and commit result.
- Make rollback idempotent and clean abandoned sessions safely.

## Security test cases

At minimum test path traversal, symlink escape, overwrite denial, malformed ZIPs, ZIP bombs, duplicate names, oversized JSON/assets, malicious extension schemes, unsafe redirects, private-network access, blocked remote screenshot resources, hung child processes, noisy stderr, oversized sidecar responses, client cross-access, transaction races, and interrupted commits.


## Initial implementation status

The v5 source contains an independently tested PathPolicy primitive in
src/scratch_mcp/security/paths.py. It canonicalizes configured workspace
roots, resolves existing symlinks before checking containment, supports
separate file/directory expectations, and rejects special filesystem objects.

This is an additive foundation, not yet global enforcement: the v4
ensure_file_path helper remains unchanged for compatibility. The path policy
has legacy, warn, and strict modes; strict mode requires configured roots and
fails closed when the required platform I/O backend is unavailable. On
supported POSIX systems, shared input/output helpers use descriptor-relative
no-follow operations. On Windows, they use native handle-relative directory
traversal, opened-handle reparse-point checks, non-delete-sharing retained
directory handles, atomic relative rename, and handle-based cleanup. A
windows-latest CI job runs the native Windows regression tests. These
guarantees apply to the shared helpers, not every legacy direct filesystem
operation. Project-notes reads and writes now use the shared authorized-input
and atomic-output streams; runtime-managed setup files and other remaining
path-based operations still need audit. Other platforms without either native
backend retain a best-effort identity-check fallback.



## Workspace path policy configuration

The compatibility resolver `ensure_file_path()` now delegates to the centralized
v5 policy when the source package is present. Existing projects remain
backward-compatible by default:

- `SCRATCH_MCP_PATH_MODE=legacy` (default): preserve v4 unrestricted path resolution.
- `SCRATCH_MCP_PATH_MODE=warn`: check configured roots, warn on escapes, and allow them during migration.
- `SCRATCH_MCP_PATH_MODE=strict`: fail closed unless one or more roots are configured and every path is contained.

Set `SCRATCH_MCP_WORKSPACE_ROOTS` to a path-separated list of existing directories.
On Windows, separate roots with `;`; on Linux/macOS, use `:`. Relative project
paths resolve beneath the first configured root. Absolute paths are permitted
only when they resolve inside one of the configured roots.

The effective mode and canonical roots are reported by `server_status` under
`path_security`. A bare legacy script without the v5 package refuses strict
mode rather than silently bypassing the policy. The generated single-file
distribution must bundle the security modules before strict mode is advertised
as supported there.

## ZIP archive policy

All ZIP loaders now validate the central directory before reading payloads:
member names, traversal and absolute paths, backslashes, duplicate/case-colliding
names, symlinks/special files, encrypted entries, supported compression,
entry-count limits, per-member size, total expansion size, and extreme
compression ratios. `project.json` and `sprite.json` use the existing JSON
size limit. Unknown but safe editor-specific archive members are retained.
No archive extraction to the filesystem is performed.

This archive validation policy is used by `ProjectStore.load`, `.sprite3` import,
and the metadata-only cached project reader. The cached reader's pathname-based
open is still part of the direct input-path audit; archive validation does not
by itself make that open race-free. Output archive member names are checked
before writing. ZIP CRC verification still occurs when members are read and
when generated archives are written.

## Node sidecar process and dependency policy

Sidecar installs require exact semantic-version pins for registry packages
through the existing `SCRATCH_MCP_*_VERSION` environment variables. The
official PenguinMod VM fork is pinned separately with
`SCRATCH_MCP_PENGUINMOD_VM_GIT_REF`, which must be a full 40-character Git
commit SHA. Its source package identifies itself as `scratch-vm`; Scratch MCP
installs it under the `penguinmod-vm` dependency key so the upstream Scratch
VM and PenguinMod fork can be resolved side by side. When PenguinMod is
enabled, Scratch MCP also installs a pinned `linkedom` package and initializes
its `DOMParser`, `window`, `document`, and a non-routable placeholder
`location` on the Node global before loading the fork; pre-existing globals
are preserved. This is a focused DOM compatibility shim, not a full browser
environment or a browser security boundary. When no lockfile exists, setup
generates one from those exact pins without running install scripts, then runs
`npm ci`;
subsequent installs use the lockfile. Unpinned `latest` installs are refused
when `install=true`.

The persistent Node bridge has a bounded response timeout, validates response
IDs, drains stdout on a dedicated reader thread, redirects stderr to a bounded-
read diagnostic file rather than an unread pipe, and terminates/kills the
process during timeout recovery or shutdown. npm and goboscript subprocesses
use argument arrays (never a shell), explicit timeouts, and closed file
descriptors. `npm ci` receives `--ignore-scripts` by default, so dependency
package.json lifecycle hooks are not executed during installation. The server
host may explicitly opt in by setting
`SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1` before launching the server; this
is read from the server process environment, not an MCP tool argument.
`vm_setup_sidecar` reports the selected policy in its result. Lockfile
generation always uses `--ignore-scripts`. With scripts disabled, packages
that require an install-time build or download hook may remain incomplete.
When the host opts in without
`SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX=bubblewrap`, lifecycle scripts still run
with the server's OS identity; staging and directory-handle publication do not
sandbox them from other paths writable by that identity.

On Linux, the host may additionally set
`SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX=bubblewrap`. Both this setting and the
existing `SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1` opt-in are required.
In this mode, `npm ci` still runs on the host but always receives
`--ignore-scripts`; registry downloads and package extraction happen before
third-party hooks are executed. After staging is complete, Scratch MCP invokes
`npm rebuild --offline --no-audit --no-fund` inside bubblewrap. npm documents
the rebuild hook sequence as `preinstall`, `install`, `postinstall`, and
`prepare`; this is not identical to the full `npm ci` lifecycle event
sequence, so packages that depend on other `ci`-specific lifecycle phases
may behave differently.

The bubblewrap process gets a fresh mount root; read-only system/toolchain
directories and a small selected read-only `/etc` view; a retained-directory-
descriptor bind of the private staging directory at `/work`; fresh tmpfs
mounts for temporary, home, runtime, and other host locations; a cleared
environment with only a fixed PATH and temporary HOME/cache. It sets
`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1` so the Playwright package hook does not
attempt to fetch browser binaries through the network-disabled namespace.
This installs Playwright's Node package only; browser binaries remain a
separate host-managed prerequisite for screenshot rendering. It requires
`--unshare-user`, `--unshare-ipc`, `--unshare-pid`, `--unshare-net`,
and `--unshare-uts` explicitly; `--unshare-cgroup-try` is best-effort.
It also uses `--disable-userns` to prevent nested user namespaces. It starts a
new terminal session, dies with its parent, and drops all capabilities before
executing the rebuild command. The staging tree is the only writable
host-backed filesystem tree exposed to lifecycle code.

Sandbox mode fails closed unless Linux, bubblewrap, `/proc/self/fd`, a retained
POSIX staging-directory descriptor, and Node/npm executables under the
read-only system roots are available. In particular, Node installations under
an NVM directory in the user's home are not accepted by this initial backend.
No host home directory, host network namespace, host environment, or host
process namespace is exposed by the configured mounts/namespaces.

The Linux bubblewrap backend does not create a separate host OS account,
install a seccomp filter, or isolate the shared kernel; it is not a VM and
does not protect against kernel or bubblewrap vulnerabilities. Other build
hooks that require external downloads may fail because network access is
unavailable.

Windows now has an opt-in AppContainer backend selected with
`SCRATCH_MCP_NPM_LIFECYCLE_SANDBOX=appcontainer` together with the existing
host-only `SCRATCH_MCP_ALLOW_NPM_LIFECYCLE_SCRIPTS=1` setting. It creates a
fresh AppContainer profile with no declared capabilities, does not inherit the
host environment, uses per-profile temporary/home/npm-cache paths, and grants
only explicit read/execute paths plus the package staging tree that lifecycle
hooks may modify. The Node executable is staged privately; the npm runtime
package is copied beneath an empty destination after its inheritable
read-only AppContainer ACE is applied, so lifecycle code cannot change the
trusted host npm installation. Copy traversal rejects symlinks, reparse
points, and special files and verifies copied entries are ordinary files or
directories. A named Windows mutex and process-local lock serialize the
temporary DACL/integrity-label snapshot, grant, process, and restore lifetime
across Scratch MCP threads and processes. A Job Object bounds the process
tree and terminates descendants on timeout. This is an AppContainer boundary,
not a VM or a separate host user identity; the host kernel remains shared.
An abandoned coordination mutex fails closed because a previous process may
have stopped while temporary grants were active, but abrupt termination can
still require host-side ACL inspection/recovery.

The Windows native integration test runs a real npm rebuild with a local
install hook and child Node process. It checks that a host-only secret file and
host environment variable are unavailable, writes outside the package tree
are denied, a host-loopback connection is denied, and the package hook can
write its marker inside the writable dependency tree. This test is part of
the Windows CI job; its result must be confirmed from the run before calling
the backend validated. CI separately tests Linux bubblewrap with a live
namespace/mount probe and a real `npm rebuild --offline` local-hook fixture.

The pinned Scratch VM, PenguinMod VM, TurboWarp Packager, scaffolding, LinkeDOM,
and Playwright dependency smoke test is also running in CI. It validates the
exact configured versions, PenguinMod commit pin, VM construction, module
imports, and scaffolding export resolution. Playwright browser binaries are
intentionally not downloaded in that offline lifecycle phase, so this does
not establish browser launch or screenshot conformance.


## Extension URL and screenshot network policy

Custom extension registration still requires the existing explicit
`allow_unsandboxed=true` acknowledgement. Remote URLs must use HTTPS by
default. Plain HTTP additionally requires
`SCRATCH_MCP_ALLOW_INSECURE_EXTENSION_HTTP=true`. URL validation rejects
credentials, local/internal hostnames, non-global literal IPs, malformed host
forms, controls/backslashes, and oversized `data:` URLs.

The persistent Node VM loader now rejects all remote HTTP(S)
custom-extension loads, regardless of project registration or model-provided
allow_remote_extensions. The screenshot path is separate: host-side DNS
resolution validates every answer and passes a numeric public address to the
sidecar; the sidecar connects to that address while verifying TLS against the
original hostname. BrowserContext request routing accepts only exact trusted
GET URLs and rejects redirects. Service workers are blocked; WebSockets are
closed; WebRTC/WebTransport/EventSource are disabled in page and dedicated
worker contexts. SharedWorker is blocked.

Dedicated workers are bootstrapped through a Blob URL to install the same
network restrictions before the original script runs. Classic importScripts()
relative arguments are rebased against the original worker script URL, but
self.location.href still identifies the Blob bootstrap. This compatibility
difference needs matching-runtime verification.

The screenshot restrictions are not a process-wide egress firewall or OS
sandbox. DNS tests use mocked resolver answers, and Node behavior is covered by
source-contract assertions; live network fetches and full editor/runtime
conformance remain unverified.


## Portable single-file distribution

Run `python tools/build_single_file.py` from the repository root to generate
`dist/Scratch MCP.py` and its `dist/Scratch MCP.manifest.json` manifest.
The generated file embeds the modular `scratch_mcp` package initializer and
all four security modules (`archives`, `paths`, `process`, and `urls`) as source text,
loaded through a restricted in-process Python import finder. It uses only the
Python standard library for this embedding mechanism.

When the matching repository `src/scratch_mcp/security` directory exists
beside the script, the normal modular source tree remains preferred. When the
bundle is copied by itself, the embedded modules are used instead. In that
standalone case, `server_status` must report
`security_modules_available=true`, `archive_validation_available=true`,
and `extension_url_validation_available=true`.

The build validates that all embedded modules compile, checks the unchanged
59-tool/7-resource registration surface, compiles the complete generated
script, and writes a deterministic manifest containing the source, embedded
module, and output SHA-256 hashes. Regression tests build twice and compare
the generated bytes, then run the bundle in a directory with no `src/` tree
and verify strict path confinement, archive path rejection, and extension URL
validation. CI also runs the generated bundle's existing self-test.

Path mode remains `legacy` by default for compatibility. Portable deployments
that need workspace confinement must still configure
`SCRATCH_MCP_PATH_MODE=strict` and `SCRATCH_MCP_WORKSPACE_ROOTS`; embedding
the policy makes strict mode available but does not silently enable it.
The MCP Python SDK and optional Node.js runtime dependencies are not embedded.
