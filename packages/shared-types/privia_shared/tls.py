"""Certificate checking for PRIVIA's own TLS connections.

httpx brings Mozilla's CA bundle (certifi) with it. Connections made with the
standard library or the websockets package rely on ``ssl.create_default_context``
instead, which reads the operating system's certificate locations. In the
packaged desktop app on macOS those locations belong to the build machine's
OpenSSL and hold nothing, so every certificate is refused
(``SSLCertVerificationError``): Gemini Live and email over IMAP/SMTP failed even
though the same calls worked from source.

:func:`client_context` trusts the certifi bundle and whatever the system adds
on top. Verification is never relaxed: hostnames are checked and a certificate
is required.
"""

from __future__ import annotations

import ssl
from functools import lru_cache

import certifi


@lru_cache(maxsize=1)
def client_context() -> ssl.SSLContext:
    """A verifying client context for outgoing TLS connections."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=certifi.where())
    # Also trust the system store where there is one (Windows, Linux, corporate
    # roots). On a packaged macOS app this adds nothing, which is fine.
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context
