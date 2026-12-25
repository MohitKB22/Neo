"""LM Studio as a second local model app, against a fake LM Studio server."""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from privia_llm.base import ChatMessage, GenerationOptions
from privia_llm.providers.lmstudio import LMStudioProvider
from privia_shared.config import Settings

MODELS = ["qwen2.5-7b-instruct", "text-embedding-nomic-embed-text-v1.5"]


class FakeLMStudio(BaseHTTPRequestHandler):
    requests: list[dict[str, Any]] = []
    reject_schema = False

    def log_message(self, *args: Any) -> None:  # quiet
        pass

    def _json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            self._json(200, {"data": [{"id": m, "object": "model"} for m in MODELS]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        FakeLMStudio.requests.append(body)
        if body.get("model") not in MODELS:
            self._json(404, {"error": {"message": f"Model {body.get('model')} not found"}})
            return
        if "response_format" in body and FakeLMStudio.reject_schema:
            self._json(400, {"error": {"message": "response_format not supported"}})
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for piece in ("Hello ", "from ", "LM Studio"):
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        content = '{"ok": true}' if "response_format" in body else "Hello from LM Studio"
        self._json(
            200,
            {
                "model": body["model"],
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 4},
            },
        )


@pytest.fixture
def lmstudio(settings: Settings) -> Iterator[str]:
    FakeLMStudio.requests = []
    FakeLMStudio.reject_schema = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeLMStudio)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    object.__setattr__(settings, "lmstudio_base_url", url)
    yield url
    server.shutdown()


def _closed_port() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


# -- the provider ----------------------------------------------------------------


async def test_health_lists_chat_models_only(lmstudio: str) -> None:
    provider = LMStudioProvider("qwen2.5-7b-instruct", f"{lmstudio}/v1")
    try:
        assert await provider.list_models() == ["qwen2.5-7b-instruct"]
        info = await provider.health_check()
        assert info.available and info.location == "local"
        missing = LMStudioProvider("llama-3", lmstudio)
        assert not (await missing.health_check()).available
        await missing.close()
    finally:
        await provider.close()


async def test_not_running_says_how_to_start_it() -> None:
    provider = LMStudioProvider("qwen2.5-7b-instruct", _closed_port())
    info = await provider.health_check()
    assert not info.available
    assert "start its local server" in info.detail
    await provider.close()


async def test_generate_stream_and_structured_output(lmstudio: str) -> None:
    provider = LMStudioProvider("qwen2.5-7b-instruct", lmstudio)
    try:
        result = await provider.generate([ChatMessage("user", "hi")])
        assert result.text == "Hello from LM Studio"
        assert result.provider == "lmstudio" and result.location == "local"

        chunks = [c async for c in provider.stream([ChatMessage("user", "hi")])]
        assert "".join(chunks) == "Hello from LM Studio"

        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
        assert await provider.structured_output([ChatMessage("user", "x")], schema) == {"ok": True}
        assert FakeLMStudio.requests[-1]["response_format"]["type"] == "json_schema"

        # A model that cannot follow a schema: Neo asks again without one.
        FakeLMStudio.reject_schema = True
        text = await provider.generate(
            [ChatMessage("user", "x")], GenerationOptions(json_schema=schema)
        )
        assert text.text == "Hello from LM Studio"
        assert "response_format" not in FakeLMStudio.requests[-1]
    finally:
        await provider.close()


def test_prompts_never_go_through_a_proxy(lmstudio: str) -> None:
    provider = LMStudioProvider("qwen2.5-7b-instruct", lmstudio)
    assert provider._get_client()._trust_env is False


# -- Settings: choosing LM Studio ---------------------------------------------------


def test_settings_show_both_apps_and_switch_to_lm_studio(lmstudio: str, api_client: Any) -> None:
    listing = api_client.get("/api/v1/models").json()
    apps = {a["id"]: a for a in listing["local_apps"]}
    assert apps["lmstudio"]["running"] is True
    assert apps["lmstudio"]["models"] == ["qwen2.5-7b-instruct"]
    assert apps["lmstudio"]["url"] == lmstudio

    refused = api_client.put(
        "/api/v1/models/local", json={"provider": "lmstudio", "model": "llama-3"}
    )
    assert refused.status_code == 400
    assert "Download it in LM Studio" in refused.json()["error"]["message"]

    chosen = api_client.put(
        "/api/v1/models/local", json={"provider": "lmstudio", "model": "qwen2.5-7b-instruct"}
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["local"]["available"] is True
    container = api_client.container
    assert container.router.local.name == "lmstudio"
    assert container.repositories.settings.get("local_llm_provider") == "lmstudio"
    hub = api_client.get("/api/v1/models/providers").json()
    assert hub["local"]["label"] == "LM Studio"
    assert hub["local"]["model"] == "qwen2.5-7b-instruct"

    # Chat is answered by LM Studio, on this computer.
    reply = api_client.post("/api/v1/chat", json={"message": "Tell me a fun fact about owls"})
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert "Hello from LM Studio" in body["response"]
    assert body["processing_location"] == "local"
    assert "qwen2.5-7b-instruct" in (body["model_used"] or "")


async def test_the_choice_survives_a_restart(lmstudio: str, settings: Settings, database) -> None:  # type: ignore[no-untyped-def]
    from privia_api.container import build_container

    first = build_container(settings, offline=True, configure_logs=False)
    first.repositories.settings.set("local_llm_provider", "lmstudio")
    first.repositories.settings.set("local_llm_model", "qwen2.5-7b-instruct")
    again = build_container(settings, offline=True, configure_logs=False)
    await again.startup()
    try:
        assert again.router.local.name == "lmstudio"
        assert again.router.local.model == "qwen2.5-7b-instruct"
    finally:
        await again.shutdown()
