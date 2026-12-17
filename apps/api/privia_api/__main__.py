"""``privia-api`` entry point."""

from __future__ import annotations

import argparse
import os
import sys
import threading
from typing import Any

from privia_shared.config import get_settings
from privia_shared.errors import ConfigurationError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="privia-api", description="Run the PRIVIA backend")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--reload", action="store_true", help="Auto-reload on code changes")
    parser.add_argument(
        "--offline", action="store_true", help="Disable outbound network integrations"
    )
    parser.add_argument("--log-level", default=None)
    parser.add_argument(
        "--check-tls",
        action="store_true",
        help="Report the CA certificates outgoing TLS connections trust, then exit",
    )
    args = parser.parse_args(argv)

    if args.check_tls:
        return check_tls()

    settings = get_settings()
    try:
        warnings = settings.validate_startup()
    except ConfigurationError as exc:
        print("PRIVIA cannot start:\n", file=sys.stderr)
        for problem in exc.details.get("problems", []):
            print(f"  - {problem}", file=sys.stderr)
        return 2
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)

    import uvicorn

    from .app import create_app

    host = args.host or settings.privia_host
    port = args.port or settings.privia_port
    print(f"PRIVIA listening on http://{host}:{port}  (docs at /docs)", file=sys.stderr)
    if args.reload:
        uvicorn.run(
            "privia_api.app:create_app",
            factory=True,
            host=host,
            port=port,
            reload=True,
            log_level=(args.log_level or settings.log_level).lower(),
        )
    else:
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(settings, offline=args.offline),
                host=host,
                port=port,
                log_level=(args.log_level or settings.log_level).lower(),
            )
        )
        if os.environ.get("PRIVIA_EXIT_ON_STDIN_EOF") == "1":
            watch_parent(server)
        server.run()
    return 0


def check_tls() -> int:
    """Used by the release smoke test on the frozen backend.

    Exit 0 only when PRIVIA's TLS context trusts some CA certificates, so a
    packaged app can never again ship unable to verify Gemini Live or a mail
    server (2.0.0 on macOS). Prints a count, never certificate contents.
    """
    from privia_shared.tls import client_context

    count = client_context().cert_store_stats().get("x509_ca", 0)
    print(f"tls: {count} CA certificates trusted")
    return 0 if count > 0 else 1


def watch_parent(server: Any) -> threading.Thread:
    """Shut down when the desktop shell that started us goes away.

    The shell keeps our stdin open for as long as it runs. When it exits, or
    crashes, the operating system closes the pipe and the read below returns.
    This works the same on macOS, Linux and Windows, unlike polling a parent
    process id (on Windows ``os.kill(pid, 0)`` would terminate that process).
    """

    def wait_for_eof() -> None:
        stream = sys.stdin.buffer if sys.stdin is not None else None
        if stream is None:
            return
        try:
            while stream.read(1024):
                pass
        except (OSError, ValueError):
            pass
        server.should_exit = True
        # Give uvicorn a moment to finish in-flight requests, then make sure.
        threading.Timer(5.0, lambda: os._exit(0)).start()

    thread = threading.Thread(target=wait_for_eof, name="privia-parent-watch", daemon=True)
    thread.start()
    return thread


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
