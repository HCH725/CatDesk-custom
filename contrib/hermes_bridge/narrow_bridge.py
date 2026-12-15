"""Narrow local client of the Hermes canonical session API; no shell or arbitrary URL."""
import argparse
import asyncio
import contextlib
import ctypes
import hashlib
import json
import os
import re
import signal
import socket
import stat
import struct
import tempfile
from pathlib import Path

PROTOCOL = "hermes-gateway-v1"
MAX_INPUT = 12_288
MAX_OUTPUT = 262_144
SESSION_ID = re.compile(r"local-[0-9a-f]{64}\Z")
INPUT_ID = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")
FIELDS = {
    "create": {"op", "request_id", "title"},
    "submit": {"op", "session_id", "input_id", "text"},
    "history": {"op", "session_id"},
}


class RequestDenied(ValueError):
    """Input does not grant a bridge capability."""


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RequestDenied("duplicate field")
        result[key] = value
    return result


def safe_text(value, max_bytes, *, multiline=False):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        return len(value.encode("utf-8")) <= max_bytes and all(
            (ord(character) >= 32 and ord(character) != 127)
            or (multiline and character in "\n\t")
            for character in value
        )
    except UnicodeError:
        return False


def validate_request(obj):
    if not isinstance(obj, dict) or not isinstance(obj.get("op"), str):
        raise RequestDenied("invalid request")
    op = obj["op"]
    if op not in FIELDS or set(obj) != FIELDS[op]:
        raise RequestDenied("operation or arguments denied")
    if op == "create":
        rid = obj["request_id"]
        if not isinstance(rid, str) or not INPUT_ID.fullmatch(rid) or not safe_text(obj["title"], 160):
            raise RequestDenied("invalid create")
    else:
        sid = obj["session_id"]
        if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
            raise RequestDenied("invalid session id")
        if op == "submit":
            uid = obj["input_id"]
            if not isinstance(uid, str) or not INPUT_ID.fullmatch(uid) or not safe_text(obj["text"], 8192, multiline=True):
                raise RequestDenied("invalid submit")
    return obj


def parse_request(raw):
    if not raw.endswith(b"\n") or len(raw) > MAX_INPUT:
        raise RequestDenied("invalid frame size")
    try:
        return validate_request(json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RequestDenied("invalid JSON") from exc


def peer_uid(writer):
    """Check local peer credentials in addition to owning the private socket directory."""
    sock = writer.get_extra_info("socket")
    if sock is None:
        return None
    if hasattr(socket, "SO_PEERCRED"):
        data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", data)[1]
    uid, gid = ctypes.c_uint(), ctypes.c_uint()
    getpeereid = ctypes.CDLL(None, use_errno=True).getpeereid
    getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    getpeereid.restype = ctypes.c_int
    return uid.value if getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) == 0 else None


def private_dir(path):
    path = Path(path)
    info = path.lstat()
    if (not path.is_absolute() or path != path.resolve() or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or (info.st_mode & 0o077)):
        raise PermissionError("private canonical directory required")
    return path


class NativeGateway:
    """Official owner control socket --> one-use profile ticket --> pinned local WebSocket."""
    def __init__(self, url, profile, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid port")
        if url != f"ws://127.0.0.1:{port}/api/ws":
            raise ValueError("only the configured single loopback endpoint is accepted")
        self.url = url
        self.origin = f"http://127.0.0.1:{port}"
        self.profile = Path(profile)

    async def control(self, verb, params=None):
        path = private_dir(self.profile) / "gateway.sock"
        info = path.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise PermissionError("unverified Gateway socket")
        reader, writer = await asyncio.open_unix_connection(str(path), limit=32_768)
        try:
            if peer_uid(writer) != os.geteuid():
                raise PermissionError("Gateway owner UID mismatch")
            request = {"id": 1, "protocol": 1, "verb": verb}
            if params is not None:
                request["params"] = params
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            response = json.loads(await reader.readline())
            if response.get("id") != 1 or response.get("ok") is not True or response.get("protocol") != 1:
                raise PermissionError("Gateway rejected local attachment")
            return response["result"]
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def rpc(self, method, params):
        import websockets

        async with asyncio.timeout(12):
            description = await self.control("identify")
            instance = description.get("instance_id")
            if (description.get("state") != "ready" or description.get("api_origin") != self.origin
                    or description.get("runtime_protocol") != 1 or not isinstance(instance, str)
                    or not re.fullmatch(r"[a-f0-9]{32}", instance)):
                raise PermissionError("Gateway endpoint or instance does not match")
            grant = await self.control("session-ticket", {
                "profile_id": str(self.profile), "instance_id": instance, "purpose": "interactive",
            })
            ticket = grant.get("ticket")
            if (grant.get("profile_id") != str(self.profile) or grant.get("instance_id") != instance
                    or not isinstance(ticket, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{30,90}", ticket)):
                raise PermissionError("Gateway returned an invalid grant")
            async with websockets.connect(self.url, subprotocols=[PROTOCOL, "hermes-gateway-ticket." + ticket],
                                          proxy=None, max_size=MAX_OUTPUT, open_timeout=5, close_timeout=1) as ws:
                if ws.subprotocol != PROTOCOL:
                    raise PermissionError("unexpected Gateway protocol")
                async def call(call_id, call_method, call_params):
                    await ws.send(json.dumps({"jsonrpc":"2.0", "id":call_id, "method":call_method, "params":call_params}))
                    while True:
                        reply = json.loads(await ws.recv())
                        if reply.get("id") == call_id:
                            if not isinstance(reply.get("result"), dict):
                                raise RuntimeError("Gateway operation rejected")
                            return reply["result"]

                if method == "prompt.submit":
                    attached = await call("attach", "session.resume", {"session_id":params["session_id"]})
                    if attached.get("session_id") != params["session_id"]:
                        raise PermissionError("Gateway attached a different session")
                return await call("catdesk-local", method, params)



def load_registry(path, scope):
    private_dir(path.parent)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("registry is not private")
        raw = file.read(32769)
    if len(raw) > 32768:
        raise PermissionError("registry exceeds expected size")
    state = json.loads(raw, object_pairs_hook=unique_pairs)
    if (not isinstance(state, dict) or set(state) != {"scope", "sessions"} or state["scope"] != scope
            or not isinstance(state["sessions"], dict) or len(state["sessions"]) > 64
            or any(not SESSION_ID.fullmatch(key) or not safe_text(value,160)
                   for key, value in state["sessions"].items())):
        raise PermissionError("registry scope or contents are not valid")
    return state["sessions"]


def save_registry(path, scope, entries):
    private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=".catdesk-bridge-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"scope": scope, "sessions": entries}, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


class SessionBridge:
    def __init__(self, gateway, workspace, *, ledger=None):
        self.gateway = gateway
        self.workspace = str(workspace)
        self.ledger = ledger
        self.owned = load_registry(*ledger) if ledger is not None else {}
        self.gate = asyncio.Lock()

    async def dispatch(self, request):
        request = validate_request(request)
        op = request["op"]
        async with self.gate:
            if op == "create":
                if len(self.owned) >= 64:
                    raise RequestDenied("session capacity reached")
                result = await self.gateway.rpc("session.create", {
                    "request_id": request["request_id"], "title": request["title"],
                    "source": "gui", "cwd": self.workspace, "toolsets": [],
                })
                sid = result.get("session_id")
                if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid) or sid != result.get("stored_session_id"):
                    raise RuntimeError("unexpected canonical identity")
                updated = {**self.owned, sid: request["title"]}
                if self.ledger is not None:
                    save_registry(*self.ledger, updated)
                self.owned = updated
                return {"session_id": sid, "title": self.owned[sid]}

            sid = request["session_id"]
            if sid not in self.owned:
                raise RequestDenied("session not registered to this bridge instance")
            if op == "submit":
                queued = await self.gateway.rpc("prompt.submit", {
                    "session_id": sid, "input_id": request["input_id"], "text": request["text"],
                })
                if queued.get("status") != "queued":
                    raise RuntimeError("Gateway did not queue prompt")
                return {"session_id": sid, "status": "queued"}
            result = await self.gateway.rpc("session.transcript", {
                "session_id": sid, "order": "latest", "limit": 16,
            })
            if result.get("session_id") != sid or not isinstance(result.get("rows"), list):
                raise RuntimeError("unverified history identity")
            messages = [{"role": m["role"], "content":m["text"][:8192]} for m in result["rows"]
                        if isinstance(m, dict) and m.get("row_kind") == "message"
                        and m.get("role") in ("user", "assistant") and isinstance(m.get("text"), str)]
            return {"session_id": sid, "title": self.owned[sid], "messages": messages}


async def serve(socket_path, bridge):
    path = Path(socket_path)
    private_dir(path.parent)

    async def handle(reader, writer):
        try:
            if peer_uid(writer) != os.geteuid():
                raise RequestDenied("peer mismatch")
            async with asyncio.timeout(15):
                try:
                    raw = await reader.readline()
                except ValueError as exc:
                    raise RequestDenied("frame too large") from exc
                message = await bridge.dispatch(parse_request(raw))
            answer = {"ok":True, "result":message}
        except RequestDenied:
            answer = {"ok":False, "error":"denied"}
        except Exception as exc:
            # A type is useful for the local operator; nothing from a prompt, token, or upstream reply.
            print(f"BRIDGE_UPSTREAM_UNAVAILABLE {type(exc).__name__}", flush=True)
            answer = {"ok":False, "error":"unavailable"}
        try:
            data = json.dumps(answer, ensure_ascii=False).encode() + b"\n"
            writer.write(data if len(data) <= MAX_OUTPUT else b'{"ok":false,"error":"response_too_large"}\n')
            await asyncio.wait_for(writer.drain(), 2)
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
    if path.exists() or path.is_symlink():
        raise FileExistsError("refusing to replace socket")
    os.umask(0o077)
    server = await asyncio.start_unix_server(handle, str(path), limit=MAX_INPUT)
    owner = path.lstat()
    os.chmod(path, 0o600)
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
    try:
        print("BRIDGE_SOCKET_READY", flush=True)
        async with server:
            await stopping.wait()
    finally:
        with contextlib.suppress(FileNotFoundError):
            info = path.lstat()
            if (info.st_dev, info.st_ino) == (owner.st_dev, owner.st_ino):
                path.unlink()


def main():
    parse = argparse.ArgumentParser()
    parse.add_argument("--socket", required=True, type=Path)
    parse.add_argument("--profile", required=True, type=Path)
    parse.add_argument("--workspace", required=True, type=Path)
    parse.add_argument("--port", required=True, type=int)
    args = parse.parse_args()
    profile = private_dir(args.profile)
    workspace = args.workspace.resolve(strict=True)
    if not args.workspace.is_absolute() or workspace != args.workspace or not workspace.is_dir():
        raise PermissionError("canonical workspace required")
    gateway = NativeGateway(f"ws://127.0.0.1:{args.port}/api/ws", profile, args.port)
    ipc_dir = private_dir(args.socket.parent)
    scope = hashlib.sha256(json.dumps([str(profile), str(workspace)]).encode()).hexdigest()
    ledger = (ipc_dir / (args.socket.name + ".registry.json"), scope)
    asyncio.run(serve(args.socket, SessionBridge(gateway, workspace, ledger=ledger)))


if __name__ == "__main__":
    main()
