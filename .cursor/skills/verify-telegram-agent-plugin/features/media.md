# Media

A user can upload and download attachments.

## Sub-features

- `media` covers media transfer.

## How to get to it (user POV)

- Choose `get_media_info`, `download_media` or `send_document` from the Telegram MCP tool list.

## Driving it with scripts/verify

Preconditions:

- Use the baseline fake account. This fixture supports discovery for this group.

- **Discover tools.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify doctor`. Inspect the `tools/list` response in `stdio.jsonl` for the tool and argument schema.
- **Run existing tests.** Run `.cursor/skills/verify-telegram-agent-plugin/scripts/verify suite` for the repo's fixtures.

## Gotchas

- An end-to-end tool call for this group needs synthetic files, file permissions and fake upload or download results. Report this journey as discovery only until the call and result can be captured.
