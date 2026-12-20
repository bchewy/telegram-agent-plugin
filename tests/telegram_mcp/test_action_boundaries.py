"""Exercise the registered FastMCP schemas and handlers with synthetic data only."""

from datetime import UTC, datetime
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from mcp.server.fastmcp.exceptions import ToolError
import pytest

from codex_telegram.server import mcp
from codex_telegram.stdio_proxy import Relay
from codex_telegram.tools import extras, media, messages


TEXT = {"chat_ref": "me", "text": "Check the mockup"}
FUTURE = "2090-01-01T04:00:00+02:00"
ACTIONS = {
    "send_message": TEXT,
    "reply_message": dict(TEXT, reply_to_message_id=21),
    "edit_message": dict(TEXT, message_id=21),
    "save_draft": TEXT,
    "schedule_message": dict(TEXT, schedule_at=FUTURE),
    "send_poll": {"chat_ref": "me", "question": "Ready?", "options": ["Yes", "No"]},
    "forward_messages": {"from_chat_ref": "chat:1", "to_chat_ref": "me", "message_ids": [21]},
    **{
        f"send_{kind}": {"chat_ref": "me", "file_path": "sample"}
        for kind in ("document", "photo", "video", "voice", "sticker", "animation")
    },
}


async def test_all_advertised_tools_have_explicit_hints():
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    for tool in tools.values():
        hints = tool.annotations
        assert hints is not None, tool.name
        assert all(type(value) is bool for value in (
            hints.readOnlyHint, hints.openWorldHint, hints.destructiveHint
        )), tool.name
        assert not (hints.readOnlyHint and hints.destructiveHint), tool.name
    for name in ACTIONS.keys() | {"delete_messages", "clear_draft", "close_poll", "sync_chat_cache"}:
        assert tools[name].inputSchema["properties"]["confirm"]["default"] is False
        assert tools[name].annotations.destructiveHint
        assert tools[name].annotations.openWorldHint
    assert tools["get_history"].annotations.readOnlyHint
    assert not tools["get_me"].annotations.openWorldHint
    assert not tools["search_cache"].annotations.readOnlyHint  # optional sync writes


@pytest.mark.parametrize("tool", ACTIONS)
async def test_unconfirmed_actions_stop_before_client_or_upload(monkeypatch, tool):
    client = AsyncMock(side_effect=AssertionError("should have refused first"))
    for module in (extras, media, messages):
        monkeypatch.setattr(module, "get_client", client)
    for flags in ({}, {"confirm": False}):
        with pytest.raises(ToolError, match="confirm=True"):
            await mcp.call_tool(tool, ACTIONS[tool] | flags)
    client.assert_not_awaited()


@pytest.mark.parametrize("value", ["true", "yes", 1, None])
async def test_mcp_confirmation_is_strict(monkeypatch, value):
    client = AsyncMock()
    monkeypatch.setenv("CODEX_TELEGRAM_ALLOW_DESTRUCTIVE", "1")
    monkeypatch.setattr(messages, "get_client", client)
    for name, args in [
        ("send_message", TEXT),
        ("delete_messages", {"chat_ref": "me", "message_ids": [21]}),
    ]:
        with pytest.raises(ToolError, match="confirm"):
            await mcp.call_tool(name, args | {"confirm": value})
    client.assert_not_awaited()


@pytest.mark.parametrize("when", ["", "   ", "now", "2001-01-01", "invalid"])
async def test_schedule_never_falls_back_to_immediate_delivery(monkeypatch, when):
    client = AsyncMock()
    for module in (extras, media, messages):
        monkeypatch.setattr(module, "get_client", client)
    for tool in ("schedule_message", "send_message", "send_photo", "send_poll", "forward_messages"):
        with pytest.raises(ToolError, match="future|isoformat"):
            await mcp.call_tool(tool, dict(ACTIONS[tool], confirm=True, schedule_at=when))
    client.assert_not_awaited()


async def test_empty_draft_cannot_bypass_clear_guard(monkeypatch):
    client = AsyncMock()
    monkeypatch.setattr(extras, "get_client", client)
    with pytest.raises(ToolError, match="clear_draft"):
        await mcp.call_tool("save_draft", dict(TEXT, text="   ", confirm=True))
    client.assert_not_awaited()


@pytest.mark.parametrize("tool", ["send_message", "reply_message", "schedule_message"])
async def test_explicit_approval_sends_exactly_once(monkeypatch, tool):
    client = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(id=22)))
    module = extras if tool == "schedule_message" else messages
    resolve = AsyncMock(return_value="resolved-self")
    monkeypatch.setattr(module, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(module, "resolve_entity", resolve)
    monkeypatch.setattr(module, "message_to_dict", lambda msg: {"id": msg.id})
    response = await mcp.call_tool(tool, dict(ACTIONS[tool], confirm=True))
    assert json.loads(response[0].text) == {"id": 22}
    resolve.assert_awaited_once_with(client, "me")
    client.send_message.assert_awaited_once()
    args, kwargs = client.send_message.await_args
    assert args == ("resolved-self", TEXT["text"])
    assert kwargs["reply_to"] == (21 if tool == "reply_message" else None)
    expected = datetime(2090, 1, 1, 2, tzinfo=UTC) if tool == "schedule_message" else None
    assert kwargs["schedule"] == expected


@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError])
async def test_proxy_does_not_replay_uncertain_tool_calls(monkeypatch, tmp_path, failure):
    monkeypatch.setenv("CODEX_TELEGRAM_CONFIG_DIR", str(tmp_path))
    relay = Relay()
    try:
        post = AsyncMock(side_effect=failure("lost response"))
        monkeypatch.setattr(relay.client, "post", post)
        monkeypatch.setattr(relay, "ensure_backend", AsyncMock())
        monkeypatch.setattr(relay, "write", AsyncMock())
        await relay.handle('{"id":2,"method":"tools/call","params":{"name":"send_message"}}')
        post.assert_awaited_once()
        relay.ensure_backend.assert_not_awaited()
        assert "outcome unknown" in relay.write.await_args.args[0]["error"]["message"]
    finally:
        await relay.client.aclose()


@pytest.mark.parametrize("missing", [True, False])
async def test_delete_checks_every_batch_before_first_write(monkeypatch, missing):
    from telethon.types import PeerChat

    async def lookup(entity, ids):
        result = [SimpleNamespace(id=mid, peer_id=entity) for mid in ids]
        if 101 in ids:
            result[-1] = None if missing else SimpleNamespace(id=101, peer_id=PeerChat(2))
        return result

    client = SimpleNamespace(get_messages=lookup, delete_messages=AsyncMock())
    monkeypatch.setenv("CODEX_TELEGRAM_ALLOW_DESTRUCTIVE", "1")
    monkeypatch.setattr(messages, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(messages, "resolve_entity", AsyncMock(return_value=PeerChat(1)))
    with pytest.raises(ToolError, match="Nothing deleted"):
        await mcp.call_tool("delete_messages", {
            "chat_ref": "chat:1", "message_ids": list(range(1, 102)), "confirm": True,
        })
    client.delete_messages.assert_not_awaited()


@pytest.mark.parametrize("invalid_ids", [True, [False], [1, 1], [], [-1]])
async def test_delete_refuses_invalid_message_ids_before_lookup(monkeypatch, invalid_ids):
    client = AsyncMock()
    monkeypatch.setenv("CODEX_TELEGRAM_ALLOW_DESTRUCTIVE", "1")
    monkeypatch.setattr(messages, "get_client", client)
    with pytest.raises(ToolError, match="message_ids|positive message IDs"):
        await mcp.call_tool("delete_messages", {
            "chat_ref": "chat:1", "message_ids": invalid_ids, "confirm": True,
        })
    client.assert_not_awaited()
