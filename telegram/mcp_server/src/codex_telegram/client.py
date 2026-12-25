from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
import functools
import os
from pathlib import Path
import time
from typing import ParamSpec, TypeVar

from telethon import TelegramClient, errors, functions
from telethon.network import mtprotostate as _mtprotostate
from telethon.sessions import StringSession

from . import __version__
from .proxy import mtproxy_client_kwargs
from .session_store import MissingSessionError, load_session

# --- Telethon time-offset guard (root cause of the 2026-11 "MCP timeouts") ---
# Telethon learns a clock offset from the msg_id of the first BadServerSalt it
# sees on a connection (silently, only while the offset is still 0) and then
# keeps it for the life of the client: MTProtoState.reset() on reconnect does
# not clear it. Through our MTProxy the connection drops every ~20-60s, and a
# stale first message after a reconnect poisoned the offset to <= -30s. From
# then on every server reply is "a very new message, ignoring", followed by
# "Too many messages had to be ignored consecutively": RPC results (uploaded
# parts, get_history, ...) never resolve, so every tool call hangs until the
# MCP host gives up with -32001. The box clock is kvm-clock/NTP accurate, so
# refuse implausible offsets instead of trusting one stale packet.
MAX_TRUSTED_TIME_OFFSET_SECONDS = float(os.getenv("CODEX_TELEGRAM_MAX_TIME_OFFSET", "20"))
_original_update_time_offset = _mtprotostate.MTProtoState.update_time_offset


def _guarded_update_time_offset(self, correct_msg_id):
    candidate = (correct_msg_id >> 32) - int(time.time())
    if abs(candidate) > MAX_TRUSTED_TIME_OFFSET_SECONDS:
        self._log.warning(
            "codex-telegram: refusing implausible time offset %ds from msg_id %d "
            "(keeping %ds; local clock is trusted, see client.py)",
            candidate,
            correct_msg_id,
            self.time_offset,
        )
        return self.time_offset
    return _original_update_time_offset(self, correct_msg_id)


if not getattr(_mtprotostate.MTProtoState.update_time_offset, "_codex_guarded", False):
    _guarded_update_time_offset._codex_guarded = True  # type: ignore[attr-defined]
    _mtprotostate.MTProtoState.update_time_offset = _guarded_update_time_offset


# --- Fast MTProxy obfuscation ---
# Telethon's AESModeCTR (used for every byte through an MTProxy) is pure-Python
# pyaes: ~230ms per 128KB, which blocks the event loop and caps the link far
# below what the network can do. Swap in OpenSSL via `cryptography` (already a
# dependency); CTR is a stream so one stateful encryptor per direction matches
# pyaes semantics exactly.
try:
    from cryptography.hazmat.primitives.ciphers import Cipher as _Cipher
    from cryptography.hazmat.primitives.ciphers import algorithms as _algorithms
    from cryptography.hazmat.primitives.ciphers import modes as _modes
    from telethon.crypto import aesctr as _aesctr

    class _FastAESModeCTR:
        def __init__(self, key, iv):
            assert isinstance(key, bytes) and isinstance(iv, bytes) and len(iv) == 16
            self._ctx = _Cipher(_algorithms.AES(key), _modes.CTR(iv)).encryptor()

        def encrypt(self, data):
            return self._ctx.update(data)

        def decrypt(self, data):
            return self._ctx.update(data)

    if os.getenv("CODEX_TELEGRAM_FAST_CTR", "1") != "0":
        _aesctr.AESModeCTR = _FastAESModeCTR
        import telethon.crypto as _tl_crypto
        import telethon.network.connection.tcpmtproxy as _tcpmtproxy

        _tl_crypto.AESModeCTR = _FastAESModeCTR
        _tcpmtproxy.AESModeCTR = _FastAESModeCTR
except Exception:  # pragma: no cover - fall back to Telethon's pure-Python CTR
    pass


P = ParamSpec("P")
R = TypeVar("R")

_client: TelegramClient | None = None
_client_lock = asyncio.Lock()
_last_client_verify_monotonic = 0.0
# Number of media transfers currently using the shared client. While > 0 the
# periodic GetNearestDc health probe is skipped: its 5s timeout queues behind
# upload parts on a slow MTProxy link, "fails", and used to disconnect the
# client mid-upload (seen as Disconnecting/Connecting + a dead send).
_active_transfers = 0

CONNECTION_VERIFY_INTERVAL_SECONDS = 30.0
CONNECTION_VERIFY_TIMEOUT_SECONDS = 5.0
DIALOG_CACHE_TTL_SECONDS = 60.0
DIALOG_CACHE_ATTR = "_codex_telegram_dialog_cache"
DEFAULT_TAKEOUT_KWARGS = {
    "users": True,
    "chats": True,
    "megagroups": True,
    "channels": True,
}


# Media uploads over flaky links (observed with MTProxy) can drop mid-transfer
# with BrokenPipe/ConnectionReset, after which Telethon reconnect-loops and the
# original request never resolves. Host MCP clients then kill the stream with
# -32001 before any tool error returns (seen at ~60–140s). Retry the whole
# upload on a fresh connection, but keep the total wall-clock budget under
# UPLOAD_TOTAL_BUDGET_SECONDS so TelegramUploadError reaches the caller as a
# real tool error instead of a host timeout.
UPLOAD_ATTEMPTS = 2
UPLOAD_RETRY_BACKOFF_SECONDS = (1.0,)
UPLOAD_BASE_TIMEOUT_SECONDS = 20.0
UPLOAD_MIN_BYTES_PER_SECOND = 128 * 1024
UPLOAD_MAX_ATTEMPT_TIMEOUT_SECONDS = 40.0
UPLOAD_TOTAL_BUDGET_SECONDS = 70.0


class TelegramUploadError(RuntimeError):
    """Raised when a media upload keeps failing on connection errors.

    Subclasses RuntimeError so FastMCP stringifies it like other tool errors;
    the message carries attempt/file details so MCP callers can tell a flaky
    transfer from a bad request.
    """

    def __init__(self, *, tool_name: str, file_path: Path, attempts: int, last_error: BaseException):
        self.tool_name = tool_name
        self.attempts = attempts
        super().__init__(
            f"{tool_name}: upload of {file_path.name} failed after {attempts} attempts "
            f"({type(last_error).__name__}: {last_error}). The Telegram connection "
            "dropped mid-transfer each time; check the network/proxy and retry."
        )


def _upload_timeout_seconds(file_path: Path) -> float:
    """Per-attempt stall timeout, scaled with size and capped for host MCP waits."""
    size = file_path.stat().st_size
    scaled = UPLOAD_BASE_TIMEOUT_SECONDS + size / UPLOAD_MIN_BYTES_PER_SECOND
    return min(scaled, UPLOAD_MAX_ATTEMPT_TIMEOUT_SECONDS)


async def upload_with_retry(
    do_upload: Callable[[TelegramClient], Awaitable[R]],
    *,
    file_path: Path,
    tool_name: str,
    client: TelegramClient | None = None,
) -> R:
    """Run ``do_upload(client)`` with retries on connection drops and stalls.

    Each failed attempt discards the shared client so the next attempt starts
    from a fresh connection instead of a reconnect-looping one. Non-connection
    errors (FloodWait, bad arguments, ...) propagate immediately. The whole
    loop is bounded by ``UPLOAD_TOTAL_BUDGET_SECONDS`` so a dead proxy returns
    ``TelegramUploadError`` before the MCP host cancels the stream.
    """
    per_attempt = _upload_timeout_seconds(file_path)
    deadline = time.monotonic() + UPLOAD_TOTAL_BUDGET_SECONDS
    last_error: BaseException | None = None
    attempts_used = 0
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempts_used = attempt
        try:
            if client is None:
                # Shielded: a connect cancelled halfway could leave a second live
                # client on this session.
                client = await asyncio.wait_for(asyncio.shield(get_client()), timeout=remaining)
                remaining = deadline - time.monotonic()
            return await asyncio.wait_for(
                do_upload(client),
                timeout=min(per_attempt, remaining),
            )
        except (ConnectionError, TimeoutError) as exc:
            last_error = exc
            client = None
            await _discard_client()
            if attempt < UPLOAD_ATTEMPTS:
                backoff = UPLOAD_RETRY_BACKOFF_SECONDS[
                    min(attempt - 1, len(UPLOAD_RETRY_BACKOFF_SECONDS) - 1)
                ]
                # Don't sleep past the budget; fall through to the error.
                if time.monotonic() + backoff >= deadline:
                    break
                await asyncio.sleep(backoff)
    assert last_error is not None
    raise TelegramUploadError(
        tool_name=tool_name,
        file_path=file_path,
        attempts=attempts_used,
        last_error=last_error,
    ) from last_error


class TelegramFloodWaitError(RuntimeError):
    """RuntimeError that preserves Telegram FloodWait metadata.

    Subclasses RuntimeError so existing in-process callers can keep working,
    while carrying `seconds`, `tool_name`, and `attempts` as both attributes
    (for `except TelegramFloodWaitError as exc:` consumers) and a parseable
    suffix in the error message — FastMCP stringifies tool exceptions before
    sending them to the client, so structured attrs alone are not visible
    to MCP callers.
    """

    def __init__(self, *, seconds: int, tool_name: str | None = None, attempts: int = 1):
        self.seconds = seconds
        self.tool_name = tool_name
        self.attempts = attempts
        target = tool_name or "this request"
        super().__init__(
            f"Telegram rate limited {target} for {seconds} seconds. "
            "Wait for the flood window to expire and retry. "
            f"[flood_wait_seconds={seconds} tool_name={tool_name or 'unknown'} "
            f"attempts={attempts}]"
        )


async def list_all_dialogs(client) -> list:
    """Return every dialog for the authenticated account.

    Cached on the client instance for `DIALOG_CACHE_TTL_SECONDS` so repeated
    entity resolution and unread scans don't refetch the full list on every
    call. Replaces the previous `get_dialogs(limit=200)` pattern that
    silently truncated power-user accounts.
    """
    cached = getattr(client, DIALOG_CACHE_ATTR, None)
    if cached is not None:
        fetched_at, dialogs = cached
        if time.monotonic() - fetched_at < DIALOG_CACHE_TTL_SECONDS:
            return dialogs

    dialogs = [dialog async for dialog in client.iter_dialogs()]
    setattr(client, DIALOG_CACHE_ATTR, (time.monotonic(), dialogs))
    return dialogs


def invalidate_dialog_cache(client) -> None:
    if hasattr(client, DIALOG_CACHE_ATTR):
        delattr(client, DIALOG_CACHE_ATTR)


def _build_client(session_string: str, api_id: int, api_hash: str) -> TelegramClient:
    return TelegramClient(
        StringSession(session_string),
        api_id,
        api_hash,
        device_model="Codex Telegram Plugin",
        system_version="Codex",
        app_version=__version__,
        # Otherwise a request that keeps failing ends in a ValueError without the
        # reason. send_jobs needs to see RandomIdDuplicateError.
        raise_last_call_error=True,
        lang_code="en",
        system_lang_code="en",
        **mtproxy_client_kwargs(),
    )


async def _discard_client() -> None:
    global _client, _last_client_verify_monotonic

    if _client:
        try:
            await _client.disconnect()
        except Exception:
            pass
    _client = None
    _last_client_verify_monotonic = 0.0


async def _verify_client_connection(client: TelegramClient) -> None:
    global _last_client_verify_monotonic

    if not client.is_connected():
        raise ConnectionError("Telegram client is disconnected.")

    now = time.monotonic()
    if now - _last_client_verify_monotonic < CONNECTION_VERIFY_INTERVAL_SECONDS:
        return
    if _active_transfers > 0:
        # A transfer is pushing bytes right now; that is proof enough of life.
        return

    try:
        await asyncio.wait_for(
            client(functions.help.GetNearestDcRequest()),
            timeout=CONNECTION_VERIFY_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        await _discard_client()
        raise ConnectionError("Telegram connection is stale.") from exc

    _last_client_verify_monotonic = now


@asynccontextmanager
async def transfer_activity():
    """Mark a media transfer in progress so health probes don't kill it."""
    global _active_transfers
    _active_transfers += 1
    try:
        yield
    finally:
        _active_transfers -= 1


async def get_client() -> TelegramClient:
    global _client, _last_client_verify_monotonic

    # Capture a local reference: the verify call awaits, and a concurrent
    # caller may discard the global `_client` in the meantime.
    client = _client
    if client:
        try:
            await _verify_client_connection(client)
            return client
        except ConnectionError:
            pass

    async with _client_lock:
        client = _client
        if client:
            # Telethon auto-reconnects after an MTProxy drop; during a transfer
            # give it a moment instead of replacing it underneath the upload.
            if _active_transfers > 0:
                for _ in range(30):
                    if client.is_connected() or _client is not client:
                        break
                    await asyncio.sleep(0.5)
            try:
                await _verify_client_connection(client)
                return client
            except ConnectionError:
                pass
            # Never leave the old client's reconnect loop running next to a
            # new one: two live clients on one session is what Telegram
            # punishes with AUTH_KEY_DUPLICATED.
            if _client is client:
                await _discard_client()

        try:
            record = load_session()
        except MissingSessionError as exc:
            # Preserve the storage-layer detail: "encrypted session found but
            # no master key" needs a different remediation than "no session".
            raise RuntimeError(f"Telegram is not authenticated. {exc}") from exc

        client = _build_client(record.session_string, record.api_id, record.api_hash)
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            raise RuntimeError(
                "Stored Telegram session is no longer authorized. "
                "Re-run `python -m codex_telegram login`."
            )

        _client = client
        _last_client_verify_monotonic = time.monotonic()
        return _client


async def disconnect_client() -> None:
    await _discard_client()


@asynccontextmanager
async def get_history_client(
    *,
    use_takeout: bool = False,
    takeout_kwargs: dict | None = None,
):
    client = await get_client()
    if not use_takeout:
        yield client
        return

    options = dict(DEFAULT_TAKEOUT_KWARGS)
    if takeout_kwargs:
        options.update(takeout_kwargs)

    # Telethon raises if a takeout init request is sent while a previous
    # takeout session (opened with finalize=False) is still active. Calling
    # takeout() without scope kwargs reuses the active session instead.
    # Telegram allows one takeout per session, so the active session's scope
    # wins; use end_takeout_session first to start over with a new scope.
    if client.session.takeout_id is not None:
        async with client.takeout(finalize=False) as takeout:
            yield takeout
        return

    try:
        async with client.takeout(finalize=False, **options) as takeout:
            yield takeout
    except errors.TakeoutInitDelayError as exc:
        raise RuntimeError(
            "Telegram takeout could not start yet. "
            f"Wait {exc.seconds} seconds and retry."
        ) from exc


def with_flood_wait(
    func: Callable[P, Awaitable[R]], *, max_sleep_seconds: int = 60
) -> Callable[P, Awaitable[R]]:
    """Convert propagated FloodWaitErrors into structured TelegramFloodWaitErrors.

    Telethon itself auto-sleeps floods up to its `flood_sleep_threshold`
    (60s by default), so with default settings every error reaching this
    wrapper exceeds `max_sleep_seconds` and is re-raised immediately as a
    structured error. The sleep-and-retry branch only engages when the
    client is configured with a lower threshold.
    """

    @functools.wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        attempts = 0
        while True:
            try:
                return await func(*args, **kwargs)
            except errors.FloodWaitError as exc:
                attempts += 1
                if attempts > 1 or exc.seconds > max_sleep_seconds:
                    raise TelegramFloodWaitError(
                        seconds=exc.seconds,
                        tool_name=func.__name__,
                        attempts=attempts,
                    ) from exc
                await asyncio.sleep(exc.seconds)

    return wrapper
