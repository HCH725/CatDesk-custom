---
name: catdesk-release-update
description: Maintain the public CatDesk-custom downstream and validate updates before any separately approved local activation.
---

# CatDesk release update

Keep the public downstream thin. Use the latest upstream **stable** tag,
verify its exact commit, and build a candidate in an isolated checkout.
See [the downstream workspace contract](../../docs/downstream-workspaces.md).
Use upstream workspace routing, access choices, headless startup, browser and
transport features. Fold away obsolete compatibility code rather than copying
whole source files from the previous version.

## Source review

1. Verify the current remote main and upstream tag. Record the candidate commit.
2. Reapply only the reviewed extra-project file scope and the minimal MCP Apps
   compatibility layer that upstream has not absorbed. Do not migrate broad
   roots, add unconfined shell access, or import workstation-specific defaults.
3. Run formatting, all-targets checking, the Rust suite, the widget tests and
   `git diff --check` on that exact tree. Use disposable folders. Include
   positive and negative permission checks and note which tests / environments
   were not exercised.
4. Push only the named review branch, open a review PR when authorized, and
   read back the commit and review status. A review branch is not an accepted
   source release. Never push main, a release tag, or activate production as
   an implicit part of the review.
5. Do not put installation paths, account settings, tunnel or connector
   credentials, signing material, or production startup configuration in this
   public repository.

## Separate deployment gate

Deployment requires an approved revision and release under the repository's
source-acceptance policy, an authorized local deployment owner, and a
verified working fallback. Review and obtain acceptance for any change in
the access model or supported workflows. Retain private configurations and
existing service identity only in the owner's approved local environment.

Before any activation, verify that the backup is recoverable. Document the
intended workspace and per-worker access without exporting private
configuration. After activation verify version and exact revision, expected
read/write/deny tests using approved fixtures, connector and widget health,
and service status. If a required workflow or safety gate fails, stop, follow
the approved rollback procedure, and re-verify the previous state. Do not
disable policy, change privacy permissions, or switch tunnels to force success.
