"""Drive the checkout's real MCP processes and retain their synthetic transcript."""

from contextlib import ExitStack, contextmanager
import ctypes
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import sysconfig
import threading
import time

from isolation import install

STATE = Path(os.environ["VERIFY_STATE"])
EVIDENCE = Path(os.environ["VERIFY_EVIDENCE"])
SCRIPTS = Path(os.environ["VERIFY_SCRIPTS"])
MODE = os.environ["VERIFY_MODE"]
PYTHON = Path(sys.executable)
CLI = PYTHON.with_name("codex-telegram")
PID = os.getpid()


def children(pid):
    return {int(value) for value in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()}


def wait_until(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for verification condition")
        time.sleep(0.05)


def trace(label, direction, message):
    with (EVIDENCE / "stdio.jsonl").open("a") as stream:
        stream.write(json.dumps({"process": label, "direction": direction, "message": message}) + "\n")


class MCP:
    def __init__(self, label, proc):
        self.label = label
        self.proc = proc
        self.lines = queue.Queue()
        self.request_id = 0
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def request(self, method, params=None, *, notification=False, timeout=20):
        self.request_id += 1
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            message["id"] = self.request_id
        trace(self.label, "request", message)
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        if notification:
            return
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(f"{self.label}: no response for {method} id={self.request_id}") from exc
        assert line is not None, f"{self.label}: unexpected stdout EOF"
        response = json.loads(line)
        trace(self.label, "response", response)
        assert response["id"] == self.request_id, response
        return response

    def ready(self):
        reply = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "verify-telegram-agent-plugin", "version": "1"},
        })
        assert reply["result"]["serverInfo"]["name"] == "telegram", reply
        self.request("notifications/initialized", notification=True)
        names = {tool["name"] for tool in self.request("tools/list")["result"]["tools"]}
        assert {"get_me", "get_dialog", "logout", "send_message"} <= names
        assert self.call("get_me")["username"] == "verification_stub"
        print(f"READY {self.label}: telegram, {len(names)} tools, verification_stub", flush=True)

    def raw_call(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def call(self, name, **arguments):
        reply = self.raw_call(name, **arguments)
        result = reply["result"]
        assert not result.get("isError"), reply
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])


@contextmanager
def serve(label, *, direct=False, legacy=None, cleanup=False):
    env = dict(os.environ, CODEX_TELEGRAM_SHARED_BACKEND="0" if direct else "1",
               CODEX_TELEGRAM_LEGACY_CLEANUP="1" if cleanup else "0",
               CODEX_TELEGRAM_PROXY_TIMEOUT="3", CODEX_TELEGRAM_TOOL_TIMEOUT="3",
               CODEX_TELEGRAM_HEALTH_INTERVAL="0.3", CODEX_TELEGRAM_HEALTH_PROBE_TIMEOUT="0.4")
    with ExitStack() as stack:
        fds = ()
        if legacy is not None:
            fd = os.pidfd_open(legacy.proc.pid)
            stack.callback(os.close, fd)
            env.update(VERIFY_LEGACY_PID=str(legacy.proc.pid), VERIFY_LEGACY_PIDFD=str(fd))
            fds = (fd,)
        log = stack.enter_context((EVIDENCE / f"{label}.stderr").open("w"))
        proc = subprocess.Popen([PYTHON, CLI, "serve"], env=env, text=True, stderr=log,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=fds)
        mcp = MCP(label, proc)
        try:
            yield mcp
        finally:
            if proc.poll() is None:
                proc.stdin.close()
                try:
                    proc.wait(timeout=7)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            mcp.reader.join(timeout=2)
            proc.stdout.close()
            proc.stdin.close()
            print(f"CLOSED {label}: exit={proc.returncode}", flush=True)


def fake_events():
    path = EVIDENCE / "fake.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def doctor(proxy):
    from importlib.metadata import version
    import codex_telegram
    import jsonschema

    plugin = Path.cwd() / "telegram"
    schema_dir = Path.cwd() / "tests/telegram_mcp/schemas"
    for name in ("plugin", "mcp"):
        manifest = json.loads((plugin / f"{name}.json").read_text())
        schema = json.loads((schema_dir / f"agent-plugins-1.0.0-{name}.schema.json").read_text())
        jsonschema.validate(manifest, schema)
    server = manifest["mcpServers"]["telegram_personal"]
    assert server["command"] == "uv" and server["args"] == [
        "run", "--project", "${PLUGIN_ROOT}/mcp_server", "codex-telegram", "serve"]
    assert Path(codex_telegram.__file__).is_relative_to(plugin / "mcp_server/src")
    backend_pid(proxy)
    assert (STATE / "backend.sock").stat().st_mode & 0o777 == 0o600
    print(f"PASS doctor: plugin.json and mcp.json validate; checkout version {version('codex-telegram')}; owned 0600 Unix socket")


def read(proxy):
    reply = proxy.call("get_dialog", chat_ref="user:424242")
    assert reply["chat_ref"] == "user:424242" and reply["recent_messages"][0]["id"] == 700, reply
    print("PASS read: user:424242, history message 700")


def guard(proxy):
    before = fake_events()
    reply = proxy.raw_call("logout", confirm=True)["result"]
    assert reply["isError"] and "Refusing logout" in json.dumps(reply), reply
    assert fake_events() == before
    print("PASS guard: logout refused with confirm=true and opt-in absent; fake untouched")


def send(proxy):
    before = len(fake_events())
    reply = proxy.call("send_message", chat_ref="user:424242", text="Synthetic verifier send", parse_mode=None)
    events = fake_events()[before:]
    assert reply["id"] == 701 and reply["raw_text"] == "Synthetic verifier send", reply
    assert [event for event in events if event["event"] == "send"] == [{
        "event": "send", "pid": backend_pid(proxy), "user_id": 424242, "text": reply["raw_text"]}]
    print("PASS send: message 701 and exactly one fake send; no Telegram connection")


def backend_pid(proxy):
    pid = int((STATE / "backend.lock").read_text())
    assert pid in children(proxy.proc.pid), f"Backend {pid} is outside the proxy child set"
    return pid


def recovery(proxy):
    old = backend_pid(proxy)
    wedge = STATE / "wedge"
    before = len(fake_events())
    wedge.touch()
    try:
        started = time.monotonic()
        reply = proxy.raw_call("get_me")
        elapsed = time.monotonic() - started
        assert ("error" in reply or reply["result"].get("isError")) and elapsed < 12, reply
        assert any(event["event"] == "wedge" for event in fake_events()[before:])
        print(f"PASS wedge timeout: matched error in {elapsed:.2f}s; fake entered wedge")
        try:
            wait_until(lambda: any(event["event"] == "disconnect" for event in fake_events()[before:]),
                       timeout=8)
        except AssertionError:
            print("FAIL sender self-heal: no client disconnect while the fake was wedged")
    finally:
        wedge.unlink()
    assert proxy.call("get_me")["username"] == "verification_stub"
    events = fake_events()[before:]
    lifecycle = [(event["event"], event.get("offset")) for event in events
                 if event["event"] in {"connect", "disconnect"}]
    healed = (backend_pid(proxy) == old and lifecycle == [("disconnect", 0), ("connect", None)])
    print(f"{'PASS' if healed else 'FAIL'} sender self-heal: same-backend serialized client reset, lifecycle={lifecycle}")

    with_pidfd_restart(proxy, old)
    assert healed, "Wedged sender did not reset in-process with its offset cleared"


def with_pidfd_restart(proxy, old):
    fd = os.pidfd_open(old)
    try:
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    finally:
        os.close(fd)
    wait_until(lambda: Path(f"/proc/{old}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
               if Path(f"/proc/{old}/stat").exists() else True)
    assert proxy.call("get_me")["username"] == "verification_stub"
    new = backend_pid(proxy)
    assert new != old
    print(f"PASS backend restart: {old} -> {new}; same stdio connection")


def legacy():
    with serve("legacy", direct=True) as direct:
        started = time.monotonic()
        direct.ready()
        time.sleep(max(0, 11 - (time.monotonic() - started)))
        with serve("stale-proxy") as stale:
            # Close a registered proxy abruptly and reap it, leaving its registry file.
            stale.ready()
            registry = STATE / "config/run/proxies"
            entry = registry / str(stale.proc.pid)
            assert entry.exists()
            stale.proc.kill()
            stale.proc.wait(timeout=5)
            assert entry.exists()
        with serve("sweeping-proxy", legacy=direct, cleanup=True) as proxy:
            proxy.ready()
            assert direct.proc.wait(timeout=5) == -signal.SIGTERM
            assert not entry.exists()
            print("PASS legacy: owned aged direct serve retired; dead proxy registry entry pruned")


def configure_suite():
    # These storage tests still exercise encryption, replacement and cleanup.
    from codex_telegram import session_store
    session_store.SESSION_FILE_NAME = "synthetic-session-fixture"
    import pytest

    return pytest.main(["-c", "telegram/mcp_server/pyproject.toml", "--override-ini", "addopts=",
                        "-q", "--basetemp", str(STATE / "p"),
                        "telegram/mcp_server/tests", "tests/telegram_mcp"])


def main():
    install()
    # Adopt only our own orphaned subprocesses after their proxies exit.
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Could not become a Linux child subreaper")
    os.environ["VERIFY_SUPERVISOR_PID"] = str(PID)
    site = Path(sysconfig.get_path("purelib"))
    (site / "verification.pth").write_text(f"{SCRIPTS}\nimport isolation; isolation.startup()\n")
    results = []
    try:
        if MODE == "suite":
            return configure_suite()
        checks = {"doctor": doctor, "read": read, "guard": guard, "send": send, "recovery": recovery}
        if MODE != "legacy":
            with serve("shared") as proxy:
                proxy.ready()
                for name, check in checks.items():
                    if MODE not in {name, "all"}:
                        continue
                    try:
                        check(proxy)
                    except Exception as exc:
                        print(f"FAIL {name}: {exc}", flush=True)
                        results.append(name)
        if MODE in {"legacy", "all"}:
            legacy()
        return int(bool(results))
    finally:
        for pid in children(PID):
            # Direct children cannot have their PIDs recycled before this wait.
            with open_pidfd(pid) as fd:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            os.waitpid(pid, 0)
        assert not children(PID)
        print(f"CLEANUP complete; retained {EVIDENCE}", flush=True)


@contextmanager
def open_pidfd(pid):
    fd = os.pidfd_open(pid)
    try:
        yield fd
    finally:
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
