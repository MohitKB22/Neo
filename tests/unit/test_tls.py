"""PRIVIA's own TLS connections carry their CA bundle and never relax checks.

Regression: the packaged macOS app refused every certificate on Gemini Live
and IMAP/SMTP (SSLCertVerificationError) because those connections used the
system store, which a frozen Python on macOS does not have.
"""

from __future__ import annotations

import imaplib
import smtplib
import ssl
from pathlib import Path
from typing import Any

import certifi
import pytest

from privia_integrations.email.smtp import SmtpEmailProvider
from privia_shared.tls import client_context
from privia_speech import live


def test_client_context_verifies_with_certifi_bundle() -> None:
    context = client_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] > 0


def test_client_context_trusts_certifi_even_without_system_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Simulate the packaged macOS app: the system locations hold nothing.
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", lambda self, purpose=None: None)
    client_context.cache_clear()
    try:
        context = client_context()
        bundled = ssl.create_default_context(cafile=certifi.where())
        assert context.cert_store_stats()["x509_ca"] == bundled.cert_store_stats()["x509_ca"]
        assert context.cert_store_stats()["x509_ca"] > 100
    finally:
        client_context.cache_clear()


async def test_gemini_live_connection_uses_the_bundled_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> object:
        seen.update(kwargs)
        return object()

    import websockets.asyncio.client as ws_client

    monkeypatch.setattr(ws_client, "connect", fake_connect)
    await live.default_connector("wss://example.invalid/live?key=secret")
    assert seen["ssl"] is client_context()
    assert seen["proxy"] is None


async def test_gemini_live_certificate_failure_names_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing_connect(url: str, **kwargs: Any) -> object:
        raise ssl.SSLCertVerificationError(f"certificate verify failed for {url}")

    import websockets.asyncio.client as ws_client

    monkeypatch.setattr(ws_client, "connect", failing_connect)
    with pytest.raises(live.LiveError) as caught:
        await live.default_connector("wss://example.invalid/live?key=secret-key-value")
    assert caught.value.kind == "network"
    assert "secret-key-value" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def _provider(tmp_path: Path, **overrides: Any) -> SmtpEmailProvider:
    options: dict[str, Any] = {
        "smtp_host": "smtp.example.invalid",
        "smtp_port": 465,
        "smtp_username": "me@example.invalid",
        "smtp_password": "app-password",
        "imap_host": "imap.example.invalid",
    }
    options.update(overrides)
    return SmtpEmailProvider(None, tmp_path, **options)  # type: ignore[arg-type]


def test_smtp_ssl_uses_the_bundled_context(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    class FakeSmtpSsl:
        def __init__(self, host: str, port: int, **kwargs: Any) -> None:
            seen.update(kwargs)

        def login(self, user: str, password: str) -> None:
            pass

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtpSsl)
    _provider(tmp_path, smtp_port=465)._smtp_connection()
    assert seen["context"] is client_context()


def test_smtp_starttls_uses_the_bundled_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = {}

    class FakeSmtp:
        def __init__(self, host: str, port: int, **kwargs: Any) -> None:
            pass

        def ehlo(self) -> None:
            pass

        def starttls(self, **kwargs: Any) -> None:
            seen.update(kwargs)

        def login(self, user: str, password: str) -> None:
            pass

    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    _provider(tmp_path, smtp_port=587)._smtp_connection()
    assert seen["context"] is client_context()


def test_imap_uses_the_bundled_context(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    class FakeImap:
        def __init__(self, host: str, port: int, **kwargs: Any) -> None:
            seen.update(kwargs)

        def __enter__(self) -> FakeImap:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def login(self, user: str, password: str) -> None:
            pass

        def select(self, folder: str, readonly: bool = False) -> None:
            pass

        def fetch(self, message_id: str, parts: str) -> tuple[str, list[object]]:
            return "NO", []

    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    assert _provider(tmp_path)._imap_fetch_one("1", "INBOX") is None
    assert seen["ssl_context"] is client_context()


def test_check_tls_flag_reports_trusted_certificates(capsys: pytest.CaptureFixture[str]) -> None:
    from privia_api.__main__ import main

    assert main(["--check-tls"]) == 0
    assert "CA certificates trusted" in capsys.readouterr().out


def test_check_tls_flag_fails_without_certificates(monkeypatch: pytest.MonkeyPatch) -> None:
    import privia_shared.tls as tls
    from privia_api.__main__ import check_tls

    empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(tls, "client_context", lambda: empty)
    assert check_tls() == 1


async def test_plain_websocket_urls_get_no_tls_context(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> object:
        seen.update(kwargs)
        return object()

    import websockets.asyncio.client as ws_client

    monkeypatch.setattr(ws_client, "connect", fake_connect)
    await live.default_connector("ws://127.0.0.1:9/live")
    assert seen["ssl"] is None
