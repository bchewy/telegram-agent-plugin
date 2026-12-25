# Contacts

A user can look up and manage Telegram contacts.

## Sub-features

- `contacts` covers contact lookup and changes.

## How to get to it (user POV)

- Choose `get_contacts`, `resolve_username` or `delete_contact` from the Telegram MCP tool list.

## Driving it with scripts/verify

Preconditions:

- Use the baseline fake account. This fixture supports discovery for this group.

- **Discover tools.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Inspect the `tools/list` response in `stdio.jsonl` for the tool and argument schema.
- **Run existing tests.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite` for the repo's fixtures.

## Gotchas

- An end-to-end tool call for this group needs a seeded contact list and mutable contact state. Report this journey as discovery only until the call and result can be captured.
