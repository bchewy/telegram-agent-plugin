---
name: telegram-login
description: Use when Telegram auth setup, reset, or diagnostics are requested.
---

1. Explain that Telegram user auth for this plugin happens outside the MCP server because clients start MCP servers without a terminal, so the server cannot prompt.
2. Tell the user to generate `api_id` and `api_hash` at `https://my.telegram.org/apps`.
3. Give them the login command with the absolute path filled in. The server project is `mcp_server/` in the plugin directory, two levels above this skill's own directory:
   `uv run --project /absolute/path/to/telegram/mcp_server codex-telegram login`
   They must run it themselves in a terminal, as the same user and on the same machine that runs the MCP server.
4. Mention the prompts they will see: API ID, API hash, phone number, login code, and optional 2FA password.
5. If the OS keyring is unavailable, instruct them to rerun and let the login flow prompt for a master key, or set `CODEX_TELEGRAM_MASTER_KEY` in the environment first.
6. Once login succeeds, use `get_session_info` or `get_me` to confirm the account.
7. For diagnostics without valid auth (storage backend, cache state, runtime paths), call the `telegram_diagnostics` tool — it never requires a connected session.
8. If they want to clear auth, run the same command with `logout` instead of `login` (or use the `logout` MCP tool with `confirm=true` if destructive tools are enabled).
