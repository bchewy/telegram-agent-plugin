"""``codex-telegram send-media``: send a file through the running shared backend.

Talks to the ONE backend over its unix socket (never opens its own Telegram
client), starts a background send job and polls it with a long timeout, so
large uploads are not cut off by an MCP host's ~60s request limit.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from .stdio_proxy import HEADERS, MCP_URL, Relay


async def _call(relay: Relay, name: str, arguments: dict, req_id: int) -> dict:
    body = {"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    resp = await relay.client.post(MCP_URL, content=json.dumps(body).encode(), headers=HEADERS, timeout=120)
    text = resp.text
    if "text/event-stream" in resp.headers.get("content-type", ""):
        text = next(l[5:].strip() for l in text.splitlines() if l.startswith("data:"))
    data = json.loads(text)
    if "error" in data:
        raise RuntimeError(f"{name}: {data['error']}")
    result = data["result"]
    if result.get("isError"):
        raise RuntimeError(f"{name}: {result.get('content')}")
    if result.get("structuredContent") is not None:
        sc = result["structuredContent"]
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result["content"][0]["text"])


async def send_media(chat: str, file: str, caption: str | None, kind: str, wait: float, allow_arbitrary_path: bool) -> dict:
    relay = Relay()
    await relay.ensure_backend()
    t0 = time.monotonic()
    # The backend runs in its own directory, so a relative path must be resolved here.
    job = await _call(
        relay,
        "start_media_send",
        {"chat_ref": chat, "file_path": str(Path(file).expanduser().resolve()), "caption": caption, "kind": kind, "allow_arbitrary_path": allow_arbitrary_path},
        1,
    )
    job_id = job["job_id"]
    print(f"job {job_id} started (deduplicated={job.get('deduplicated')})", file=sys.stderr, flush=True)
    n = 2
    try:
        async with asyncio.timeout(wait - (time.monotonic() - t0)):
            while job.get("status") not in {"done", "failed"}:
                await asyncio.sleep(min(3, wait / 2))
                job = await _call(relay, "get_send_job", {"job_id": job_id}, n)
                n += 1
                print(
                    f"  {job['status']} {job.get('progress_pct')}% parts {job.get('parts_done')}/{job.get('parts_total')} "
                    f"retries={job.get('part_retries')} {job.get('upload_kbps')}KB/s t={job.get('elapsed_seconds')}s",
                    file=sys.stderr,
                    flush=True,
                )
    except TimeoutError:
        job["cli_note"] = f"stopped waiting after {wait:g}s; job still runs in the backend"
    return job


def run_send_media(args) -> int:
    caption = args.caption
    if args.caption_file:
        caption = Path(args.caption_file).read_text(encoding="utf-8").rstrip("\n")
    job = asyncio.run(send_media(args.chat, args.file, caption, args.kind, args.wait, args.allow_arbitrary_path))
    job.pop("message", None) if not args.full else None
    print(json.dumps(job, indent=2, default=str))
    return 0 if job.get("status") == "done" else 1
