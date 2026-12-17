#!/usr/bin/env python3
"""Smoke-test a frozen backend sidecar exactly the way the desktop shell runs it.

    python packaging/backend/smoke_test.py path/to/privia-backend-<triple>[.exe]

Checks, in a throwaway data directory:

1. it starts and answers ``/health`` within the time limit,
2. it refuses ``/api/v1/status`` without the per-launch token and serves it with it,
3. it created and migrated its SQLite database from the bundled SQL files,
4. it refuses a foreign ``Host`` header (DNS-rebinding protection),
5. a Notebook can read a PDF and answer from it with a citation (pypdf and the
   notebook package were bundled),
6. the voice agent's WebSocket opens with the token and refuses without it
   (uvicorn's WebSocket support and the voice packages were bundled),
7. it exits on its own once its stdin closes, as it does when the shell quits,
8. its outgoing TLS connections trust CA certificates even on a machine whose
   system store it cannot read (``--check-tls`` with the store hidden), which
   is how the packaged macOS app runs.

Exit code 0 means every check passed.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

START_TIMEOUT = 60.0
EXIT_TIMEOUT = 15.0
#: A one-page PDF whose only text is the sentence below.
SMOKE_PDF = base64.b64decode(
    "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvRm9udCAvU3VidHlwZSAvVHlwZTEgL0Jhc2VGb250IC9IZWx2ZXRp"
    "Y2EgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL0xlbmd0aCA4NCA+PgpzdHJlYW0KQlQgL0YxIDExIFRmIDcyIDcyMCBU"
    "ZCAxNCBUTAooUFJJVklBIHNpZGVjYXIgc21va2UgdGVzdDogcHlwZGYgaXMgYnVuZGxlZC4pIFRqIFQqCkVUCmVu"
    "ZHN0cmVhbQplbmRvYmoKMyAwIG9iago8PCAvVHlwZSAvUGFnZSAvUGFyZW50IDQgMCBSIC9NZWRpYUJveCBbMCAw"
    "IDYxMiA3OTJdIC9SZXNvdXJjZXMgPDwgL0ZvbnQgPDwgL0YxIDEgMCBSID4+ID4+IC9Db250ZW50cyAyIDAgUiA+"
    "PgplbmRvYmoKNCAwIG9iago8PCAvVHlwZSAvUGFnZXMgL0tpZHMgWzMgMCBSXSAvQ291bnQgMSA+PgplbmRvYmoK"
    "NSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgNCAwIFIgPj4KZW5kb2JqCnhyZWYKMCA2CjAwMDAwMDAw"
    "MDAgNjU1MzUgZiAKMDAwMDAwMDAwOSAwMDAwMCBuIAowMDAwMDAwMDc5IDAwMDAwIG4gCjAwMDAwMDAyMTMgMDAw"
    "MDAgbiAKMDAwMDAwMDMzOSAwMDAwMCBuIAowMDAwMDAwMzk2IDAwMDAwIG4gCnRyYWlsZXIKPDwgL1NpemUgNiAv"
    "Um9vdCA1IDAgUiA+PgpzdGFydHhyZWYKNDQ1CiUlRU9GCg=="
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def request(port: int, path: str, token: str | None = None, host: str | None = None):
    headers = {}
    if token:
        headers["authorization"] = f"Bearer {token}"
    if host:
        headers["host"] = host
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
    try:
        with opener.open(req, timeout=5) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def send(port: int, method: str, path: str, token: str, body: bytes, content_type: str):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        method=method,
        headers={"authorization": f"Bearer {token}", "content-type": content_type},
    )
    try:
        with opener.open(req, timeout=30) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def notebook_check(port: int, token: str) -> str | None:
    """Read a PDF into a notebook and get a cited answer. None means it worked."""
    code, notebook = send(
        port, "POST", "/api/v1/notebooks", token, b'{"title": "Smoke test"}', "application/json"
    )
    if code != 200:
        return f"create notebook -> {code}"
    boundary = "privia-smoke"
    form = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            'filename="smoke.pdf"\r\nContent-Type: application/pdf\r\n\r\n'
        ).encode()
        + SMOKE_PDF
        + f"\r\n--{boundary}--\r\n".encode()
    )
    path = f"/api/v1/notebooks/{notebook['id']}"
    code, source = send(
        port,
        "POST",
        f"{path}/sources/upload",
        token,
        form,
        f"multipart/form-data; boundary={boundary}",
    )
    if code != 200 or (source or {}).get("pages") != 1:
        return f"PDF upload -> {code}: {source}"
    code, answer = send(
        port,
        "POST",
        f"{path}/ask",
        token,
        b'{"question": "What does the sidecar smoke test say is bundled?"}',
        "application/json",
    )
    message = (answer or {}).get("message") or {}
    if code != 200 or not message.get("citations"):
        return f"notebook answer -> {code}: {message.get('content')}"
    return None


def voice_check(port: int, token: str) -> str | None:
    """Open the voice socket the way the window does. None means it worked."""
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    url = f"ws://127.0.0.1:{port}/api/v1/voice/live"
    try:
        with connect(url, subprotocols=["privia.v1"], proxy=None, open_timeout=10):
            return "voice socket opened without the token"
    except InvalidStatus as exc:
        if exc.response.status_code != 403:
            return f"voice socket without token -> HTTP {exc.response.status_code}"
    with connect(
        url,
        subprotocols=["privia.v1", f"privia-token.{token}"],
        origin="privia://app",
        proxy=None,
        open_timeout=10,
    ) as ws:
        if ws.subprotocol != "privia.v1":
            return f"voice socket selected {ws.subprotocol!r}"
        # Speech recognition is disabled here, so the on-device engine must say so.
        ws.send(json.dumps({"type": "start", "mode": "local"}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            event = json.loads(ws.recv(timeout=15))
            if event.get("type") == "error":
                if event.get("code") == "STT_UNAVAILABLE":
                    return None
                return f"voice session error {event.get('code')}: {event.get('message')}"
    return "voice session never answered"


def tls_check(binary: str) -> str | None:
    """2.0.0's Mac app could not verify any certificate (Gemini Live, mail)."""
    with tempfile.TemporaryDirectory() as empty:
        env = dict(
            os.environ,
            PRIVIA_DATA_DIR=empty,
            # Hide the system store, as on a user's Mac.
            SSL_CERT_FILE=os.path.join(empty, "none.pem"),
            SSL_CERT_DIR=os.path.join(empty, "none"),
        )
        result = subprocess.run(
            [binary, "--check-tls"],
            capture_output=True,
            text=True,
            env=env,
            timeout=START_TIMEOUT,
            check=False,
        )
    if result.returncode != 0:
        return f"TLS check failed: {(result.stdout + result.stderr).strip()[-300:]}"
    print(f"ok   {result.stdout.strip()} with the system store hidden")
    return None


def main(binary: str) -> int:
    token = secrets.token_hex(32)
    port = free_port()
    failures: list[str] = []
    problem = tls_check(binary)
    if problem is not None:
        failures.append(problem)

    with tempfile.TemporaryDirectory() as data_dir:
        env = dict(
            os.environ,
            PRIVIA_DATA_DIR=data_dir,
            PRIVIA_API_TOKEN=token,
            PRIVIA_EXIT_ON_STDIN_EOF="1",
            APP_ENV="production",
            STT_PROVIDER="disabled",
        )
        started = time.monotonic()
        process = subprocess.Popen(
            [binary, "--host", "127.0.0.1", "--port", str(port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        try:
            health = None
            while time.monotonic() - started < START_TIMEOUT:
                if process.poll() is not None:
                    break
                try:
                    health = request(port, "/health")
                    break
                except OSError:
                    time.sleep(0.25)
            if not health or health[0] != 200:
                failures.append(f"did not answer /health within {START_TIMEOUT:.0f}s")
            else:
                print(
                    f"ok   /health in {time.monotonic() - started:.1f}s (v{health[1]['version']})"
                )

                code, _ = request(port, "/api/v1/status")
                (print if code == 401 else failures.append)(
                    f"{'ok  ' if code == 401 else ''} /api/v1/status without token -> {code}"
                )
                code, body = request(port, "/api/v1/status", token=token)
                schema = (body or {}).get("database", {}).get("schema_version", 0)
                if code == 200 and schema > 0:
                    print(f"ok   /api/v1/status with token, database schema v{schema}")
                else:
                    failures.append(f"/api/v1/status with token -> {code}, schema {schema}")
                code, _ = request(port, "/health", host="attacker.example")
                if code == 403:
                    print("ok   foreign Host header refused")
                else:
                    failures.append(f"foreign Host header -> {code} (expected 403)")
                problem = notebook_check(port, token)
                if problem is None:
                    print("ok   notebook read a PDF and answered with a citation")
                else:
                    failures.append(problem)
                problem = voice_check(port, token)
                if problem is None:
                    print("ok   voice socket: token required, session answered")
                else:
                    failures.append(problem)
        finally:
            assert process.stdin is not None
            process.stdin.close()  # what happens when the desktop shell exits
            try:
                process.wait(timeout=EXIT_TIMEOUT)
                print(f"ok   exited with code {process.returncode} after stdin closed")
            except subprocess.TimeoutExpired:
                failures.append(f"still running {EXIT_TIMEOUT:.0f}s after stdin closed")
                process.kill()
            output = process.stdout.read().decode(errors="replace") if process.stdout else ""

    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        print("\nLast output:\n" + "\n".join(output.splitlines()[-25:]))
        return 1
    print("sidecar smoke test passed")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
