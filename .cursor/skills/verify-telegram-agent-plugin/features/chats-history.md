# Chats and history

A user opens a chat by reference and reads its recent messages.

## Sub-features

- `dialog-open` resolves the seeded peer.
- `dialog-history` returns its seeded recent message.

## How to get to it (user POV)

- Call `get_dialog` with `chat_ref=user:424242` over MCP.

## Driving it with scripts/verify

Preconditions:

- The fake contains peer `user:424242` and history message 700.

- **Open dialog.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify read`. Expect the same chat reference and recent message ID 700 in the tool response.

## Gotchas

- Search, unread scans, takeout, bulk history and dialog mutations need additional fixtures.
