---
name: telegram-manage-groups
description: Use when Telegram groups, channels, members, or admins are requested.
---

1. Confirm whether the target is a basic group, supergroup, or channel because Telegram permissions differ.
2. Use:
   - `create_group` or `create_channel` for creation
   - `add_member` / `remove_member` for membership changes
   - `promote_admin` / `demote_admin` for role changes
   - `set_chat_title` / `set_chat_about` for metadata updates
   - `get_members` / `get_admins` for inspection
   - `leave_chat` / `delete_chat` for exit/removal flows
3. Obtain explicit approval for the exact target and action before making changes. Destructive tools require operator opt-in and `confirm=true`. Never enable this yourself. Approval to delete a group does not authorize leaving it on failure. Leave `leave_on_failure` false unless the user explicitly approved both actions.
4. If Telegram rejects the action due to missing admin rights, surface that directly and suggest the smallest next step.
5. After any mutation, summarize the resulting state instead of just saying it succeeded.
