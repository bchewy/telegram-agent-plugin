from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import TelegramClient, errors, types
from telethon.sessions import StringSession

from codex_telegram import send_cli, send_jobs
from codex_telegram.tools import media


class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self, *_a, **_k):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    send_jobs._jobs.clear()
    send_jobs._by_key.clear()
    send_jobs._send_lock = None
    real_sleep = asyncio.sleep

    async def fast_sleep(seconds, result=None):
        return await real_sleep(0, result)

    monkeypatch.setattr(send_jobs.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(send_jobs, "_journal", lambda *a, **k: None)


def _file(tmp_path: Path, size: int) -> Path:
    p = tmp_path / "v.mp4"
    p.write_bytes(b"x" * size)
    return p


async def test_parallel_upload_retries_only_failed_parts(tmp_path, monkeypatch):
    path = _file(tmp_path, send_jobs.PART_SIZE * 5 + 10)
    path.write_bytes(bytes(i // send_jobs.PART_SIZE for i in range(path.stat().st_size)))
    monkeypatch.delattr(send_jobs.os, "pread", raising=False)  # missing on Windows
    seen = []
    failed_once = set()

    async def fake_client(req):
        idx = req.file_part
        if idx == 2 and idx not in failed_once:
            failed_once.add(idx)
            raise ConnectionResetError("drop")
        assert set(req.bytes) == {idx}
        seen.append(idx)
        return True

    async def get_client():
        return fake_client

    monkeypatch.setattr(send_jobs, "get_client", get_client)
    job = SimpleNamespace(parts_total=0, parts_done=0, bytes_uploaded=0, part_retries=0)
    handle = await send_jobs.parallel_upload(path, job)
    assert isinstance(handle, types.InputFile)
    assert sorted(seen) == [0, 1, 2, 3, 4, 5]
    assert job.part_retries == 1
    assert job.bytes_uploaded == path.stat().st_size


async def test_slow_send_returns_job_and_duplicate_attaches(tmp_path, monkeypatch):
    path = _file(tmp_path, 1000)
    gate = asyncio.Event()
    sends = []

    async def fake_upload(p, job):
        job.bytes_uploaded = job.size
        await gate.wait()
        return types.InputFile(1, 1, "v.mp4", "")

    class FakeClient:
        pass

    async def send_uploaded(client, entity, handle, **kw):
        sends.append(kw)
        return SimpleNamespace(id=42)

    async def get_client():
        return FakeClient()

    monkeypatch.setattr(send_jobs, "_send_uploaded", send_uploaded)
    monkeypatch.setattr(send_jobs, "parallel_upload", fake_upload)
    monkeypatch.setattr(send_jobs, "get_client", get_client)
    monkeypatch.setattr(media, "get_client", get_client)
    async def resolve_entity(c, r):
        return "ent"

    monkeypatch.setattr(media, "resolve_entity", resolve_entity)
    monkeypatch.setattr(media, "peer_ref", lambda e: "user:1")
    monkeypatch.setattr(media, "resolve_upload_path", lambda *a, **k: (path, None))
    monkeypatch.setattr(media, "SYNC_SEND_WAIT_SECONDS", 0.05)
    import codex_telegram.helpers as helpers

    monkeypatch.setattr(helpers, "message_to_dict", lambda m: {"id": m.id})

    mcp = _FakeMCP()
    media.register(mcp)
    first = await mcp.tools["send_video"](chat_ref="me", file_path=str(path), caption="hi")
    assert first["status"] == "uploading" and first["job_id"]
    again = await mcp.tools["send_video"](chat_ref="me", file_path=str(path), caption="hi")
    assert again["job_id"] == first["job_id"] and again["deduplicated"] is True
    gate.set()
    job = send_jobs.get_job(first["job_id"])
    await asyncio.wait_for(job.done_event.wait(), 2)
    assert job.status == "done" and job.message_id == 42
    assert len(sends) == 1 and sends[0]["supports_streaming"] is True

    # start_media_send leaves out the schedule, but asks for the same send.
    status = await mcp.tools["start_media_send"](chat_ref="me", file_path=str(path), caption="hi")
    assert status["job_id"] == job.job_id and status["deduplicated"] is True
    assert status["status"] == "done" and status["message_id"] == 42


async def test_same_file_with_other_send_options_is_not_a_duplicate(tmp_path, monkeypatch):
    path = _file(tmp_path, 1000)

    async def run_job(job, *_args):
        job.status = "done"

    monkeypatch.setattr(send_jobs, "_run_job", run_job)

    def start(**send_kwargs):
        return send_jobs.start_send_job(
            entity="ent",
            chat_ref="user:1",
            path=path,
            caption="hi",
            kind="video",
            send_kwargs=send_kwargs,
        )

    first, _ = start(reply_to=1, schedule=None)
    same, created = start(reply_to=1, schedule=None)
    assert same is first and not created
    assert start(reply_to=2, schedule=None)[1]
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000))
    assert start(reply_to=1, schedule=None)[1]
    assert start(reply_to=1, schedule=datetime(2027, 1, 1, tzinfo=timezone.utc))[1]


class _FakeTelegram:
    """Refuses a ``random_id`` it already has, as Telegram does."""

    def __init__(self, monkeypatch, *, lost: int = 0, unanswered: int = 0):
        self.chat = [SimpleNamespace(id=7)]
        self.random_ids = []
        self.accepted = set()
        self.lost = lost  # sends that never arrive
        self.unanswered = unanswered  # sends that arrive although the caller sees an error

        async def get_client():
            return self

        async def fake_upload(p, job):
            return types.InputFile(1, 1, "v.mp4", "")

        monkeypatch.setattr(send_jobs, "parallel_upload", fake_upload)
        monkeypatch.setattr(send_jobs, "get_client", get_client)
        monkeypatch.setattr(send_jobs, "_send_uploaded", self.send)
        monkeypatch.setattr("codex_telegram.helpers.message_to_dict", lambda m: {"id": m.id})

    async def send(self, client, entity, handle, *, random_id, **kw):
        self.random_ids.append(random_id)
        if random_id in self.accepted:
            raise errors.RandomIdDuplicateError(None)
        if self.lost:
            self.lost -= 1
            raise ConnectionResetError("drop")
        self.accepted.add(random_id)
        message = SimpleNamespace(id=self.chat[-1].id + 1)
        self.chat.append(message)
        if self.unanswered:
            self.unanswered -= 1
            raise ConnectionResetError("drop")
        return message


async def _send(tmp_path, schedule=None):
    path = tmp_path / "v.mp4"
    if not path.exists():
        _file(tmp_path, 1000)
    job, _ = send_jobs.start_send_job(
        entity="ent",
        chat_ref="user:1",
        path=path,
        caption=None,
        kind="video",
        send_kwargs={"schedule": schedule},
    )
    await asyncio.wait_for(job.done_event.wait(), 2)
    return job


async def test_lost_send_is_retried(tmp_path, monkeypatch):
    telegram = _FakeTelegram(monkeypatch, lost=1)
    job = await _send(tmp_path)
    assert job.status == "done" and job.message_id == 8
    assert len(telegram.random_ids) == 2 and len(set(telegram.random_ids)) == 1
    assert not job.recovered_existing


@pytest.mark.parametrize("schedule", [None, datetime(2027, 1, 1, tzinfo=timezone.utc)])
async def test_send_that_arrived_anyway_is_not_repeated(tmp_path, monkeypatch, schedule):
    telegram = _FakeTelegram(monkeypatch, unanswered=1)
    job = await _send(tmp_path, schedule)
    assert job.status == "done" and job.recovered_existing
    assert job.message_id is None and "look in the chat" in job.public()["note"]
    assert [m.id for m in telegram.chat] == [7, 8]


async def test_starting_a_failed_send_again_cannot_send_it_twice(tmp_path, monkeypatch):
    telegram = _FakeTelegram(monkeypatch, unanswered=1)
    real_send = telegram.send

    async def always_dropped(*args, **kwargs):
        try:
            await real_send(*args, **kwargs)
        except errors.RandomIdDuplicateError:
            pass
        raise ConnectionResetError("drop")

    monkeypatch.setattr(send_jobs, "_send_uploaded", always_dropped)
    failed = await _send(tmp_path)
    assert failed.status == "failed" and "may have arrived" in failed.error

    monkeypatch.setattr(send_jobs, "_send_uploaded", real_send)
    again = await _send(tmp_path)
    assert again is not failed and again.status == "done" and again.recovered_existing
    assert [m.id for m in telegram.chat] == [7, 8]


async def test_repeating_a_send_much_later_sends_again(tmp_path, monkeypatch):
    telegram = _FakeTelegram(monkeypatch)
    first = await _send(tmp_path)
    assert await _send(tmp_path) is first
    first.finished_at -= send_jobs.DEDUPLICATE_SECONDS
    assert (await _send(tmp_path)).message_id == 9
    assert len(set(telegram.random_ids)) == 2


async def test_file_changed_while_queued_is_not_sent(tmp_path, monkeypatch):
    telegram = _FakeTelegram(monkeypatch)
    path = _file(tmp_path, 1000)
    async with send_jobs._lock():  # another send is running
        sending = asyncio.create_task(_send(tmp_path))
        while not send_jobs._jobs:
            await asyncio.sleep(0)
        path.write_bytes(b"something else")
    job = await sending
    assert job.status == "failed" and "file changed" in job.error
    assert telegram.random_ids == []


async def test_cancel_all_stops_waiting_sends(tmp_path, monkeypatch):
    telegram = _FakeTelegram(monkeypatch)
    async with send_jobs._lock():
        waiting = asyncio.create_task(_send(tmp_path))
        while not send_jobs._jobs:
            await asyncio.sleep(0)
        await send_jobs.cancel_all()
    assert (await waiting).status == "failed"
    assert telegram.random_ids == [] and not send_jobs._by_key


async def test_send_request_matches_telethons_own(tmp_path):
    """``_send_uploaded`` relies on Telethon internals, so compare it with ``send_file``."""

    class OfflineClient(TelegramClient):
        async def __call__(self, request, *args, **kwargs):
            self.request = request
            message = types.Message(
                id=5, peer_id=types.PeerUser(1), date=None, message="", out=True
            )
            return types.Updates(
                [types.UpdateMessageID(5, request.random_id), types.UpdateNewMessage(message, 1, 1)],
                [], [], None, 0,
            )

    client = OfflineClient(StringSession(), 1, "x")
    entity = types.InputPeerUser(1, 2)
    handle = types.InputFile(1, 1, "v.mp4", "")
    for options in (
        {"supports_streaming": True, "reply_to": 3, "silent": True},
        {"force_document": True, "schedule": datetime(2027, 1, 1, tzinfo=timezone.utc)},
        {"voice_note": True, "silent": False, "reply_to": None},
    ):
        for caption in (None, "**bold** text"):
            sent = {
                "caption": caption,
                "attributes": [types.DocumentAttributeFilename("v.mp4")],
                "mime_type": "video/mp4",
                **options,
            }
            await client.send_file(entity, handle, **sent)
            expected = client.request.to_dict()
            message = await send_jobs._send_uploaded(client, entity, handle, random_id=77, **sent)
            assert message.id == 5
            assert client.request.to_dict() == {**expected, "random_id": 77}


async def test_cli_resolves_a_relative_path_before_calling_the_backend(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = []

    class FakeRelay:
        async def ensure_backend(self):
            pass

    async def call(relay, name, arguments, req_id):
        calls.append(arguments)
        return {"job_id": "a", "status": "done"}

    monkeypatch.setattr(send_cli, "Relay", FakeRelay)
    monkeypatch.setattr(send_cli, "_call", call)
    await send_cli.send_media("me", "./clip.mp4", None, "video", 1, True)
    assert calls[0]["file_path"] == str(tmp_path.resolve() / "clip.mp4")


async def test_cli_wait_limit_covers_a_stuck_status_request(monkeypatch):
    class FakeRelay:
        async def ensure_backend(self):
            pass

    async def call(relay, name, arguments, req_id):
        if name == "get_send_job":
            await asyncio.Future()
        return {"job_id": "a", "status": "uploading"}

    monkeypatch.setattr(send_cli, "Relay", FakeRelay)
    monkeypatch.setattr(send_cli, "_call", call)
    job = await asyncio.wait_for(send_cli.send_media("me", "clip.mp4", None, "video", 0.05, True), 2)
    assert job["job_id"] == "a" and "still runs" in job["cli_note"]
