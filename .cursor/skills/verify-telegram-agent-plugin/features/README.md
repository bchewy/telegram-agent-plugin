# Telegram agent plugin verification map

Read the matching journey before driving the plugin.

## Baseline preconditions

- Run the skill helper from the repository root on Linux.
- Use the helper's fresh state and fake account `verification_stub`.
- Treat the run as ready after initialize, tools/list and a successful account read.

## Driving conventions

- Use MCP tool names as stable handles.
- Run every recipe through `scripts/verify` and retain the evidence path.
- Use a new run for each journey. The fake only contains synthetic data.

## Proof and skip reporting

- Capture MCP requests and responses with the mode and exit code.
- Compare fake side effects with the returned tool result.
- For an unreachable entry point, report the attempted action and missing fixture.
- Record public tools without a mapped call as discovery only.

## Feature entry contract

Each file lists the public behavior, user entry point, exact command, observable proof and gaps.

## Features

- [Plugin and account](plugin-account.md) covers manifests, MCP discovery and account reads.
- [Chats and history](chats-history.md) covers opening a dialog and reading recent history.
- [Sending and guarded changes](sending-guarded-changes.md) covers a fake text send and logout refusal.
- [Backend continuity](backend-continuity.md) covers timeouts, restart and legacy process handling.
- [Contacts](contacts.md) covers discovery for contact lookup and changes.
- [Media](media.md) covers discovery for media transfer.
- [Message cache](cache.md) covers discovery for cache indexing and lookup.
- [Groups and channels](groups.md) covers discovery for membership and group management.
- [Other chat actions](extras.md) covers discovery for drafts, reactions and polls.
