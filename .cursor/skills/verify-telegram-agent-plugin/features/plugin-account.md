# Plugin and account

An MCP host loads Telegram and can read the current account.

## Sub-features

- `plugin-load` validates portable manifest structure and launch declaration.
- `mcp-discovery` initializes and lists public tools.
- `account-read` returns the current account.

## How to get to it (user POV)

- Connect the Telegram stdio MCP server in a host and call `get_me`.

## Driving it with scripts/verify

Preconditions:

- Use the fresh verifier state and seeded fake account.

- **Discover and read.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Expect `READY shared`, `verification_stub`, and `PASS doctor` with the schema and socket checks.

## Gotchas

- The manifests are validated locally. Installing the plugin in an external host and login, storage and session-management commands are outside this journey.
