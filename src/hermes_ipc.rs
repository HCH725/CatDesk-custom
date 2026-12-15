//! The local CatDesk worker may speak the three-operation Hermes bridge protocol.
//! An MCP request cannot select a socket, workspace, process, toolset or Gateway.
use serde_json::{Value, json};
use std::io;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::{Path, PathBuf};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::{Duration, timeout};

pub(crate) const TOOL: &str = "hermes_session";
const MAX_FRAME: usize = 12_288;
const MAX_REPLY: usize = 262_144;

fn not_enabled() -> io::Error {
    io::Error::new(
        io::ErrorKind::PermissionDenied,
        "Hermes session bridge is not enabled for this worker",
    )
}

pub(crate) struct Route(PathBuf);

impl Route {
    pub(crate) fn configured(workspace: &str) -> io::Result<Self> {
        let configured = std::env::var_os("CATDESK_HERMES_PROJECT")
            .map(PathBuf::from)
            .ok_or_else(not_enabled)?;
        if !configured.is_absolute()
            || !configured.is_dir()
            || configured.canonicalize()? != Path::new(workspace).canonicalize()?
        {
            return Err(not_enabled());
        }
        let socket = std::env::var_os("CATDESK_HERMES_SOCKET")
            .map(PathBuf::from)
            .ok_or_else(not_enabled)?;
        let parent = socket.parent().ok_or_else(not_enabled)?;
        if !socket.is_absolute() || parent.canonicalize()? != parent {
            return Err(not_enabled());
        }
        let metadata = parent.symlink_metadata()?;
        let socket_metadata = socket.symlink_metadata()?;
        let uid = unsafe { libc::geteuid() };
        if !metadata.is_dir()
            || metadata.uid() != uid
            || metadata.mode() & 0o077 != 0
            || !socket_metadata.file_type().is_socket()
            || socket_metadata.uid() != uid
            || socket_metadata.mode() & 0o077 != 0
        {
            return Err(not_enabled());
        }
        Ok(Self(socket))
    }

    async fn exchange(&self, mut request: Vec<u8>) -> io::Result<Value> {
        let mut stream = UnixStream::connect(&self.0).await?;
        if stream.peer_cred()?.uid() != unsafe { libc::geteuid() } {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "unexpected Hermes socket owner",
            ));
        }
        request.push(b'\n');
        stream.write_all(&request).await?;
        stream.shutdown().await?;
        let mut reply = Vec::new();
        stream
            .take((MAX_REPLY + 1) as u64)
            .read_to_end(&mut reply)
            .await?;
        if reply.len() > MAX_REPLY || !reply.ends_with(b"\n") {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "invalid Hermes bridge reply",
            ));
        }
        let value: Value = serde_json::from_slice(&reply)?;
        if value.get("ok").and_then(Value::as_bool) != Some(true) {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "Hermes bridge denied the action or was unavailable",
            ));
        }
        value
            .get("result")
            .filter(|r| r.is_object())
            .cloned()
            .ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidData, "invalid Hermes bridge result")
            })
    }

    pub(crate) async fn invoke(&self, args: &Value) -> io::Result<Value> {
        let invalid = || {
            io::Error::new(
                io::ErrorKind::InvalidInput,
                "unsupported Hermes session operation or arguments",
            )
        };
        let object = args.as_object().ok_or_else(invalid)?;
        let names: &[&str] = match object.get("op").and_then(Value::as_str) {
            Some("create") => &["op", "request_id", "title"],
            Some("submit") => &["op", "session_id", "input_id", "text"],
            Some("history") => &["op", "session_id"],
            _ => return Err(invalid()),
        };
        if object.len() != names.len()
            || names
                .iter()
                .any(|key| object.get(*key).and_then(Value::as_str).is_none())
        {
            return Err(invalid());
        }
        let request = serde_json::to_vec(args)?;
        if request.len() >= MAX_FRAME {
            return Err(invalid());
        }
        timeout(Duration::from_secs(19), self.exchange(request)).await?
    }
}

pub(crate) fn router_catalog_opt_in() -> bool {
    std::env::var("CATDESK_HERMES_PROJECT")
        .ok()
        .is_some_and(|project| Route::configured(&project).is_ok())
}

pub(crate) fn descriptor() -> Value {
    json!({
        "name": TOOL,
        "title":"Hermes session",
        "description":"Create a named session, submit a background prompt, or read history for a session created by the one locally configured Hermes bridge. Use the exact returned session_id. Does not execute shell commands.",
        "inputSchema":{
            "type":"object",
            "properties":{
                "op":{"type":"string","enum":["create","submit","history"]},
                "request_id":{"type":"string","description":"Stable idempotency key for create."},
                "title":{"type":"string","description":"Display name for create."},
                "session_id":{"type":"string","description":"Exact id returned by create."},
                "input_id":{"type":"string","description":"Stable idempotency key for submit."},
                "text":{"type":"string","description":"Prompt for submit."}
            },
            "required":["op"],
            "additionalProperties":false
        },
        "annotations":{"readOnlyHint":false,"openWorldHint":false,"destructiveHint":false}
    })
}
