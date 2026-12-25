# Backend continuity

An open MCP session can issue another request after a transport failure. New shared proxies can replace a stale direct serve.

## Sub-features

- `wedge-bound` returns a matching error when Telegram stalls.
- `sender-reset` replaces a wedged client in-process without overlap.
- `backend-restart` restores reads on the same stdio connection after backend death.
- `legacy-sweep` retires the isolated direct serve and prunes a stale proxy registration.

## How to get to it (user POV)

- Keep the MCP host connected while Telegram stalls or the backend exits.
- Start the shared-mode server after an old direct serve was left running.

## Driving it with scripts/verify

Preconditions:

- Run the verifier on Linux so the isolated process registry and pidfds are available.

- **Stall and restart.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify recovery`. Expect a bounded MCP error, a fake disconnect with offset zero followed by a fresh client in the same backend, and a successful read after backend process replacement.
- **Roll over from direct serve.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify legacy`. Expect `PASS legacy` after both process and registry checks.

## Gotchas

- Main times out the MCP request without resetting the sender. The verifier reports the failed reset and still checks backend restart.
- PR #9 adds recovery paths beyond this fixture, including parent loss and a security error storm.
