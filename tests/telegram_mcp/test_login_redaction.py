from __future__ import annotations

from codex_telegram.__main__ import _redact_phone


def test_redact_phone_masks_middle_digits():
    assert _redact_phone("+15555555555") == "+15*******55"


def test_redact_phone_masks_short_values_entirely():
    assert _redact_phone(None) is None
    # Values too short to keep a meaningful prefix/suffix are fully masked
    # rather than printed in cleartext.
    assert _redact_phone("1234") == "****"
    assert _redact_phone("12345") == "*****"


async def test_login_uses_hidden_prompts_and_discards_error_details(monkeypatch, capsys):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    import pytest
    from codex_telegram import auth

    prompt = Mock(side_effect=["42", "sample", "dummy", "unused"])
    monkeypatch.setattr(auth, "prompt_secret", prompt)
    client = SimpleNamespace(
        connect=AsyncMock(), disconnect=AsyncMock(),
        send_code_request=AsyncMock(return_value=SimpleNamespace(phone_code_hash="stub")),
        sign_in=AsyncMock(side_effect=auth.SessionStoreError("private test detail")),
    )
    monkeypatch.setattr(auth, "_build_client", lambda *_: client)
    with pytest.raises(RuntimeError, match="login failed") as exc:
        await auth.login_interactive()
    assert prompt.call_count == 4
    assert "private test detail" not in str(exc.value)
    assert capsys.readouterr() == ("", "")
    client.disconnect.assert_awaited_once()


def test_no_echoing_fallback_for_secrets(monkeypatch):
    import warnings
    import pytest
    from codex_telegram import session_store

    def fallback(prompt):
        warnings.warn("echo enabled", session_store.getpass.GetPassWarning)
        raise AssertionError("must stop before reading input")

    monkeypatch.setattr(session_store.getpass, "getpass", fallback)
    with pytest.raises(session_store.SessionStoreError, match="hidden input"):
        session_store.prompt_secret("test")
