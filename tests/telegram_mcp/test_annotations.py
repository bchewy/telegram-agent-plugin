"""Clients use tool annotations to decide what may run without asking."""

from __future__ import annotations

import ast
import inspect

from codex_telegram import annotations, server
from codex_telegram.tools import account, contacts, extras, groups, media, messages


async def _listed() -> dict:
    return {tool.name: tool for tool in await server.mcp.list_tools()}


async def test_every_tool_is_classified_exactly_once():
    groups_ = (annotations.READ_ONLY, annotations.ADDITIVE, annotations.DESTRUCTIVE)
    names = [name for group in groups_ for name in group]
    assert len(names) == len(set(names))
    assert set(names) == set(await _listed())


async def test_hints_reach_the_client():
    tools = await _listed()
    assert tools["get_history"].annotations.readOnlyHint is True
    assert tools["send_message"].annotations.readOnlyHint is False
    assert tools["delete_messages"].annotations.destructiveHint is True


def test_tools_behind_the_destructive_gate_are_never_read_only():
    gated = set()
    for module in (account, contacts, extras, groups, media, messages):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "require_destructive"
            ):
                gated.add(node.args[0].value)
    assert gated
    assert not gated & annotations.READ_ONLY


async def test_tools_that_can_open_a_takeout_session_are_never_read_only():
    takeout = {
        name
        for name, tool in (await _listed()).items()
        if {"takeout", "use_takeout"} & set(tool.inputSchema["properties"])
    }
    assert "bulk_fetch_history" in takeout
    assert not takeout & annotations.READ_ONLY


def test_tools_that_replace_or_clear_state_are_destructive():
    replacing = {
        "add_reaction",
        "end_takeout_session",
        "inspect_message_media",
        "sync_chat_cache",
        "unpin_dialog",
        "vote_poll",
    }
    assert replacing <= annotations.DESTRUCTIVE
