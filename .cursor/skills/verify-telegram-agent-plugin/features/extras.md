# Other chat actions

A user can work with drafts, reactions and polls.

## Sub-features

- `extras` covers drafts, reactions and polls.

## How to get to it (user POV)

- Choose `get_drafts`, `add_reaction` or `send_poll` from the Telegram MCP tool list.

## Driving it with scripts/verify

Preconditions:

- Use the baseline fake account. This fixture supports discovery for this group.

- **Discover tools.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Inspect the `tools/list` response in `stdio.jsonl` for the tool and argument schema.
- **Run existing tests.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite` for the repo's fixtures.

## Gotchas

- An end-to-end tool call for this group needs message, draft and poll fixtures with observable mutations. Report this journey as discovery only until the call and result can be captured.
