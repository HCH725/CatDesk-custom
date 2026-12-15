# Guarded macOS workspaces and the local Hermes bridge

This downstream update is based on CatDesk v0.10.0. CatDesk's existing workspace router, access levels and connector are separate from the local command and Hermes boundaries described here. There is no new tunnel.

## Ordinary project jobs

On macOS, a CatDesk worker never falls back to an unconfined Bash process. Running a command requires the worker's sandbox setting, an official Codex CLI with named permission profiles, and a canonical workspace appearing in the locally configured allowlist. Read-only workers still cannot start commands. Set the following in the **worker owner's local launch environment**, not in a public repository:

- `CATDESK_CODEX_BIN`: absolute path of the trusted, owner-controlled Codex CLI. The default is the standard Apple Silicon Homebrew path.
- `CATDESK_CODEX_WORK_ROOTS`: colon-separated canonical directories that can each be selected as a worker project. An active job can write only its own project and its private scratch directory. Use the approved Hermes project and the approved data volume as separate workspace registrations with their existing access levels. Do not grant an entire home directory or a directory containing a backup volume.
- `CATDESK_CODEX_READ_ROOTS`: optional colon-separated, separately approved read-only sources or runtime directories. Leave unset if not needed. To write another approved project, select its read-write worker rather than widening this job.

The profile is generated fresh for each command, with the default runtime minimum and no TCP or extra Unix sockets. The child receives a clean environment, not the worker's environment or the user's saved credentials. Unavailable tools produce an error; there is no unrestricted retry. Workflows requiring network calls, secrets, or paths outside the selected project are not silently run through this route. Structured file tools and read-only workers retain CatDesk's normal workspace rules. Linux's upstream sandbox is unchanged.

## Opt-in named Hermes sessions

The `hermes_session` MCP tool appears only for the read-write worker matching `CATDESK_HERMES_PROJECT` (a canonical project path). Configure `CATDESK_HERMES_SOCKET` with the exact path of the private Unix socket created by the adapter. Neither setting is inferred or comes from MCP arguments. The tool supports only:

- `create`: `request_id` and `title`; returns the real Hermes session ID.
- `submit`: that exact `session_id`, a stable `input_id`, and text; returns the real queued result. Completion does not require the client to stay connected.
- `history`: that exact `session_id` for a session owned by this bridge; reads its canonical transcript.

Launch `contrib/hermes_bridge/launch_macos.py` as a **separate local process**, using a Python 3.11+ environment with the WebSocket dependency in its `requirements.txt`. Supply `--profile`, `--workspace`, `--socket` and `--port`. Use a dedicated, already-running Hermes profile with a private native `gateway.sock` and its verified numeric loopback port. The socket directory must be private, separate from the project and profile, and short enough for a macOS Unix socket. Do not point this bridge at the default personal Hermes profile.

The launcher confines the adapter to the one approved Gateway TCP port and its native control socket. CatDesk's typed tool connects only to the private adapter socket; ordinary project commands cannot use either endpoint. The adapter verifies the Gateway's identity and profile, requests a fresh native ticket for each connection, and does not log or persist tickets. It uses fixed, tool-free Hermes sessions: this tool handles prompts, background completion, and visible conversational history, not shell or filesystem tasks performed by Hermes. Its private registry records only IDs it created in that profile, retaining the ability to resume them after an adapter restart. Use the ordinary guarded project tools when work needs file changes.

## Acceptance before changing a live setup

Use a blank temporary Hermes profile, a synthetic model and synthetic workspace fixtures. Check that the project can read and write; a separately permitted read-only directory cannot be written; sibling and backup paths, other Unix sockets, and unapproved TCP are denied. Create a named session with the tool, verify that the first turn completes with no viewer connected, submit a second turn under the same ID and read both replies. A missing sandbox/CLI or missing bridge configuration must fail closed. Verify the exact candidate commit before considering any service change.
