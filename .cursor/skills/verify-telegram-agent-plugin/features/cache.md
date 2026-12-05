# Message cache

A user can index Telegram history and query it locally.

## Sub-features

- `cache` covers cache indexing and lookup.

## How to get to it (user POV)

- Choose `cache_status`, `sync_chat_cache` or `search_cache` from the Telegram MCP tool list.

## Driving it with scripts/verify

Preconditions:

- Use the baseline fake account. This fixture supports discovery for this group.

- **Discover tools.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Inspect the `tools/list` response in `stdio.jsonl` for the tool and argument schema.
- **Run existing tests.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite` for the repo's fixtures.

## Gotchas

- An end-to-end tool call for this group needs seeded history and a disposable populated cache. Report this journey as discovery only until the call and result can be captured.
