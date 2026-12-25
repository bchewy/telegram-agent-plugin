---
name: verify-telegram-agent-plugin
description: Verify the Telegram agent plugin over MCP stdio when changing its manifests, Telegram tools, shared backend, or recovery behavior.
---

# Verify the Telegram agent plugin

Run from the repository root on Linux with `/proc`, pidfds, Python 3.11+ and `uv`. Read the [feature map](features/README.md) before choosing a journey.

## Launch

```bash
.cursor/skills/verify-telegram-agent-plugin/scripts/verify all
```

The helper installs the editable checkout and its dev dependencies with `uv` in a fresh temporary virtualenv. It launches the real `codex-telegram serve` console entry point and lets it start its shared backend. `READY shared` means MCP initialize, initialized notification, tools/list and a fake-account read succeeded. Every invocation starts from empty private state.

## Doctor

```bash
.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor
```

This read-only journey checks the portable manifests against the vendored schemas, checks that the manifest points at the checkout's serve entry point, and proves that a backend created by this run serves a read on its owner-only Unix socket. Run it first when setup or reachability looks wrong.

## Drive

```bash
.cursor/skills/verify-telegram-agent-plugin/scripts/verify read
.cursor/skills/verify-telegram-agent-plugin/scripts/verify guard
.cursor/skills/verify-telegram-agent-plugin/scripts/verify send
.cursor/skills/verify-telegram-agent-plugin/scripts/verify recovery
.cursor/skills/verify-telegram-agent-plugin/scripts/verify legacy
.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite
```

`all` runs every stdio journey and manifest check. `suite` runs both pytest directories, using the repo's own subprocess fakes and relocating the synthetic encryption fixture filename. See each feature file for the expected response and side effect.

## Evidence

Keep the `Evidence:` path printed for each run. Its `run.log` records the verdicts, `stdio.jsonl` pairs the requests with responses, and `fake.jsonl` records fake connection lifecycles and sends. Proxy and backend logs record startup and errors. Report the mode, exit code and path. A recovery error can be valid proof of a bounded timeout, but recovery also requires a fresh client and a successful subsequent read. A send requires exactly one matching fake event. Python blocks outbound sockets, and the credential lookup and Telethon factory are replaced before the production entry point runs.

## Cleanup

The helper closes its stdio subprocesses, reaps children it started, and removes the temporary runtime directories. It copies the backend log before deleting runtime state. `CLEANUP complete` and the retained `run.log` confirm teardown and evidence retention. Keep the evidence directory for the report.

## Helpers

Use the `scripts/verify` invocations above. `drive.py`, `isolation.py` and `fake_telegram.py` are internal Python modules loaded by the helper. The helper rejects an explicitly unsafe config override and always creates a unique config under `/tmp`. Its child environment excludes inherited credentials and keyring access. Keep all invocations on this isolated path.

## Open PR coverage

- **#9, `cursor/backend-self-healing-46b0`.** The recovery journey holds a fake sender RPC until disconnect, then checks for a bounded MCP error, disconnect with the sender offset cleared, a fresh client without overlap in the same backend, and a successful next read. The separate backend-death scenario verifies restart on the original stdio connection. Use the branch's own recovery tests for its additional SecurityError storm, orphan supervisor and delivery ambiguity paths.
- **#7, `cursor/telegram-socks-dep-timeout-2a06`.** Covers stdio compatibility and bounded error handling only. The fake bypasses SOCKS transport, and the verifier overrides the timeout for a short run.

## Gotchas

- On main, the wedge produces a bounded proxy error but leaves the sender connected. The same-backend reset assertion fails. The run continues through the independent backend restart and legacy scenarios and exits nonzero.
- The legacy sweep can signal only the direct-stdio fixture identified by a pidfd retained by this runner. A dead registered proxy tests registry pruning. The controls are Linux-specific.
- The fixture has one account, one peer and one history message. The map records the limited coverage of tool groups beyond these fixtures.

Use `/maintain-verification-skill` when the public MCP surface or recovery contract changes.
