"""Python startup guard for verifier and pytest descendants."""

import os
from pathlib import Path
import pwd
import socket
import sys


def install():
    state = Path(os.environ["VERIFY_STATE"]).resolve()
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    config = Path(os.environ["CODEX_TELEGRAM_CONFIG_DIR"]).expanduser().resolve()
    if (not state.is_relative_to("/tmp") or state == Path("/tmp")
            or config.is_relative_to(home) or not config.is_relative_to(state)
            or config == state):
        raise RuntimeError("Refusing unsafe verification config")
    for key in ("HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "TMPDIR",
                "CODEX_TELEGRAM_BACKEND_SOCK", "CODEX_TELEGRAM_BACKEND_LOCK"):
        if not Path(os.environ[key]).resolve().is_relative_to(state):
            raise RuntimeError(f"Refusing unsafe {key}")
    evidence = Path(os.environ["VERIFY_EVIDENCE"]).resolve()
    allowed_logs = {state / "backend.log"}
    if os.environ["VERIFY_MODE"] == "suite":
        allowed_logs.add(config / "run/backend.log")
    if (not evidence.is_relative_to("/tmp") or evidence.is_relative_to(home)
            or Path(os.environ["CODEX_TELEGRAM_BACKEND_LOG"]).resolve() not in allowed_logs):
        raise RuntimeError("Refusing unsafe backend log")
    sys.dont_write_bytecode = True

    supervisor = int(os.environ.get("VERIFY_SUPERVISOR_PID", str(os.getpid())))

    def belongs_to_run(pid):
        while pid > 1:
            if pid == supervisor:
                return True
            try:
                fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
                pid = int(fields[1])
            except (OSError, ValueError, IndexError):
                return False
        return False

    def audit(event, args):
        if event == "os.kill" and not belongs_to_run(args[0]):
            raise PermissionError("Signal target is outside this verification run")
        if event == "open" and isinstance(args[0], (str, bytes)):
            if os.path.basename(os.fsdecode(args[0])) == "session.enc":
                raise PermissionError("session.enc is off limits")
        if event in {"socket.connect", "socket.sendto", "socket.sendmsg", "socket.bind"}:
            sock, address = args
            if (sock.family != socket.AF_UNIX or not isinstance(address, str)
                    or not Path(address).resolve().is_relative_to(state)):
                raise PermissionError("Only Unix sockets in the verification state directory are allowed")

    sys.addaudithook(audit)

    if os.environ["VERIFY_MODE"] != "suite":
        return

    listdir = os.listdir

    def scoped_listdir(path="."):
        entries = listdir(path)
        if path == "/proc":
            return [entry for entry in entries if entry.isdigit() and belongs_to_run(int(entry))]
        return entries

    os.listdir = scoped_listdir
    if config != state / "config":
        # The repo's shared-backend fixture expects per-test paths under config/run.
        runtime = config / "run"
        runtime.mkdir(mode=0o700, exist_ok=True)
        for key, name in (("SOCK", "backend.sock"), ("LOCK", "backend.lock"), ("LOG", "backend.log")):
            os.environ[f"CODEX_TELEGRAM_BACKEND_{key}"] = str(runtime / name)


def startup():
    try:
        install()
        if os.environ["VERIFY_MODE"] != "suite":
            from fake_telegram import install_fake
            install_fake()
    except BaseException:
        import traceback
        traceback.print_exc()
        os._exit(78)
