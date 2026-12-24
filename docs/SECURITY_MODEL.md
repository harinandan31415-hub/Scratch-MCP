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
- Apply the same policy to source paths, output paths, temporary files, backups, checkpoints, notes, and sidecar files.
- Reject device files, pipes, sockets, unexpected directories, and dangerous path forms when a regular file is expected.
- Use atomic temporary files in the destination directory; validate destination policy before creating directories.
- Avoid accidental overwrite; require a deliberate overwrite policy.
- Protect runtime/package directories from project-controlled writes.
- Re-check authorization immediately before commit.

## Archive and parser limits

Define independent limits for compressed bytes, total decompressed bytes, individual members, entry count, project JSON, asset bytes, compression ratio, targets, blocks, comments, and recursion/depth where relevant. Enforce limits before allocating full member contents. Reject duplicate canonical names and suspicious path forms. Validate CRCs and expected archive structure. Apply the same parser policy to SB3, PMP, and sprite3 inputs.

## Network and extensions

- No remote extension loads by default.
- Parse and canonicalize URLs; allow only documented schemes and exact approved destinations.
- Reject local files, data URLs, loopback, private/link-local networks, metadata-service destinations, and unsafe redirects unless a specifically reviewed use case requires them.
- Apply network policy at connection time, not just when examining the initial URL string.
- Screenshot and packaging workflows must not silently fetch project-controlled external resources.
- Record extension IDs, URLs, trust state, and the approval decision in the operation report.

## Process and runtime isolation

- Pin third-party dependencies and use lockfiles.
- Prefer non-root execution and OS-level sandboxing for real VMs and packagers.
- Apply CPU, memory, wall-clock, output, and file-access budgets.
- Use private temporary directories and clean them on success, failure, timeout, and cancellation.
- Continuously drain subprocess output; cap retained logs; validate response IDs and sizes.
- Do not expose internal sidecar control methods to untrusted clients.

## HTTP and client isolation

- Stdio is the simplest local mode.
- HTTP binds to loopback by default.
- Non-loopback binding requires authentication, origin checks, and explicit configuration.
- Isolate client workspaces, transactions, runtime sessions, and logs.
- Apply request-size and rate limits.
- Never assume a process-global VM or transaction ID is safe to share between clients.

## Edit safety and recovery

- Default to preview before committing broad or destructive changes.
- Use transactions, optimistic concurrency, per-project locks, unique backups, and verified restore.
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
ensure_file_path helper remains unchanged for compatibility. Before wiring the
policy into every tool, v5 must define workspace configuration, relative path
semantics, read/write/output permissions, and a migration/compatibility
profile. Enforcement must then occur at the application boundary and be
rechecked immediately before persistence. The resolve/check sequence alone
does not eliminate filesystem time-of-check/time-of-use races.
