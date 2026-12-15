//! macOS command boundary: explicitly configured workers use the official Codex CLI.
//! We never fall back to a host shell. The MCP request supplies no profile or network policy.
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::fs::{self, DirBuilder, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use tokio::process::Command;

const APPROVED_WORKSPACES: &str = "CATDESK_CODEX_WORK_ROOTS";
const APPROVED_EXTRA_READS: &str = "CATDESK_CODEX_READ_ROOTS";
const REQUIRED_PATH: &str = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin";

fn denied(reason: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::PermissionDenied, reason)
}

fn explicit_dir(path: &Path) -> io::Result<PathBuf> {
    if !path.is_absolute() {
        return Err(denied("macOS workspace scopes require absolute paths"));
    }
    let path = path.canonicalize()?;
    let count = path.components().count();
    let top = path
        .components()
        .nth(1)
        .map(|component| component.as_os_str());
    if count < 3
        || (count == 3
            && matches!(top, Some(p) if p == OsStr::new("Users") || p == OsStr::new("home")))
        || !path.is_dir()
        || path.to_str().is_none()
    {
        return Err(denied(
            "macOS workspace scopes require an explicit project or approved data directory",
        ));
    }
    if let Some(home) =
        std::env::var_os("HOME").and_then(|home| PathBuf::from(home).canonicalize().ok())
        && path == home
    {
        return Err(denied("a home directory is not a macOS project scope"));
    }
    let mut parts = path.components();
    while let Some(part) = parts.next() {
        let label = part.as_os_str();
        if [".ssh", ".gnupg", ".codex", ".aws", "Keychains"]
            .iter()
            .any(|name| label == OsStr::new(name))
        {
            return Err(denied(
                "private credential/configuration directories are not project scopes",
            ));
        }
        if label == OsStr::new(".hermes")
            && !matches!(parts.next().map(|p| p.as_os_str()),
                Some(next) if ["workspace", "workspaces", "projects", "skills", "hermes-agent"]
                    .iter().any(|name| next == OsStr::new(name)))
        {
            return Err(denied(
                "configure the approved Hermes project, not the Hermes profile store",
            ));
        }
    }
    if [
        "/private/var",
        "/private/etc",
        "/private/tmp",
        "/Users/Shared",
        "/Network/Servers",
    ]
    .iter()
    .any(|name| path == Path::new(name))
    {
        return Err(denied("shared system directories are not project scopes"));
    }
    Ok(path)
}

fn roots(var: &str) -> io::Result<Vec<PathBuf>> {
    match std::env::var_os(var) {
        None => Ok(Vec::new()),
        Some(paths) => std::env::split_paths(&paths)
            .map(|p| explicit_dir(&p))
            .collect(),
    }
}

fn configured_project(path: &Path) -> io::Result<PathBuf> {
    let path = explicit_dir(path)?;
    if !roots(APPROVED_WORKSPACES)?.contains(&path) {
        return Err(denied(
            "no macOS Codex command scope was configured for this workspace",
        ));
    }
    Ok(path)
}

fn codex_binary() -> io::Result<PathBuf> {
    let path = std::env::var_os("CATDESK_CODEX_BIN")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/opt/homebrew/bin/codex"));
    if !path.is_absolute() {
        return Err(denied("the Codex CLI path must be absolute"));
    }
    let path = path.canonicalize()?;
    let metadata = path.metadata()?;
    let uid = unsafe { libc::geteuid() };
    if !metadata.is_file()
        || ![uid, 0].contains(&metadata.uid())
        || metadata.mode() & 0o022 != 0
        || metadata.mode() & 0o111 == 0
    {
        return Err(denied(
            "the configured Codex CLI must be an owner-controlled executable",
        ));
    }
    Ok(path)
}

pub(crate) fn available(workspace_root: &Path, requested: bool) -> bool {
    requested && configured_project(workspace_root).is_ok() && codex_binary().is_ok()
}

fn make_runtime() -> io::Result<PathBuf> {
    let runtime = std::env::temp_dir()
        .canonicalize()?
        .join(format!("catdesk-codex-{}", uuid::Uuid::new_v4()));
    DirBuilder::new().mode(0o700).create(&runtime)?;
    Ok(runtime)
}

fn config_for(project: &Path, scratch: &Path, extra_read: Vec<PathBuf>) -> io::Result<String> {
    let mut scopes = BTreeMap::new();
    scopes.insert(":minimal".to_owned(), "read");
    for root in extra_read {
        scopes.insert(
            root.to_str()
                .ok_or_else(|| denied("invalid scope encoding"))?
                .to_owned(),
            "read",
        );
    }
    for root in [project, scratch] {
        scopes.insert(
            root.to_str()
                .ok_or_else(|| denied("invalid scope encoding"))?
                .to_owned(),
            "write",
        );
    }
    // The scope is not a grant to reuse agent configuration or user credentials.
    for name in [".ssh", ".codex", ".hermes", ".env", ".git/credentials"] {
        let path = project.join(name);
        let key = path
            .to_str()
            .ok_or_else(|| denied("invalid scope encoding"))?
            .to_owned();
        scopes.insert(key, "deny");
    }
    let profile = serde_json::json!({
        "default_permissions":"catdesk-project",
        "permissions":{"catdesk-project":{
            "filesystem":scopes,
            "network":{"enabled":false}
        }}
    });
    toml::to_string(&profile).map_err(io::Error::other)
}

pub(crate) fn prepare(
    command: &str,
    workspace_root: &Path,
    cwd: &Path,
    requested: bool,
) -> io::Result<(Command, PathBuf)> {
    if !requested {
        return Err(denied(
            "macOS commands require the configured Codex sandbox",
        ));
    }
    let project = configured_project(workspace_root)?;
    if !cwd.canonicalize()?.starts_with(&project) {
        return Err(denied(
            "command working directory is outside the selected project",
        ));
    }
    let bin = codex_binary()?;
    let runtime = make_runtime()?;
    let result = (|| {
        let home = runtime.join("home");
        let codex = runtime.join("codex");
        let scratch = runtime.join("tmp");
        for dir in [&home, &codex, &scratch] {
            DirBuilder::new().mode(0o700).create(dir)?;
        }
        let config = config_for(&project, &scratch, roots(APPROVED_EXTRA_READS)?)?;
        OpenOptions::new()
            .mode(0o600)
            .create_new(true)
            .write(true)
            .open(codex.join("config.toml"))?
            .write_all(config.as_bytes())?;

        let mut child = Command::new(&bin);
        child
            .env_clear()
            .env("PATH", REQUIRED_PATH)
            .env("HOME", home)
            .env("CODEX_HOME", codex)
            .env("TMPDIR", scratch)
            .env("LANG", "en_US.UTF-8")
            .args([
                "sandbox",
                "--include-managed-config",
                "--permission-profile",
                "catdesk-project",
                "--",
            ])
            .args(["/bin/bash", "--noprofile", "--norc", "-c", command]);
        Ok((child, runtime.clone()))
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(&runtime);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn protected_profile_roots_cannot_be_approved_as_projects() {
        let root = make_runtime().unwrap();
        let profile = root.join(".hermes");
        let project = profile.join("projects").join("synthetic");
        let ssh = root.join(".ssh");
        fs::create_dir_all(&project).unwrap();
        fs::create_dir(&ssh).unwrap();
        assert!(explicit_dir(&profile).is_err());
        assert!(explicit_dir(&ssh).is_err());
        assert_eq!(explicit_dir(&project).unwrap(), project);
        fs::remove_dir_all(root).unwrap();
    }
}
