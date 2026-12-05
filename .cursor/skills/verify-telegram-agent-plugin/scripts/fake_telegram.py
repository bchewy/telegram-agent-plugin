"""Replace only the Telegram client factory and stored credential lookup."""

import asyncio
import json
import os
from pathlib import Path
import signal
from types import SimpleNamespace

from telethon import functions, types
from codex_telegram import client, legacy_serve

STATE = Path(os.environ["VERIFY_STATE"])
EVIDENCE = Path(os.environ["VERIFY_EVIDENCE"])
PEER = types.PeerUser(424242)


def record(event, **data):
    with (EVIDENCE / "fake.jsonl").open("a") as stream:
        stream.write(json.dumps({"event": event, "pid": os.getpid(), **data}) + "\n")


class FakeTelegram:
    def __init__(self):
        self.connected = False
        self.released = asyncio.Event()
        self._sender = SimpleNamespace(_state=SimpleNamespace(time_offset=-12345, _ignore_count=9))

    async def connect(self):
        self.connected = True
        record("connect")

    def is_connected(self):
        return self.connected

    async def is_user_authorized(self):
        return True

    async def disconnect(self):
        record("disconnect", offset=self._sender._state.time_offset)
        self.connected = False
        self.released.set()

    async def maybe_wedge(self):
        if (STATE / "wedge").exists():
            record("wedge")
            await self.released.wait()
            raise asyncio.CancelledError

    async def __call__(self, request):
        if not isinstance(request, functions.help.GetNearestDcRequest):
            raise AssertionError(f"Unexpected fake RPC: {type(request).__name__}")
        await self.maybe_wedge()
        return types.NearestDc(nearest_dc=1, country="ZZ", this_dc=1)

    async def get_me(self):
        await self.maybe_wedge()
        return types.User(id=PEER.user_id, first_name="Verifier", username="verification_stub")

    async def get_entity(self, ref):
        return PEER

    async def iter_dialogs(self):
        yield SimpleNamespace(
            entity=types.User(id=PEER.user_id, first_name="Synthetic peer"),
            title="Synthetic peer", unread_count=0, unread_mentions_count=0,
            pinned=False, folder_id=None, draft=None, message=None,
        )

    async def get_messages(self, entity, **kwargs):
        return [self.message(700, "Synthetic chat history")]

    async def send_message(self, entity, text, **kwargs):
        record("send", user_id=entity.user_id, text=text)
        return self.message(701, text)

    async def log_out(self):
        record("unexpected logout")
        raise AssertionError("Logout reached the fake")

    @staticmethod
    def message(message_id, text):
        return types.Message(id=message_id, peer_id=PEER, message=text)


def install_fake():
    client.load_session = lambda: SimpleNamespace(session_string="", api_id=0, api_hash="")
    client._build_client = lambda *_: FakeTelegram()

    # The product discovers legacy candidates. Expose only our retained pidfd's
    # fixture to that logic, and route the resulting SIGTERM through the pidfd.
    fd_text = os.environ.get("VERIFY_LEGACY_PIDFD")
    pid = int(os.environ.get("VERIFY_LEGACY_PID", "0"))
    read_cmdline = legacy_serve._read_cmdline

    class ScopedOS:
        def __getattr__(self, name):
            return getattr(os, name)

        def kill(self, target, sig):
            if fd_text is None or target != pid or sig != signal.SIGTERM:
                raise ProcessLookupError("Outside verification signal scope")
            signal.pidfd_send_signal(int(fd_text), sig)

    legacy_serve._read_cmdline = lambda target: read_cmdline(target) if target == pid else None
    legacy_serve.os = ScopedOS()
