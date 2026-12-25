"""MCP tool annotations: tell clients which tools only read.

Hosts such as Codex, Claude Code and Grok use these hints to decide which calls
can run without asking the user. They are hints, not a security boundary: the
real gate for destructive tools stays in ``safety.require_destructive``.

A tool that is missing here gets no annotations, which the MCP spec tells
clients to treat as "may be destructive". The test suite fails on such a tool.
"""

from __future__ import annotations

from mcp.types import ToolAnnotations

READ_ONLY = frozenset(
    {
        "aggregate_cache",
        "cache_status",
        "get_admins",
        "get_contacts",
        "get_dialog",
        "get_drafts",
        "get_history",
        "get_me",
        "get_media_info",
        "get_members",
        "get_message_by_id",
        "get_message_context",
        "get_pinned_messages",
        "get_send_job",
        "get_session_info",
        "get_unread",
        "list_dialogs",
        "list_send_jobs",
        "resolve_username",
        "search_messages_global",
        "search_messages_in_chat",
        "summarize_chat_history",
        "telegram_diagnostics",
    }
)

# Adds or toggles something without removing or overwriting user content.
ADDITIVE = frozenset(
    {
        "add_contact",
        "add_member",
        "archive_dialog",
        # Reads only, but takeout=True opens a takeout session on the account.
        "bulk_fetch_history",
        "create_channel",
        "create_group",
        "download_media",
        "download_profile_photo",
        "forward_messages",
        # Reads only, but exposes a phone number, so clients should still ask.
        "get_user_phone",
        "init_takeout_session",
        "mark_as_read",
        "mark_dialog_read",
        "mute_dialog",
        "pin_dialog",
        "pin_message",
        # Sends nothing, but uploads throwaway data to Telegram.
        "probe_upload_speed",
        "reply_message",
        "schedule_message",
        # Reads only, but auto_sync_seconds can save new messages to the cache.
        "search_cache",
        "send_animation",
        "send_document",
        "send_message",
        "send_photo",
        "send_poll",
        "send_sticker",
        "send_video",
        "send_voice",
        "start_media_send",
        "unarchive_dialog",
        "unblock_user",
    }
)

# Removes, overwrites or revokes something.
DESTRUCTIVE = frozenset(
    {
        # Replaces any reaction already left on the message.
        "add_reaction",
        "block_user",
        "cancel_scheduled",
        "clear_draft",
        "close_poll",
        "delete_chat",
        "delete_contact",
        "delete_messages",
        "demote_admin",
        "edit_message",
        "end_takeout_session",
        # Clears earlier frames when it reuses an output directory.
        "inspect_message_media",
        "leave_chat",
        "logout",
        "promote_admin",
        "remove_member",
        "remove_reaction",
        "save_draft",
        "set_bio",
        "set_chat_about",
        "set_chat_title",
        "set_profile_photo",
        "set_username",
        # full=True clears the cached chat before fetching it again.
        "sync_chat_cache",
        "unpin_dialog",
        "unpin_message",
        # Replaces an earlier vote.
        "vote_poll",
    }
)


def annotations_for(tool_name: str) -> ToolAnnotations | None:
    if tool_name in READ_ONLY:
        return ToolAnnotations(readOnlyHint=True, openWorldHint=True)
    if tool_name in ADDITIVE:
        return ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    if tool_name in DESTRUCTIVE:
        return ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)
    return None


def annotate_tools(mcp) -> None:
    """Attach annotations to every registered tool."""
    for tool in mcp._tool_manager.list_tools():
        tool.annotations = annotations_for(tool.name)
