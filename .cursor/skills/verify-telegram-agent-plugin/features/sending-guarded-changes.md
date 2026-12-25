# Sending and guarded changes

A user sends text to a peer. A guarded account action requires both confirmation and server opt-in.

## Sub-features

- `text-send` returns the new message and records one fake send.
- `logout-refusal` rejects the requested change with server opt-in absent.

## How to get to it (user POV)

- Call `send_message` with a chat reference and text.
- Call `logout` with `confirm=true` through MCP.

## Driving it with scripts/verify

Preconditions:

- Use the seeded peer and keep destructive opt-in absent.

- **Send text.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify send`. Expect message 701 with the submitted text and exactly one matching fake event.
- **Request logout.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify guard`. Expect an MCP tool error containing `Refusing logout` and no fake event.

## Gotchas

- The send remains in the fake. Replies, other message mutations, and group administration need additional fixtures.
