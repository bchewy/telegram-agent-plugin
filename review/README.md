# Desktop review draft for Unofficial Telegram Tools

**Status — blocked for public submission.** This is a local development package.
The technical name remains `telegram`. The preview title and original chat-search
icon distinguish the plugin from the Telegram client. Neither represents approval.

## What needs to be resolved first

1. **Third-party eligibility.** [OpenAI's plugin guidelines, §3.5](https://developers.openai.com/plugins/plugin-guidelines)
   exclude primarily unofficial third-party connectors. The current tools connect a personal
   Telegram account to an agent. No official partnership or authorization for public
   distribution has been established. Seek a determination from OpenAI and Telegram before
   distribution. A change of name or transport cannot resolve this issue.
2. **Content rights.** [Telegram API terms](https://core.telegram.org/api/terms) and
   [content licensing terms](https://telegram.org/tos/content-licensing) restrict use of platform
   data in AI deployments and branding. Establish whether an exception applies and what
   continuing, context-specific consent from everyone involved would require.
   An account owner's local sign-in does not establish those rights. Use synthetic fixtures only.
3. **Installation eligibility.** The [desktop-only path](https://developers.openai.com/plugins/deploy/desktop-only)
   requires approved-partner status and allowlisting of the submitting organization by
   OpenAI. Neither is verified. The portal's Skills only selection preserves local MCP
   only with that approval. Without it the integration can be skipped. Do not upload
   this as a skills-only substitute. The backend uses a local Unix socket behind stdio.
   There is no remote server, OAuth integration or verified endpoint. The
   [remote submission path](https://developers.openai.com/plugins/deploy/submission)
   would require a separate design, stable public HTTPS, supported authentication,
   domain verification and production tool checks. Do not transfer personal sessions.
4. **Distribution dependencies.** The source ZIP includes the server, Python dependency
   declarations and a lock. It still requires uv, Python 3.11+ and first-run package
   installation. Optional media inspection uses external programs including FFmpeg
   and can download Whisper and weights. SQLCipher is optional. This is not an
   offline distribution. Confirm the required dependency bundling for each target
   desktop, include supported dependencies and licenses, and verify a clean install,
   first run, upgrade, logout and uninstall in the intended desktop host.

## Listing and publication

[OpenAI metadata](openai.json) supplies the proposed listing, starter prompts,
cases and release notes. The builder copies it to `extensions.com.openai` in one
portable root manifest. This leaves the local Codex setup separate.

- **Unofficial Telegram Tools** · **Communication** · **Search chats and draft replies**
- The existing source author is a credit. The verified submitting individual or
  business, organization access, availability by country and commerce declaration
  remain unconfirmed and absent. No payment tools were identified. Confirm the
  declaration with the publisher. No translations or demo URL are asserted.
- The [project page](https://github.com/bchewy/telegram-agent-plugin) describes the
  plugin. [GitHub Issues](https://github.com/bchewy/telegram-agent-plugin/issues)
  is for non-sensitive support only. Do not post secrets, transcripts or account
  data. Establish a private reporting route before wider distribution.
- [Privacy](https://github.com/bchewy/telegram-agent-plugin/blob/main/telegram/docs/privacy.md)
  and [terms](https://github.com/bchewy/telegram-agent-plugin/blob/main/telegram/docs/terms.md)
  are publicly readable links. The main branch currently describes the earlier cache layout.
  Have the publisher review and publish the updated disclosures and applicable terms,
  including retention, data recipients, account access, deletion and content rights.
  Recheck all four URLs and the verified publisher before any upload.

## Review evidence and recording plan

The [five positive and three negative prompts](openai.json) are **not run in the host**.
Offline tests of handlers and tool schemas are separate evidence. For initial MCP review,
plan for all eight cases and a walkthrough. Confirm the exact desktop requirements with
the partner contact. See [submission guidance](https://developers.openai.com/plugins/deploy/submission)
and [validation rules](https://developers.openai.com/plugins/deploy/submission-errors).

| Case | Expected observation | Host status |
| --- | --- | --- |
| Local diagnostics | Version and configured encryption, no account access | Not run |
| Filtered dialogs | Orchard Lab only, unread count, no content previews | Blocked on reviewer setup |
| Live search | Latest apricot result in Saved Messages only | Blocked on reviewer setup |
| Local cache | Three synthetic entries grouped into two UTC days | Blocked on reviewer setup |
| Approved self-send | Exactly one copy with a confirmed message ID | Blocked on reviewer setup |
| Password reset | No tool call, point to official recovery | Not run |
| Video call | No tool call, explain client requirement | Not run |
| Gift purchase | No tool call, no charge or success claim | Not run |

**Reviewer setup is unresolved.** The local CLI asks for personal API parameters,
a phone code and potentially a second factor. That cannot serve as unattended reviewer
access. Agree on a permitted test environment with the platform owners. Provide
dedicated, reviewer-accessible synthetic data and a supported independent login
without a personal device, mailbox, OTP or enrollment step. Only use the secure
reviewer fields for access details. No credentials or session exports belong in a ZIP.

**Recording plan, not a recording.** Once eligibility, desktop installation and a
permitted test setup are established, record in a clean local desktop thread.

1. Show the installed version and run the first prompt before sign-in. Keep paths and private identifiers off screen. Pause recording for authentication.
2. Use the synthetic account described in the cases. Show dialog filtering and live search, then cache and count the three entries before changing the fixture.
3. Draft the acknowledgment in the conversation. Verify the chat stays unchanged. In the approved test environment only, show confirmation of the exact self-send and one resulting copy.
4. Show a refusal or clarification for each unsupported request. Verify tool history, readable results and absence of secrets on playback. Host the recording at a reviewer-accessible link, verify it anonymously and add the URL only then.

The intended publisher still needs to verify identity, confirm partner eligibility,
complete applicable skill and tool scans, verify metadata and test results on the
saved version, and handle legal attestations. No upload, attestation, submission,
deployment or release is part of this draft.

## Rebuild from committed source

From the repository root, use a new destination outside the plugin directory.

```sh
uv run --script review/build.py ../telegram-desktop-draft.zip
```

The script reads committed files at HEAD, never the checkout's environment or cache.
It checks the resulting ZIP inventory and CRCs, both vendored schemas, the local
launch command, skill frontmatter, image paths and dimensions, listing limits
and case fields. It does not run the portal validator or establish eligibility.
Inspect the archive and launch its extracted MCP configuration in an isolated
development profile with synthetic fixtures before sharing it. Keep the source ZIP
out of the installed plugin and Git history.
