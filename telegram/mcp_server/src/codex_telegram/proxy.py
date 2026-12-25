"""Optional MTProxy transport configured entirely through environment variables.

Some networks (notably hosted agent sandboxes) block direct Telegram MTProto
connections. Telethon can route through an MTProxy instead; setting the three
``TELEGRAM_MTPROXY_*`` variables below switches every client built by this
package onto that proxy without any code or config-file changes. When none of
them are set, connections stay direct and behavior is unchanged.
"""

from __future__ import annotations

import os
from typing import Any

from telethon import connection as tg_connection

MTPROXY_HOST_ENV = "TELEGRAM_MTPROXY_HOST"
MTPROXY_PORT_ENV = "TELEGRAM_MTPROXY_PORT"
MTPROXY_SECRET_ENV = "TELEGRAM_MTPROXY_SECRET"


def _mtproxy_file_values() -> dict[str, str]:
    """Read TELEGRAM_MTPROXY_* from ``$CODEX_TELEGRAM_CONFIG_DIR/mtproxy.env``.

    The file is the single source of truth when present: long-lived stdio
    proxies captured the env at launch, and whichever of them respawns the
    backend must not resurrect a proxy that was swapped out in the file.
    """
    config_dir = os.environ.get("CODEX_TELEGRAM_CONFIG_DIR", "").strip()
    if not config_dir:
        return {}
    path = os.path.join(os.path.expanduser(config_dir), "mtproxy.env")
    values: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.removeprefix("export ").partition("=")
                key = key.strip()
                if key in (MTPROXY_HOST_ENV, MTPROXY_PORT_ENV, MTPROXY_SECRET_ENV):
                    values[key] = value.strip().strip("'\"")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        # Going on without it could mean another proxy, or none at all.
        raise ValueError(f"cannot read the MTProxy settings in {path}: {exc}") from exc
    return values


def mtproxy_client_kwargs() -> dict[str, Any]:
    """Return extra ``TelegramClient`` kwargs when an MTProxy is configured.

    All three variables must be set together. A partial configuration raises
    instead of silently falling back to a direct connection, because the whole
    point of setting them is that the direct path does not work.
    """
    file_values = _mtproxy_file_values()
    if file_values:
        # Keep os.environ in sync so diagnostics (probe_upload_speed) report it.
        os.environ.update(file_values)
    host = file_values.get(MTPROXY_HOST_ENV, os.environ.get(MTPROXY_HOST_ENV, "")).strip()
    port_raw = file_values.get(MTPROXY_PORT_ENV, os.environ.get(MTPROXY_PORT_ENV, "")).strip()
    secret = file_values.get(MTPROXY_SECRET_ENV, os.environ.get(MTPROXY_SECRET_ENV, "")).strip()

    if not (host or port_raw or secret):
        return {}

    if not (host and port_raw and secret):
        raise ValueError(
            f"{MTPROXY_HOST_ENV}, {MTPROXY_PORT_ENV}, and {MTPROXY_SECRET_ENV} "
            "must all be set together to route Telegram through an MTProxy."
        )

    try:
        port = int(port_raw)
    except ValueError as exc:
        raise ValueError(
            f"{MTPROXY_PORT_ENV} must be an integer port, got {port_raw!r}"
        ) from exc

    return {
        "connection": tg_connection.ConnectionTcpMTProxyRandomizedIntermediate,
        "proxy": (host, port, secret),
    }
