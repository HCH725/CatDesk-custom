# CatDesk-custom: workspace review

This public downstream tracks [Xeift/CatDesk v0.10.0](https://github.com/Xeift/CatDesk/releases/tag/v0.10.0), commit `5f3395a166101f0d42dddc73f62535a5a4c66a3f`. The review candidate uses upstream workspace routing, launch access choices, headless startup, browser control and Cloudflare support. It does not install or configure any service.

## Workspace authorization

- Prefer **one native worker per project** and choose its mode and access when launching it. Configure only specific directories. The default with no extra roots is one workspace per worker, with no external file access.
- If existing workflows need structured file operations on a separately approved project, use `CATDESK_READ_ROOTS` for that worker. Entries are absolute, physical, existing project directories; on Unix use the OS path-list separator (`:`), and on Windows use `;`. Use the canonical path (for example, obtain it with `pwd -P` from the approved folder). Don't copy one worker's extra roots to other workers.
- To explicitly allow writes there, include the **same project directory** in `CATDESK_WRITE_ROOTS` as well. A write-only declaration is not enough. Read roots permit structured read and search and, in Read & write mode, recognized directory listings. A read-only launch blocks writes even when the directory is in both lists.
- Extra roots must not overlap the workspace or other distinct extra roots. Home directories, system/volume roots, symlink aliases, filesystem crossings and unset or unrecognized paths do not grant access. External mutations are limited to regular files (write, edit, move, delete); directory creation for a new file is supported, but an extra root itself cannot be changed or removed. Absolute paths identify extra folders; don't use parent-directory components.
- Extra roots **never become a shell working directory**. A worker without a supported, enabled shell sandbox (including this macOS review candidate and Windows) exposes only dedicated structured file tools and recognized listings or plain moves via `run_command`. General commands, background jobs and their controls are blocked. Linux with the upstream workspace sandbox enabled continues to use that sandbox and must not fall back to an unconfined shell. Structured file permissions are not a general OS sandbox and are not browser permissions.

**Migration:** Previous installation-specific home/drive-wide entries and external shell working directories are intentionally not reproduced. Re-enter separately approved project subfolders or use native workers. If the current agent relies on general Mac shell commands, the new connector alone does not provide a replacement. That workflow and access difference must be accepted before deployment, not silently worked around.

## MCP Apps

The upstream widget continues to check the parent and origin and to use standard MCP Apps initialization and result delivery. The downstream adds only the OpenAI Global/Thread entrypoint metadata on the instruction tool and a fallback for already-injected legacy widget results. A standard tool result remains authoritative. No alternative renderer, connector, or tunnel is installed. Live ChatGPT connector acceptance is distinct from local JS tests.

## Verify before publishing a candidate

From an isolated checkout, with a private temporary HOME and synthetic fixture directories:

```sh
cargo fmt --all -- --check
cargo check --locked --all-targets
cargo test --locked -- --test-threads=1
node --test tests/mcp-app-widget.test.cjs
git diff --check
```

The shell-positive integration cases are opt-in tests that require Linux with a working workspace sandbox; they are not evidence of macOS shell capability. The default suite tests the structured-only worker, access denial, workspace fixtures, router, and widget protocol. Review the PR against the pinned upstream commit, and separately verify any deployment on the actual, approved target. No local or remote production change is implied by a review branch.

## Promotion rehearsal (not performed by this review)

1. Keep the accepted service in place. Agree on exact project directories and whether each worker is Read-only or Read & write. A Hermes project checkout is a workspace; Hermes' entire account/configuration directory is not. Use a separately authorized data partition as its own native worker, or grant only explicitly approved subfolders for additional structured file operations. Preserve the existing access level, and never register a backup or Time Machine partition. Discover and record actual mount paths privately during acceptance, never in the public source.
2. In a controlled test session, first bind to the intended project. If several workers are available, complete the upstream interactive selection and verify that the instructions identify the expected worker. A separate trusted test session should bind to a different test project without changing the first session's binding.
3. In a Read-only session read a known fixture and verify that an edit or write is refused. In a Read & write session create, read, edit and remove an authorized disposable fixture. Try a deliberately ungranted sibling fixture and verify that discovery and mutation are denied. On macOS, record how any previously used shell-dependent work will be handled before promoting.
4. Acceptance requires the exact commit and approved release, user acceptance of changes to supported operations, and separate evidence for connector, browser and service health and rollback. Do not point an existing production connector at a review-only checkout.
