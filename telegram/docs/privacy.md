# Privacy for Unofficial Telegram Tools

This local plugin uses the Telegram API to access the account you connect. Only use it with data you have permission to process. Check the [Telegram API terms](https://core.telegram.org/api/terms) and [content restrictions](https://telegram.org/tos/content-licensing) before using an AI workflow.

## What the tools access

Tools can retrieve account details, dialogs, messages, contacts, media, drafts, reactions and polls for search, summaries and chat management. They can send or change content as your account. Intended recipients may see messages, media, votes, membership and profile changes. The plugin returns tool results to your agent host, which can process those results through its model provider. Review the host’s own sharing, retention and deletion controls before connecting.

## What stays on the machine

- The local login command uses Telegram API credentials, phone number, login code and, when needed, two-step password. Enter them only in your terminal. The plugin persists session credentials and account metadata in the OS keyring or an encrypted fallback file at `~/.config/codex-telegram/session.enc`. Never share the session, API hash or master key.
- Sync and optional search auto-sync store message history and sender metadata in SQLite under `~/.cache/codex-telegram/cache-<account-id>.db` by default. The file name includes your account ID. This is plaintext unless you configure SQLCipher, `CODEX_TELEGRAM_CACHE_ENCRYPT=1` and `CODEX_TELEGRAM_MASTER_KEY` before creating the cache. Changing settings does not encrypt existing files. Older unscoped `cache.db` files remain on disk and are ignored by message tools.
- Downloads, transcripts, frames and contact sheets are local files. The default download directory is `~/Downloads/codex-telegram`. The shared backend can write diagnostics to `~/.config/codex-telegram/run/backend.log`. Custom paths and environment options can change storage locations.

## Network and retention

Telethon communicates with Telegram, directly or through an optional proxy you configure. The plugin operates without a publisher-hosted message service. Setup may download software packages. Optional media inspection can download transcription dependencies and model weights and processes the selected files locally.

The plugin sets no automatic expiry for saved credentials, cache files, downloads, generated media or logs. They remain until replaced or removed. The CLI logout command clears saved local credentials. Stop running backends and remove environment overrides as appropriate. To revoke access, use Telegram’s active-session controls or the separately authorized MCP logout tool. Logout does not erase cached messages or downloaded files.

Stop the backend before removing a cache and its matching SQLite `-wal` and `-shm` files. Delete downloaded files, derived media and logs separately. Deleting local files does not remove content held by Telegram, recipients or your agent host. Never post credentials or private chat data in public support issues.
