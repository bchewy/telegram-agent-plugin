from __future__ import annotations

import os

from mcp.types import ToolAnnotations

# A public username or arbitrary chat/file destination is open-world. Reads of
# the caller's own account are bounded. Use the most consequential mode each
# tool permits (including optional auto-sync, takeout and overwrites).
PRIVATE_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False, destructiveHint=False)
OPEN_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True, destructiveHint=False)
OPEN_ADD = ToolAnnotations(readOnlyHint=False, openWorldHint=True, destructiveHint=False)
PRIVATE_ADD = ToolAnnotations(readOnlyHint=False, openWorldHint=False, destructiveHint=False)
PRIVATE_CHANGE = ToolAnnotations(readOnlyHint=False, openWorldHint=False, destructiveHint=True)
OPEN_CHANGE = ToolAnnotations(readOnlyHint=False, openWorldHint=True, destructiveHint=True)

DESTRUCTIVE_ENV = "CODEX_TELEGRAM_ALLOW_DESTRUCTIVE"
_TRUE_VALUES = {"1", "true", "yes", "on"}


def destructive_allowed() -> bool:
    value = os.getenv(DESTRUCTIVE_ENV, "")
    return value.strip().casefold() in _TRUE_VALUES


def require_confirmation(tool_name: str, confirm: bool) -> None:
    if confirm is not True:
        raise RuntimeError(
            f"Refusing {tool_name}. Obtain explicit approval for the exact action "
            "and destination before passing confirm=True."
        )


def require_destructive(tool_name: str, confirm: bool) -> None:
    if destructive_allowed() and confirm is True:
        return
    raise RuntimeError(
        f"Refusing {tool_name}. "
        f"Set {DESTRUCTIVE_ENV}=1 and pass confirm=True."
    )
