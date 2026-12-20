from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from codex_telegram import cache
from codex_telegram.tools import cache as cache_tools


class _FakeMCP:
    def __init__(self):
        self.tools: dict[str, object] = {}

    def tool(self, *, annotations):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return decorator


def _tool_from(name: str):
    mcp = _FakeMCP()
    cache_tools.register(mcp)
    return mcp.tools[name]


def _payload(message_id: int, *, day: int, text: str, sender_ref: str = "user:1", sender_name: str = "Alice") -> dict:
    return {
        "chat_ref": "chat:1",
        "id": message_id,
        "date": f"2026-04-{day:02d}T10:00:00+00:00",
        "sender_ref": sender_ref,
        "sender_name": sender_name,
        "text": text,
        "raw_text": text,
        "reply_to_message_id": None,
    }


def test_cache_schema_init_creates_tables():
    connection = cache.connect_cache(":memory:")
    try:
        cache.ensure_cache_schema(connection)
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
    finally:
        connection.close()

    assert {"schema_version", "messages", "messages_fts", "chat_sync_state"} <= tables


def test_cache_search_and_aggregate_workflows():
    connection = cache.connect_cache(":memory:")
    try:
        cache.ensure_cache_schema(connection)
        with connection:
            cache.upsert_cached_messages(
                connection,
                [
                    _payload(1, day=18, text="launch plan", sender_ref="user:1", sender_name="Alice"),
                    _payload(2, day=18, text="launch checklist", sender_ref="user:2", sender_name="Bob"),
                    _payload(3, day=19, text="post launch notes", sender_ref="user:1", sender_name="Alice"),
                ],
            )

        search_results = cache.search_cached_messages(
            connection,
            chat_ref="chat:1",
            query="launch",
            limit=10,
        )
        day_buckets = cache.aggregate_cached_messages(connection, chat_ref="chat:1", group_by="day")
        sender_buckets = cache.aggregate_cached_messages(connection, chat_ref="chat:1", group_by="sender")
    finally:
        connection.close()

    assert {item["id"] for item in search_results} == {1, 2, 3}
    assert day_buckets == [
        {"bucket": "2026-04-18", "count": 2},
        {"bucket": "2026-04-19", "count": 1},
    ]
    assert sender_buckets == [
        {"sender_ref": "user:1", "sender_name": "Alice", "count": 2},
        {"sender_ref": "user:2", "sender_name": "Bob", "count": 1},
    ]


def test_cached_message_chunk_paginates_without_loading_all_messages():
    connection = cache.connect_cache(":memory:")
    try:
        cache.ensure_cache_schema(connection)
        with connection:
            cache.upsert_cached_messages(
                connection,
                [
                    _payload(3, day=19, text="three"),
                    _payload(1, day=18, text="one"),
                    _payload(2, day=18, text="two"),
                    _payload(4, day=20, text="four"),
                ],
            )

        total = cache.count_cached_messages(connection, chat_ref="chat:1")
        chunk = cache.load_cached_message_chunk(
            connection,
            chat_ref="chat:1",
            limit=2,
            offset=1,
        )
    finally:
        connection.close()

    assert total == 4
    assert [item["id"] for item in chunk] == [2, 3]


def test_search_cached_messages_compact_results_include_snippet_and_pagination():
    connection = cache.connect_cache(":memory:")
    try:
        cache.ensure_cache_schema(connection)
        with connection:
            cache.upsert_cached_messages(
                connection,
                [
                    _payload(1, day=18, text="launch plan with a long enough surrounding sentence"),
                    _payload(2, day=19, text="launch checklist"),
                    _payload(3, day=20, text="unrelated"),
                ],
            )

        results = cache.search_cached_messages(
            connection,
            chat_ref="chat:1",
            query="launch",
            limit=1,
            offset=0,
            compact=True,
            text_limit=8,
        )
        next_results = cache.search_cached_messages(
            connection,
            chat_ref="chat:1",
            query="launch",
            limit=1,
            offset=1,
            compact=True,
        )
    finally:
        connection.close()

    assert len(results) == 1
    assert set(results[0]) == {
        "chat_ref",
        "id",
        "date",
        "sender_ref",
        "sender_name",
        "reply_to_message_id",
        "text",
        "snippet",
        "rank",
    }
    assert "[launch]" in results[0]["snippet"]
    assert results[0]["text"].endswith("…")
    assert len(next_results) == 1
    assert next_results[0]["id"] != results[0]["id"]


def test_search_cache_tool_defaults_to_full_payload_and_paginates(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "cache.db"
    connection = cache.connect_cache(db_path)
    try:
        cache.ensure_cache_schema(connection)
        with connection:
            cache.upsert_cached_messages(
                connection,
                [
                    _payload(1, day=18, text="launch one"),
                    _payload(2, day=19, text="launch two"),
                    _payload(3, day=20, text="launch three"),
                ],
            )
            cache.update_chat_sync_state(connection, "chat:1", 3)
    finally:
        connection.close()

    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", lambda chat_ref: asyncio.sleep(0, result="chat:1"))
    monkeypatch.setattr(cache_tools, "_sender_ref", lambda from_user: asyncio.sleep(0, result=None))
    monkeypatch.setattr(cache_tools, "_account_cache_path", lambda: asyncio.sleep(0, result=db_path))

    first = asyncio.run(_tool_from("search_cache")(chat_ref="chat:1", query="launch", limit=2))
    second = asyncio.run(
        _tool_from("search_cache")(
            chat_ref="chat:1",
            query="launch",
            limit=2,
            offset=first["next_offset"],
            compact=True,
        )
    )

    assert first["compact"] is False
    assert first["count"] == 2
    assert first["has_more"] is True
    assert first["next_offset"] == 2
    assert "raw_text" in first["messages"][0]
    assert second["compact"] is True
    assert second["count"] == 1
    assert second["next_offset"] is None
    assert set(second["messages"][0]) == {
        "chat_ref",
        "id",
        "date",
        "sender_ref",
        "sender_name",
        "reply_to_message_id",
        "text",
        "snippet",
        "rank",
    }


def test_connect_cache_rejects_missing_sqlcipher(monkeypatch):
    monkeypatch.setenv(cache.CACHE_ENCRYPT_ENV_VAR, "1")
    monkeypatch.setattr(
        cache.importlib,
        "import_module",
        lambda _name: (_ for _ in ()).throw(ModuleNotFoundError("missing sqlcipher")),
    )

    with pytest.raises(RuntimeError, match="pysqlcipher3"):
        cache.connect_cache(":memory:")


def test_sync_chat_cache_advances_delta_cursor(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "cache.db"
    fetch_calls: list[int] = []

    async def fake_fetch_bulk_history_payload(**kwargs):
        fetch_calls.append(kwargs["since_message_id"])
        if kwargs["since_message_id"] == 0:
            return {
                "chat_ref": "chat:1",
                "count": 2,
                "deleted_count": 0,
                "from_id": 1,
                "to_id": 2,
                "messages": [
                    _payload(1, day=18, text="one"),
                    _payload(2, day=18, text="two"),
                ],
                "truncated": False,
                "next_since_message_id": None,
                "used_takeout": False,
            }
        return {
            "chat_ref": "chat:1",
            "count": 1,
            "deleted_count": 0,
            "from_id": 3,
            "to_id": 3,
            "messages": [_payload(3, day=19, text="three")],
            "truncated": False,
            "next_since_message_id": None,
            "used_takeout": False,
        }

    monkeypatch.setattr(cache_tools, "fetch_bulk_history_payload", fake_fetch_bulk_history_payload)
    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", lambda chat_ref: asyncio.sleep(0, result="chat:1"))
    monkeypatch.setattr(cache_tools, "_account_cache_path", lambda: asyncio.sleep(0, result=db_path))

    first = asyncio.run(_tool_from("sync_chat_cache")(chat_ref="chat:1"))
    second = asyncio.run(_tool_from("sync_chat_cache")(chat_ref="chat:1"))

    connection = cache.connect_cache(db_path)
    try:
        cache.ensure_cache_schema(connection)
        state = cache.get_chat_sync_state(connection, "chat:1")
        message_count = connection.execute(
            "SELECT COUNT(*) AS count FROM messages WHERE chat_ref = ?",
            ("chat:1",),
        ).fetchone()["count"]
    finally:
        connection.close()

    assert first["max_cached_id"] == 2
    assert second["max_cached_id"] == 3
    assert fetch_calls == [0, 2]
    assert state is not None
    assert state["max_cached_id"] == 3
    assert message_count == 3


def test_summarize_chat_history_handles_empty_chunk_after_count(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "cache.db"
    connection = cache.connect_cache(db_path)
    try:
        cache.ensure_cache_schema(connection)
        with connection:
            cache.update_chat_sync_state(connection, "chat:1", 10)
    finally:
        connection.close()

    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", lambda chat_ref: asyncio.sleep(0, result="chat:1"))
    monkeypatch.setattr(cache_tools, "_account_cache_path", lambda: asyncio.sleep(0, result=db_path))
    monkeypatch.setattr(cache_tools, "count_cached_messages", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(cache_tools, "load_cached_message_chunk", lambda *_args, **_kwargs: [])

    result = asyncio.run(_tool_from("summarize_chat_history")(chat_ref="chat:1"))

    assert result["message_count"] == 1
    assert result["from_id"] is None
    assert result["to_id"] is None
    assert result["messages"] == []


def test_connect_cache_uses_the_drivers_own_row_type(monkeypatch):
    # pysqlcipher3 rejects stdlib sqlite3.Row; connect_cache must assign the
    # connected driver's Row class, not sqlite3's.
    import sqlite3

    class _FakeRow:
        pass

    class _FakeConnection:
        def __init__(self):
            self.row_factory = None
            self.closed = False
            self.statements: list[str] = []

        def execute(self, sql, *args):
            self.statements.append(sql)
            return self

        def close(self):
            self.closed = True

    fake_connection = _FakeConnection()
    fake_driver = type(
        "FakeDriver",
        (),
        {
            "Row": _FakeRow,
            "DatabaseError": sqlite3.DatabaseError,
            "connect": staticmethod(lambda _path: fake_connection),
        },
    )
    monkeypatch.setattr(cache, "_cache_driver", lambda: fake_driver)

    connection = cache.connect_cache(":memory:")

    assert connection is fake_connection
    assert connection.row_factory is _FakeRow


def test_connect_cache_closes_connection_when_setup_fails(monkeypatch):
    import sqlite3

    class _FakeConnection:
        def __init__(self):
            self.row_factory = None
            self.closed = False

        def execute(self, _sql, *args):
            raise sqlite3.DatabaseError("file is not a database")

        def close(self):
            self.closed = True

    fake_connection = _FakeConnection()
    fake_driver = type(
        "FakeDriver",
        (),
        {
            "Row": sqlite3.Row,
            "DatabaseError": sqlite3.DatabaseError,
            "connect": staticmethod(lambda _path: fake_connection),
        },
    )
    monkeypatch.setattr(cache, "_cache_driver", lambda: fake_driver)

    with pytest.raises(RuntimeError, match="CODEX_TELEGRAM_CACHE_ENCRYPT"):
        cache.connect_cache(":memory:")

    assert fake_connection.closed is True


def test_sync_chat_cache_records_state_for_empty_chats(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "cache.db"

    async def fake_fetch_bulk_history_payload(**_kwargs):
        return {
            "chat_ref": "chat:1",
            "count": 0,
            "deleted_count": 0,
            "from_id": None,
            "to_id": None,
            "messages": [],
            "truncated": False,
            "next_since_message_id": None,
            "used_takeout": False,
        }

    monkeypatch.setattr(cache_tools, "fetch_bulk_history_payload", fake_fetch_bulk_history_payload)
    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", lambda chat_ref: asyncio.sleep(0, result="chat:1"))
    monkeypatch.setattr(cache_tools, "_account_cache_path", lambda: asyncio.sleep(0, result=db_path))

    result = asyncio.run(_tool_from("sync_chat_cache")(chat_ref="chat:1"))

    connection = cache.connect_cache(db_path)
    try:
        cache.ensure_cache_schema(connection)
        state = cache.get_chat_sync_state(connection, "chat:1")
    finally:
        connection.close()

    # Empty chats must still be recorded as synced so summarize and
    # auto-sync staleness checks do not retry forever.
    assert result["max_cached_id"] == 0
    assert state is not None
    assert state["max_cached_id"] == 0


def test_search_cache_auto_sync_is_bounded_to_one_batch(monkeypatch, tmp_path: Path):
    db_path = tmp_path / "cache.db"
    sync_kwargs: list[dict] = []

    async def fake_fetch_bulk_history_payload(**kwargs):
        sync_kwargs.append(kwargs)
        batch_no = len(sync_kwargs)
        message_id = batch_no
        return {
            "chat_ref": "chat:1",
            "count": 1,
            "deleted_count": 0,
            "from_id": message_id,
            "to_id": message_id,
            "messages": [_payload(message_id, day=18, text="hello world")],
            # Pretend more history remains, with an advancing cursor: an
            # unbounded auto-sync would keep fetching (up to the 5th batch)
            # instead of stopping after one.
            "truncated": batch_no < 5,
            "next_since_message_id": message_id if batch_no < 5 else None,
            "used_takeout": False,
        }

    monkeypatch.setattr(cache_tools, "fetch_bulk_history_payload", fake_fetch_bulk_history_payload)
    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", lambda chat_ref: asyncio.sleep(0, result="chat:1"))
    monkeypatch.setattr(cache_tools, "_sender_ref", lambda from_user: asyncio.sleep(0, result=None))
    monkeypatch.setattr(cache_tools, "_account_cache_path", lambda: asyncio.sleep(0, result=db_path))

    result = asyncio.run(
        _tool_from("search_cache")(chat_ref="chat:1", query="hello", auto_sync_seconds=60)
    )

    assert len(sync_kwargs) == 1
    assert result["auto_synced"] is True
    assert result["auto_sync_truncated"] is True
    assert result["count"] == 1


def test_cache_dir_and_db_file_are_owner_only(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))

    db_path = cache.cache_db_path()
    connection = cache.connect_cache(db_path)
    try:
        cache.ensure_cache_schema(connection)
    finally:
        connection.close()

    assert (db_path.parent.stat().st_mode & 0o777) == 0o700
    assert (db_path.stat().st_mode & 0o777) == 0o600


async def test_cache_is_scoped_to_authenticated_account(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    legacy = cache.cache_db_path()
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"unattributed legacy cache")
    client = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=101)))
    monkeypatch.setattr(cache_tools, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", AsyncMock(return_value="chat:1"))
    monkeypatch.setattr(cache_tools, "fetch_bulk_history_payload", AsyncMock(return_value={
        "messages": [_payload(1, day=18, text="sample")], "count": 1, "to_id": 1, "truncated": False
    }))
    sync = _tool_from("sync_chat_cache")
    search = _tool_from("search_cache")
    status = _tool_from("cache_status")
    assert (await status())["cache_exists"] is False
    assert not cache.cache_db_path(101).exists()
    await sync(chat_ref="chat:1")
    assert (await search(query="sample"))["count"] == 1
    assert (await status())["chat_count"] == 1
    client.get_me.return_value = SimpleNamespace(id=202)
    assert (await search(query="sample"))["messages"] == []
    assert (await status())["chat_count"] == 0
    assert (await status())["cache_path"] == str(cache.cache_db_path(202))
    client.get_me.return_value = None
    for tool in (search, status):
        with pytest.raises(RuntimeError, match="authenticated account"):
            await tool()
    assert legacy.read_bytes() == b"unattributed legacy cache"


@pytest.mark.parametrize("failure", ["fetch", "invalid_message", "account_change"])
async def test_full_sync_preserves_previous_data_on_failed_first_batch(monkeypatch, tmp_path, failure):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    client = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=101)))
    monkeypatch.setattr(cache_tools, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(cache_tools, "_canonical_chat_ref", AsyncMock(return_value="chat:1"))

    async def fetch(**kwargs):
        if failure == "fetch":
            raise RuntimeError("test fetch failure")
        if failure == "account_change":
            client.get_me.return_value = SimpleNamespace(id=202)
        row = _payload(2, day=19, text="replacement")
        if failure == "invalid_message":
            row["date"] = None
        return {"messages": [row], "count": 1, "to_id": 2, "truncated": False}

    monkeypatch.setattr(cache_tools, "fetch_bulk_history_payload", fetch)
    db = cache.connect_cache(cache.cache_db_path(101))
    try:
        cache.ensure_cache_schema(db)
        with db:
            cache.upsert_cached_messages(db, [_payload(1, day=18, text="before")])
            cache.update_chat_sync_state(db, "chat:1", 1)
        sync = _tool_from("sync_chat_cache")
        with pytest.raises(RuntimeError, match="confirm=True"):
            await sync(chat_ref="chat:1", full=True)
        client.get_me.assert_not_awaited()
        with pytest.raises((ValueError, RuntimeError), match="fetch failure|valid date|account changed"):
            await sync(chat_ref="chat:1", full=True, confirm=True)
        assert [row["text"] for row in cache.search_cached_messages(db)] == ["before"]
        assert cache.get_chat_sync_state(db, "chat:1")["max_cached_id"] == 1
    finally:
        db.close()


@pytest.mark.parametrize("field", ["chat_ref", "from_user"])
async def test_blank_filter_cannot_broaden_cache_search(field):
    with pytest.raises(ValueError, match="must not be blank"):
        await _tool_from("search_cache")(**{field: ""})


def test_cache_refuses_link_to_another_database(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    path = cache.cache_db_path(101)
    path.parent.mkdir(parents=True)
    other = cache.cache_db_path(202)
    other.write_bytes(b"unrelated")
    path.symlink_to(other)
    with pytest.raises(PermissionError, match="symlinked"):
        cache.connect_cache(path)
    assert other.read_bytes() == b"unrelated"
