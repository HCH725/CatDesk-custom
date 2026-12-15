"""Start the local-only Hermes adapter under an exact macOS Seatbelt policy.

The operator supplies an already-running dedicated Gateway; this does not start or
modify Hermes, the worker, or any tunnel. Start it separately from the CatDesk process.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

from narrow_bridge import private_dir


def quoted(value):
    return json.dumps(str(value), ensure_ascii=False)


def policy(script, interpreter, ipc, gateway_socket, bridge_socket, port):
    resolved = interpreter.resolve()
    read_dirs = {script.parent, interpreter.parent.parent, resolved.parent.parent, ipc,
                 Path("/System/Library"), Path("/usr/lib"), Path("/private/var/db/timezone")}
    read_files = {interpreter, resolved, Path("/dev/null"), Path("/dev/random"), Path("/dev/urandom"),
                  Path("/etc/hosts"), Path("/private/etc/hosts"), Path("/etc/localtime"),
                  Path("/private/etc/localtime")}
    reads = " ".join([f"(subpath {quoted(p)})" for p in sorted(read_dirs)]
                     + [f"(literal {quoted(p)})" for p in sorted(read_files)])
    return "\n".join([
        "(version 1)", "(deny default)", '(import "system.sb")',
        "(allow file-read-metadata)", "(allow sysctl-read)", "(allow signal (target self))",
        "(deny network*)",
        f"(allow file-read* file-map-executable {reads})",
        f"(allow process-exec (literal {quoted(interpreter)}) (literal {quoted(resolved)}))",
        f"(allow file-write* (subpath {quoted(ipc)}))",
        f'(allow network-outbound (remote tcp "localhost:{port}"))',
        f"(allow network-outbound (remote unix-socket (literal {quoted(gateway_socket)})))",
        f"(allow network-bind (local unix-socket (literal {quoted(bridge_socket)})))",
    ]) + "\n"


def project_directory(path):
    directory = path.resolve(strict=True)
    info = directory.lstat()
    if (not path.is_absolute() or path != directory or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or directory == Path.home().resolve()
            or len(directory.parts) < 3 or (len(directory.parts) == 3 and directory.parts[1] in ("Users","home"))):
        raise PermissionError("an explicit, canonical locally owned project is required")
    return directory


def run(args):
    if sys.platform != "darwin":
        raise RuntimeError("this bounded launcher requires macOS")
    if not 1 <= args.port <= 65535:
        raise ValueError("invalid exact Gateway port")
    profile = private_dir(args.profile)
    workspace = project_directory(args.workspace)
    ipc = private_dir(args.socket.parent)
    if (profile == Path.home().resolve() / ".hermes"
            or profile == workspace or ipc == workspace or ipc == profile
            or ipc.is_relative_to(workspace) or ipc.is_relative_to(profile)):
        raise PermissionError("use a dedicated Gateway profile and independent private socket directory")
    control = profile / "gateway.sock"
    if control.is_symlink() or not control.is_socket():
        raise PermissionError("the configured profile has no direct owner-only Gateway socket")
    if len(str(args.socket).encode()) > 100:
        raise ValueError("use a shorter private Unix socket path")
    bridge = Path(__file__).resolve().with_name("narrow_bridge.py")
    interpreter = Path(sys.executable)
    os.chdir(bridge.parent)
    os.execve(
        "/usr/bin/sandbox-exec",
        ["sandbox-exec", "-p", policy(bridge, interpreter, ipc, control, args.socket, args.port),
         str(interpreter), str(bridge), "--socket", str(args.socket), "--profile", str(profile),
         "--workspace", str(workspace), "--port", str(args.port)],
        {"PATH":"/usr/bin:/bin:/usr/sbin:/sbin", "HOME":str(ipc), "TMPDIR":str(ipc),
         "LANG":"en_US.UTF-8", "PYTHONNOUSERSITE":"1",
         "PYTHONDONTWRITEBYTECODE":"1", "PYTHONUNBUFFERED":"1"},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--profile",required=True,type=Path)
    cli.add_argument("--workspace",required=True,type=Path)
    cli.add_argument("--socket",required=True,type=Path)
    cli.add_argument("--port",required=True,type=int)
    os.umask(0o077)
    try:
        raise SystemExit(run(cli.parse_args()))
    except KeyboardInterrupt:
        raise SystemExit(130)
