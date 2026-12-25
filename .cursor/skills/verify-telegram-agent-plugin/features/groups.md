# Groups and channels

A user can manage members, channels and groups.

## Sub-features

- `groups` covers membership and group management.

## How to get to it (user POV)

- Choose `get_members`, `create_group` or `remove_member` from the Telegram MCP tool list.

## Driving it with scripts/verify

Preconditions:

- Use the baseline fake account. This fixture supports discovery for this group.

- **Discover tools.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Inspect the `tools/list` response in `stdio.jsonl` for the tool and argument schema.
- **Run existing tests.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite` for the repo's fixtures.

## Gotchas

- An end-to-end tool call for this group needs a group, members, and role or permission fixtures. Report this journey as discovery only until the call and result can be captured.
