#!/usr/bin/env python3
"""Install this plugin in real agent clients and check that its MCP server starts.

For each client this adds the repository as a marketplace, installs the plugin
from it, and has the client itself start the MCP server and complete the
handshake. No model is called and no client login is needed. Every client gets a
throwaway home directory, so real accounts, sessions and settings stay untouched.

    python3 tests/clients/smoke.py                # every client on PATH
    python3 tests/clients/smoke.py claude grok    # these ones, and fail if missing
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MARKETPLACE = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())
PLUGIN = MARKETPLACE["plugins"][0]["name"]
SELECTOR = f"{PLUGIN}@{MARKETPLACE['name']}"
SERVER = next(iter(json.loads((REPO / PLUGIN / "mcp.json").read_text())["mcpServers"]))
TIMEOUT_SECONDS = 180


def run(env: dict, cwd: Path, *command: str) -> str:
    result = subprocess.run(
        command, env=env, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"{' '.join(command)} exited {result.returncode}\n{result.stdout}{result.stderr}"
        )
    return result.stdout


def json_lines(env: dict, cwd: Path, *command: str):
    """Yield (process, message) for each JSON line; the process dies with the generator."""
    process = subprocess.Popen(
        command,
        env=env,
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    timer = threading.Timer(TIMEOUT_SECONDS, process.kill)
    timer.start()
    try:
        yield process, None
        for line in process.stdout:
            if line.startswith("{"):
                yield process, json.loads(line)
    finally:
        timer.cancel()
        process.terminate()
        process.wait(timeout=20)


def check_claude(env: dict, cwd: Path) -> str:
    config = Path(env["HOME"]) / ".claude"
    config.mkdir()
    env["CLAUDE_CONFIG_DIR"] = str(config)
    run(env, cwd, "claude", "plugin", "validate", str(REPO / PLUGIN))
    run(env, cwd, "claude", "plugin", "marketplace", "add", str(REPO))
    run(env, cwd, "claude", "plugin", "install", SELECTOR)
    # Claude Code only starts MCP servers in a folder the user trusts.
    settings = config / ".claude.json"
    state = json.loads(settings.read_text()) if settings.exists() else {}
    state.setdefault("projects", {})[str(cwd)] = {"hasTrustDialogAccepted": True}
    settings.write_text(json.dumps(state))
    listing = run(env, cwd, "claude", "mcp", "list")
    line = next((l for l in listing.splitlines() if f"plugin:{PLUGIN}:{SERVER}" in l), listing)
    if "Connected" not in line:
        raise RuntimeError(line.strip())
    return "connected"


def check_codex(env: dict, cwd: Path) -> str:
    home = Path(env["HOME"]) / ".codex"
    home.mkdir()
    env["CODEX_HOME"] = str(home)
    run(env, cwd, "codex", "plugin", "marketplace", "add", str(REPO))
    run(env, cwd, "codex", "plugin", "add", SELECTOR)

    def send(process, **message) -> None:
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()

    for process, message in json_lines(env, cwd, "codex", "app-server"):
        if message is None:
            client = {"name": "plugin-smoke", "version": "1"}
            send(process, id=1, method="initialize", params={"clientInfo": client})
        elif message.get("id") == 1:
            send(process, method="initialized")
            send(process, id=2, method="mcpServerStatus/list", params={})
        elif message.get("id") == 2:
            servers = {s["name"]: s for s in message.get("result", {}).get("data", [])}
            tools = servers.get(SERVER, {}).get("tools")
            if not tools:
                raise RuntimeError(f"{SERVER} listed no tools: {message}")
            return f"connected, {len(tools)} tools"
    raise RuntimeError("codex app-server exited without reporting MCP status")


def check_grok(env: dict, cwd: Path) -> str:
    env["GROK_HOME"] = str(Path(env["HOME"]) / ".grok")
    run(env, cwd, "grok", "plugin", "validate", str(REPO / PLUGIN))
    run(env, cwd, "grok", "plugin", "marketplace", "add", str(REPO))
    run(env, cwd, "grok", "plugin", "install", PLUGIN, "--trust")
    # Exits non-zero, with the reason, when the handshake fails.
    report = run(env, cwd, "grok", "mcp", "doctor", SERVER)
    tools = re.search(r"(\d+) tools?\b", report)
    if not tools:
        raise RuntimeError(f"no tool count in:\n{report}")
    return f"connected, {tools.group(1)} tools"


CHECKS = {"claude": check_claude, "codex": check_codex, "grok": check_grok}


def client_env(home: Path) -> dict:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CLAUDE", "CODEX", "GROK", "TELEGRAM_", "TG_", "WHATSAPP_"))
    }
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True)
    env.update(
        HOME=str(home),
        UV_CACHE_DIR=uv_cache.stdout.strip(),
        # Never touch a real session: the server must start without one.
        CODEX_TELEGRAM_CONFIG_DIR=str(home / "tg"),
        CODEX_TELEGRAM_LEGACY_CLEANUP="0",
        WHATSAPP_BRIDGE_AUTO_START="0",
    )
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        env.pop(name, None)
    return env


def stop_telegram_backend(home: Path) -> None:
    """The Telegram backend outlives its client on purpose; stop the one we caused."""
    try:
        os.kill(int((home / "tg" / "run" / "backend.lock").read_text()), signal.SIGTERM)
    except (OSError, ValueError):
        return
    time.sleep(1)


def main() -> int:
    wanted = sys.argv[1:]
    unknown = set(wanted) - set(CHECKS)
    if unknown:
        print(f"unknown client(s): {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    failed = False
    for name in wanted or CHECKS:
        if shutil.which(name) is None:
            print(f"{'FAIL' if wanted else 'skip'} {name}: not on PATH")
            failed = failed or bool(wanted)
            continue
        # A short path: unix socket paths are limited to about 100 characters.
        # Resolved, because on macOS /tmp is a link and Claude trusts the real path.
        home = Path(tempfile.mkdtemp(prefix="smoke-", dir="/tmp")).resolve()
        try:
            workdir = home / "project"
            workdir.mkdir()
            print(f"ok   {name}: {CHECKS[name](client_env(home), workdir)}", flush=True)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            print(f"FAIL {name}: {exc}", flush=True)
            failed = True
        finally:
            stop_telegram_backend(home)
            shutil.rmtree(home, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
