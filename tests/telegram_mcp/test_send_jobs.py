from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import types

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
        async def get_messages(self, entity, **kw):
            return []

        async def send_file(self, entity, handle, **kw):
            sends.append(kw)
            return SimpleNamespace(id=42)

    async def get_client():
        return FakeClient()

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


def _sent(message_id: int, size: int):
    return SimpleNamespace(id=message_id, out=True, document=SimpleNamespace(size=size))


async def _run_with_failing_first_send(tmp_path, monkeypatch, *, delivered: bool, schedule=None):
    """The first send raises; ``delivered`` says whether Telegram got it anyway."""
    path = _file(tmp_path, 1000)
    chat = [_sent(7, 1000)]  # an older, unrelated file of the same size
    sends = []

    async def fake_upload(p, job):
        return types.InputFile(1, 1, "v.mp4", "")

    class FakeClient:
        async def get_messages(self, entity, *, limit, scheduled):
            assert scheduled is bool(schedule)
            return list(chat)

        async def send_file(self, entity, handle, **kw):
            sends.append(kw)
            message = _sent(8 + len(chat), 1000)
            if len(sends) == 1:
                if delivered:
                    chat.append(message)
                raise ConnectionResetError("drop")
            chat.append(message)
            return message

    async def get_client():
        return FakeClient()

    monkeypatch.setattr(send_jobs, "parallel_upload", fake_upload)
    monkeypatch.setattr(send_jobs, "get_client", get_client)
    monkeypatch.setattr("codex_telegram.helpers.message_to_dict", lambda m: {"id": m.id})
    job, _ = send_jobs.start_send_job(
        entity="ent",
        chat_ref="user:1",
        path=path,
        caption=None,
        kind="video",
        send_kwargs={"schedule": schedule},
    )
    await asyncio.wait_for(job.done_event.wait(), 2)
    assert job.status == "done", job.error
    assert job.message_id == chat[-1].id != 7
    return job, sends


async def test_failed_send_is_retried_despite_an_older_similar_file(tmp_path, monkeypatch):
    job, sends = await _run_with_failing_first_send(tmp_path, monkeypatch, delivered=False)
    assert len(sends) == 2 and not job.recovered_existing


@pytest.mark.parametrize("schedule", [None, datetime(2027, 1, 1, tzinfo=timezone.utc)])
async def test_send_that_arrived_anyway_is_not_repeated(tmp_path, monkeypatch, schedule):
    job, sends = await _run_with_failing_first_send(
        tmp_path, monkeypatch, delivered=True, schedule=schedule
    )
    assert len(sends) == 1 and job.recovered_existing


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
