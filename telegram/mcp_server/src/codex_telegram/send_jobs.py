"""Background media sends: parallel, per-part-retried uploads tracked by job id.

Why this exists (2026-11-18): every media send went through Telethon's
``send_file``, which uploads one 128KB part at a time and waits for each ack.
Through the MTProxy (~110ms to the proxy, more to the DC, frequent "Server
closed the connection" drops) that is ~50-100KB/s, so a 12MB video needs
2-4 minutes. Meanwhile the MCP host kills any tool call at ~60s (-32001) and
``upload_with_retry`` capped each attempt at 40s / 70s total and restarted
from byte zero on every drop, so anything over ~4MB could never finish, and a
call the host had already abandoned could still land later (silent duplicate).

Here a send is a job owned by the backend process:

* parts are 512KB and up to ``UPLOAD_WORKERS`` are in flight at once on the
  single shared client (MTProto pipelines them), so throughput is no longer
  one round trip per 128KB;
* a dropped connection only re-sends the parts that were in flight, never the
  whole file;
* the job keeps running regardless of what the MCP caller does; callers get a
  ``job_id`` and poll ``get_send_job``. Identical requests (same chat, file,
  size/mtime, caption, send options) attach to the existing job instead of sending twice;
* every SendMedia call of a job carries the same ``random_id``. If an attempt
  that looked failed did arrive, Telegram refuses the next one as a duplicate,
  so a timeout never turns into a second message. Starting a failed send again
  keeps the id.

Still exactly one Telegram client: everything goes through ``get_client()``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import sys
import uuid
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from telethon import errors, functions, types, utils
from telethon import helpers as tl_helpers

from .client import _discard_client, get_client, transfer_activity

PART_SIZE = int(os.getenv("CODEX_TELEGRAM_UPLOAD_PART_KB", "512")) * 1024
UPLOAD_WORKERS = int(os.getenv("CODEX_TELEGRAM_UPLOAD_WORKERS", "4"))
PART_TIMEOUT_SECONDS = 45.0
PART_MAX_ATTEMPTS = 8
SEND_TIMEOUT_SECONDS = 60.0
SEND_MAX_ATTEMPTS = 3
# Stop if no part has been acknowledged for this long (dead proxy).
STALL_LIMIT_SECONDS = 240.0
MAX_FLOOD_SLEEP_SECONDS = 120
MAX_JOBS_KEPT = 200

ACTIVE_STATES = {"queued", "uploading", "sending"}


@dataclass
class SendJob:
    job_id: str
    key: str
    chat_ref: str
    file_path: str
    kind: str
    size: int
    caption_sha256: str | None
    status: str = "queued"
    bytes_uploaded: int = 0
    parts_done: int = 0
    parts_total: int = 0
    part_retries: int = 0
    send_attempts: int = 0
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    upload_done_at: float | None = None
    finished_at: float | None = None
    message_id: int | None = None
    message: dict | None = None
    error: str | None = None
    recovered_existing: bool = False
    # Tells Telegram which sends are the same one.
    random_id: int = field(default_factory=tl_helpers.generate_random_long)
    # Newest message in the chat before the first attempt; None until read.
    last_id_before: int | None = None
    done_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def public(self) -> dict:
        data = {
            f.name: getattr(self, f.name)
            for f in fields(self)
            if f.name not in {"done_event", "key", "random_id", "last_id_before"}
        }
        now = time.time()
        start = self.started_at or now
        end = self.finished_at or now
        data["elapsed_seconds"] = round(end - self.created_at, 1)
        if self.started_at and self.bytes_uploaded:
            up_end = self.upload_done_at or now
            dur = max(up_end - start, 0.001)
            data["upload_kbps"] = round(self.bytes_uploaded / 1024 / dur, 1)
        data["progress_pct"] = round(100 * self.bytes_uploaded / self.size, 1) if self.size else None
        if self.status == "done" and self.message_id is None:
            data["note"] = "delivered, but its message id could not be determined"
        if self.status in ACTIVE_STATES:
            data["note"] = "still running in the backend; poll get_send_job. Do NOT resend."
        return data


_jobs: dict[str, SendJob] = {}
_by_key: dict[str, str] = {}
_tasks: set[asyncio.Task] = set()
_send_lock: asyncio.Lock | None = None


def _lock() -> asyncio.Lock:
    global _send_lock
    if _send_lock is None:
        _send_lock = asyncio.Lock()
    return _send_lock


def _journal(job: SendJob, event: str) -> None:
    try:
        from .runtime_paths import run_dir

        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **job.public()}
        line.pop("message", None)
        with open(run_dir() / "send_jobs.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, default=str) + "\n")
    except Exception:
        pass


def _job_key(
    chat_ref: str, path: Path, caption: str | None, kind: str, send_kwargs: dict
) -> str:
    st = path.stat()
    # Includes reply_to, schedule and the like: the same file sent as a reply to
    # another message or for another time is a different send, not a duplicate.
    # Unset options are left out, because not every tool passes them.
    options = {name: value for name, value in send_kwargs.items() if value}
    raw = json.dumps(
        [chat_ref, str(path), st.st_size, st.st_mtime_ns, caption or "", kind, options],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def get_job(job_id: str) -> SendJob | None:
    return _jobs.get(job_id)


def list_jobs(limit: int = 10) -> list[dict]:
    jobs = sorted(_jobs.values(), key=lambda j: j.created_at, reverse=True)
    return [j.public() for j in jobs[:limit]]


def start_send_job(
    *,
    entity: Any,
    chat_ref: str,
    path: Path,
    caption: str | None,
    kind: str,
    send_kwargs: dict,
) -> tuple[SendJob, bool]:
    """Start (or attach to) a background send. Returns (job, created)."""
    key = _job_key(chat_ref, path, caption, kind, send_kwargs)
    existing = _jobs.get(_by_key.get(key, ""))
    if existing and existing.status != "failed":
        return existing, False
    job = SendJob(
        job_id=uuid.uuid4().hex[:12],
        key=key,
        chat_ref=chat_ref,
        file_path=str(path),
        kind=kind,
        size=path.stat().st_size,
        caption_sha256=hashlib.sha256(caption.encode()).hexdigest() if caption else None,
    )
    if existing:
        # The failed send may have arrived after all.
        job.random_id = existing.random_id
        job.last_id_before = existing.last_id_before
    _jobs[job.job_id] = job
    _by_key[key] = job.job_id
    if len(_jobs) > MAX_JOBS_KEPT:
        for old in sorted(_jobs.values(), key=lambda j: j.created_at)[: len(_jobs) - MAX_JOBS_KEPT]:
            if old.status not in ACTIVE_STATES:
                _jobs.pop(old.job_id, None)
    _journal(job, "queued")
    task = asyncio.get_running_loop().create_task(_run_job(job, entity, path, caption, send_kwargs))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job, True


async def wait_for_job(job: SendJob, timeout: float) -> bool:
    try:
        await asyncio.wait_for(asyncio.shield(job.done_event.wait()), timeout=timeout)
        return True
    except (asyncio.TimeoutError, TimeoutError):
        return False


def _log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} send_jobs {msg}", file=sys.stderr, flush=True)


class _UploadFailed(RuntimeError):
    pass


async def parallel_upload(path: Path, job: SendJob):
    """Upload ``path`` with concurrent 512KB parts; return the InputFile handle."""
    size = path.stat().st_size
    part_count = max(1, (size + PART_SIZE - 1) // PART_SIZE)
    is_big = size > 10 * 1024 * 1024
    file_id = tl_helpers.generate_random_long()
    job.parts_total = part_count
    job_id = getattr(job, "job_id", "?")
    _log(f"job={job_id} upload start {size}B parts={part_count}x{PART_SIZE//1024}KB workers={UPLOAD_WORKERS}")
    pending: asyncio.Queue[int] = asyncio.Queue()
    for i in range(part_count):
        pending.put_nowait(i)
    last_progress = time.monotonic()
    consecutive_failures = 0
    discard_lock = asyncio.Lock()
    source = open(path, "rb")

    async def worker() -> None:
        nonlocal last_progress, consecutive_failures
        while True:
            try:
                idx = pending.get_nowait()
            except asyncio.QueueEmpty:
                return
            # No await in between, so the workers can share one file position.
            source.seek(idx * PART_SIZE)
            data = source.read(PART_SIZE)
            attempt = 0
            while True:
                attempt += 1
                if time.monotonic() - last_progress > STALL_LIMIT_SECONDS:
                    raise _UploadFailed(f"no upload progress for {STALL_LIMIT_SECONDS:.0f}s (proxy dead?)")
                try:
                    client = await get_client()
                    if is_big:
                        req = functions.upload.SaveBigFilePartRequest(file_id, idx, part_count, data)
                    else:
                        req = functions.upload.SaveFilePartRequest(file_id, idx, data)
                    t_part = time.monotonic()
                    ok = await asyncio.wait_for(client(req), timeout=PART_TIMEOUT_SECONDS)
                    _log(f"job={job_id} part {idx+1}/{part_count} ok in {time.monotonic()-t_part:.1f}s")
                    if not ok:
                        raise ConnectionError(f"part {idx} not acknowledged")
                    job.parts_done += 1
                    job.bytes_uploaded += len(data)
                    last_progress = time.monotonic()
                    consecutive_failures = 0
                    break
                except errors.FloodWaitError as exc:
                    if exc.seconds > MAX_FLOOD_SLEEP_SECONDS:
                        raise
                    await asyncio.sleep(exc.seconds + 1)
                except (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError) as exc:
                    job.part_retries += 1
                    _log(f"job={job_id} part {idx+1}/{part_count} attempt {attempt} failed: {type(exc).__name__}: {exc}")
                    consecutive_failures += 1
                    if attempt >= PART_MAX_ATTEMPTS:
                        raise _UploadFailed(f"part {idx} failed {attempt}x: {type(exc).__name__}: {exc}") from exc
                    # Several parts failing back to back = wedged connection;
                    # rebuild the (single) client once, not once per worker.
                    if consecutive_failures >= UPLOAD_WORKERS + 1 and not discard_lock.locked():
                        async with discard_lock:
                            consecutive_failures = 0
                            await _discard_client()
                    await asyncio.sleep(min(2 * attempt, 10))

    try:
        workers = [asyncio.create_task(worker()) for _ in range(min(UPLOAD_WORKERS, part_count))]
        try:
            await asyncio.gather(*workers)
        except BaseException:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            raise
    finally:
        source.close()

    name = path.name
    if is_big:
        return types.InputFileBig(file_id, part_count, name)
    md5 = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            md5.update(chunk)
    return types.InputFile(file_id, part_count, name, md5.hexdigest())


async def _recent_messages(entity, scheduled: bool) -> list:
    client = await get_client()
    # Scheduled messages live in their own list with their own ids.
    return list(
        await asyncio.wait_for(
            client.get_messages(entity, limit=None if scheduled else 8, scheduled=scheduled),
            timeout=30,
        )
    )


async def _find_delivered(entity, size: int, after_id: int, scheduled: bool):
    """Find the message of a send that Telegram says it already has.

    Returns None unless exactly one message fits: another device may have sent a
    file of the same size, and then we cannot tell which one is ours.
    """
    try:
        messages = await _recent_messages(entity, scheduled)
    except Exception:
        return None
    matches = [
        m
        for m in messages
        if m.id > after_id and m.out and getattr(getattr(m, "document", None), "size", None) == size
    ]
    return matches[0] if len(matches) == 1 else None


async def _send_uploaded(
    client,
    entity,
    handle,
    *,
    random_id: int,
    caption: str | None,
    reply_to: int | None = None,
    silent: bool | None = None,
    schedule=None,
    **media_kwargs,
):
    """Telethon's ``send_file`` for an uploaded file, with our own ``random_id``.

    ``send_file`` picks a new id on every call, so Telegram could not recognise a
    repeat. A test checks that both build the same request.
    """
    entity = await client.get_input_entity(entity)
    text, text_entities = await client._parse_message_text(caption or "", ())
    _, uploaded, _ = await client._file_to_media(handle, **media_kwargs)
    request = functions.messages.SendMediaRequest(
        entity,
        uploaded,
        reply_to=None if reply_to is None else types.InputReplyToMessage(reply_to),
        message=text,
        entities=text_entities,
        silent=silent,
        schedule_date=schedule,
        clear_draft=False,
        random_id=random_id,
    )
    return client._get_response_message(request, await client(request), entity)


async def _run_job(job: SendJob, entity, path: Path, caption: str | None, send_kwargs: dict) -> None:
    from .helpers import message_to_dict

    try:
        async with _lock():
            async with transfer_activity():
                job.status = "uploading"
                job.started_at = time.time()
                _journal(job, "uploading")
                handle = await parallel_upload(path, job)
                job.upload_done_at = time.time()
                job.status = "sending"
                _journal(job, "uploaded")

                attrs, mime = utils.get_attributes(
                    str(path),
                    force_document=send_kwargs.get("force_document", False),
                    voice_note=send_kwargs.get("voice_note", False),
                    supports_streaming=send_kwargs.get("supports_streaming", False),
                )
                kwargs = dict(send_kwargs)
                kwargs.setdefault("attributes", attrs)
                kwargs.setdefault("mime_type", mime)
                if job.kind == "photo":
                    kwargs.pop("attributes", None)
                    kwargs.pop("mime_type", None)
                scheduled = bool(send_kwargs.get("schedule"))
                message = None
                delivered = False
                last_exc: BaseException | None = None
                for attempt in range(1, SEND_MAX_ATTEMPTS + 1):
                    job.send_attempts = attempt
                    try:
                        if job.last_id_before is None:
                            recent = await _recent_messages(entity, scheduled)
                            job.last_id_before = max((m.id for m in recent), default=0)
                        client = await get_client()
                        message = await asyncio.wait_for(
                            _send_uploaded(
                                client, entity, handle, random_id=job.random_id, caption=caption, **kwargs
                            ),
                            timeout=SEND_TIMEOUT_SECONDS,
                        )
                        delivered = True
                        break
                    except errors.RandomIdDuplicateError:
                        message = await _find_delivered(entity, job.size, job.last_id_before, scheduled)
                        delivered = job.recovered_existing = True
                        break
                    except errors.FloodWaitError as exc:
                        if exc.seconds > MAX_FLOOD_SLEEP_SECONDS:
                            raise
                        last_exc = exc
                        await asyncio.sleep(exc.seconds + 1)
                    except (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError) as exc:
                        last_exc = exc
                        await asyncio.sleep(3 * attempt)
                if not delivered:
                    raise RuntimeError(
                        f"send not confirmed after upload: {type(last_exc).__name__}: {last_exc}. It may "
                        "have arrived; repeating the same call while this backend runs does not send it twice."
                    )
                if message is not None:
                    job.message = message_to_dict(message)
                    job.message_id = message.id
                job.status = "done"
    except BaseException as exc:  # noqa: BLE001 - recorded on the job
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, asyncio.CancelledError):
            raise
    finally:
        job.finished_at = time.time()
        job.done_event.set()
        _journal(job, job.status)


async def probe_upload_speed(total_bytes: int = 1024 * 1024, part_kb: int = 128, workers: int = 1) -> dict:
    """Upload throwaway file parts (never sent as a message) and time them.

    Measures real MTProto upload throughput through the configured proxy using
    the one shared client, so proxies can be compared without a second client.
    """
    part_size = part_kb * 1024
    parts = max(1, total_bytes // part_size)
    file_id = tl_helpers.generate_random_long()
    data = os.urandom(part_size)
    queue: asyncio.Queue[int] = asyncio.Queue()
    for i in range(parts):
        queue.put_nowait(i)
    timings: list[float] = []
    failures = 0

    async def worker():
        nonlocal failures
        while True:
            try:
                idx = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            client = await get_client()
            t = time.monotonic()
            try:
                await asyncio.wait_for(
                    client(functions.upload.SaveBigFilePartRequest(file_id, idx, max(parts, 1), data)),
                    timeout=60,
                )
                timings.append(round(time.monotonic() - t, 2))
            except Exception:
                failures += 1

    async with _lock():
        async with transfer_activity():
            t0 = time.monotonic()
            await asyncio.gather(*[worker() for _ in range(max(1, workers))])
            elapsed = time.monotonic() - t0
    ok_bytes = len(timings) * part_size
    return {
        "proxy": os.getenv("TELEGRAM_MTPROXY_HOST"),
        "parts_ok": len(timings),
        "parts_failed": failures,
        "part_kb": part_kb,
        "workers": workers,
        "elapsed_seconds": round(elapsed, 1),
        "kbps": round(ok_bytes / 1024 / max(elapsed, 0.001), 1),
        "part_seconds": timings,
    }
