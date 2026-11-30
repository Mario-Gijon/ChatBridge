"""Pruebas locales del adaptador Playwright; no usan servicios externos."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import shutil
import threading
import unittest

from chatbridge.browser import (
    BrowserAuthorizationError,
    BrowserConnectionError,
    BrowserDuplicateSendError,
    BrowserPageSelectors,
    BrowserSupervisor,
    BrowserSupervisorError,
    BrowserTimeoutError,
)
from chatbridge.config import ChatBridgeConfig
from chatbridge.mock import MockDeveloper
from chatbridge.session import SessionRunner, SessionState


def _selectors() -> BrowserPageSelectors:
    return BrowserPageSelectors(
        composer="#composer",
        send_button="#send",
        assistant_messages="article[data-role='assistant']",
        streaming_indicator="#streaming",
        human_intervention="#human",
        error_indicator="#error",
    )


class BrowserAuthorizationTests(unittest.TestCase):
    def test_only_explicit_matching_secure_origin_is_accepted(self):
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor(
                "http://example.com/chat",
                authorized_origin="http://example.com",
                selectors=_selectors(),
            )
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor(
                "https://example.com/chat",
                authorized_origin="https://other.example",
                selectors=_selectors(),
            )
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor(
                "https://user:secret@example.com/chat",
                authorized_origin="https://example.com",
                selectors=_selectors(),
            )
        with self.assertRaises(BrowserAuthorizationError):
            BrowserSupervisor(
                "https://example.com/chat?query=blocked",
                authorized_origin="https://example.com",
                selectors=_selectors(),
            )

    def test_loopback_http_is_allowed_for_controlled_local_fixture(self):
        supervisor = BrowserSupervisor(
            "http://127.0.0.1:8000/chat",
            authorized_origin="http://127.0.0.1:8000",
            selectors=_selectors(),
        )
        self.assertEqual(supervisor._origin, "http://127.0.0.1:8000")


class _FixtureServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, *, mode: str):
        self.mode = mode
        self.sent_messages: list[str] = []
        super().__init__(address, handler)


class _FixtureHandler(BaseHTTPRequestHandler):
    server: _FixtureServer

    def log_message(self, format, *args):
        # No request bodies or page content in test logs.
        return

    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://example.invalid/unauthorized")
            self.end_headers()
            return
        if self.path != "/chat":
            self.send_error(404)
            return
        mode = json.dumps(self.server.mode)
        initial = json.dumps("BEGIN_CODEX_PROMPT\nPrimer prompt\nEND_CODEX_PROMPT")
        page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>ChatBridge local fixture</title>
<style>article {{ white-space: pre-wrap; }}</style></head>
<body>
  <article data-role="assistant" data-message-id="old">Respuesta anterior</article>
  <textarea id="composer"></textarea><button id="send">Enviar</button>
  <div id="streaming" hidden>Generando</div>
  <div id="human" hidden>Intervención humana requerida</div>
  <div id="error" hidden>Error controlado</div>
  <script>
    const mode = {mode};
    function pushAssistant(text, id) {{
      const node = document.createElement('article');
      node.dataset.role = 'assistant'; node.dataset.messageId = id;
      document.body.appendChild(node);
      const indicator = document.querySelector('#streaming');
      indicator.hidden = false;
      let position = 0;
      function step() {{
        position = Math.min(position + 7, text.length);
        node.textContent = text.slice(0, position);
        if (position < text.length) setTimeout(step, 12);
        else indicator.hidden = true;
      }}
      step();
    }}
    if (mode === 'session') setTimeout(() => pushAssistant({initial}, 'incoming-1'), 400);
    document.querySelector('#send').addEventListener('click', async () => {{
      const composer = document.querySelector('#composer');
      const response = await fetch('/send', {{method: 'POST', body: composer.value}});
      composer.value = '';
      const result = await response.json();
      if (result.kind === 'text') pushAssistant(result.text, result.id);
      if (result.kind === 'human') document.querySelector('#human').hidden = false;
      if (result.kind === 'error') document.querySelector('#error').hidden = false;
    }});
  </script>
</body></html>"""
        encoded = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        if self.path != "/send":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", "0"))
        self.server.sent_messages.append(self.rfile.read(size).decode("utf-8"))
        count = len(self.server.sent_messages)
        if self.server.mode == "session" and count == 1:
            payload = {
                "kind": "text",
                "id": "reply-1",
                "text": "BEGIN_CODEX_PROMPT\nSegundo prompt\ncon dos líneas\nEND_CODEX_PROMPT",
            }
        elif self.server.mode == "session" and count == 2:
            payload = {"kind": "text", "id": "reply-2", "text": "PROJECT_FINISHED"}
        elif self.server.mode == "human":
            payload = {"kind": "human"}
        elif self.server.mode == "error":
            payload = {"kind": "error"}
        else:
            payload = {"kind": "none"}
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


_PLAYWRIGHT_AVAILABLE = importlib.util.find_spec("playwright") is not None
_BROWSER_EXECUTABLE = shutil.which("brave") or shutil.which("chromium")


@unittest.skipUnless(
    _PLAYWRIGHT_AVAILABLE and _BROWSER_EXECUTABLE,
    "requiere Playwright y Brave o Chromium para la prueba local aislada",
)
class BrowserLocalIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mode = "session"
        self.server = _FixtureServer(("127.0.0.1", 0), _FixtureHandler, mode=self.mode)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.supervisors: list[BrowserSupervisor] = []

    async def asyncTearDown(self):
        for supervisor in self.supervisors:
            await supervisor.close()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)

    def make_supervisor(self, *, mode: str | None = None, timeout_seconds: float = 2.0):
        if mode is not None:
            self.server.mode = mode
        origin = f"http://127.0.0.1:{self.server.server_port}"
        supervisor = BrowserSupervisor(
            f"{origin}/chat",
            authorized_origin=origin,
            selectors=_selectors(),
            executable_path=_BROWSER_EXECUTABLE,
            timeout_seconds=timeout_seconds,
            settle_seconds=0.08,
            poll_seconds=0.02,
            fragment_size=9,
        )
        self.supervisors.append(supervisor)
        return supervisor

    async def test_local_page_runs_multiple_turns_through_existing_session_runner(self):
        supervisor = self.make_supervisor()
        developer = MockDeveloper()
        root = Path.cwd()
        config = ChatBridgeConfig(root, (root,), "mock", "Instant", None, None, 5, 0)

        result = await SessionRunner(config, supervisor, developer).run()

        self.assertEqual(result.state, SessionState.FINISHED)
        self.assertEqual(result.completed_exchanges, 2)
        self.assertEqual(developer.received_prompts, [
            "Primer prompt",
            "Segundo prompt\ncon dos líneas",
        ])
        self.assertEqual(self.server.sent_messages, [
            "Respuesta simulada 1:\nPrimer prompt",
            "Respuesta simulada 2:\nSegundo prompt\ncon dos líneas",
        ])

    async def test_pending_send_cannot_be_repeated(self):
        supervisor = self.make_supervisor()
        await supervisor.start()
        await supervisor.send("respuesta multilínea\nsegunda línea")
        with self.assertRaises(BrowserDuplicateSendError):
            await supervisor.send("respuesta multilínea\nsegunda línea")
        self.assertEqual(len(self.server.sent_messages), 1)

    async def test_closed_browser_is_reported_as_disconnection(self):
        supervisor = self.make_supervisor()
        await supervisor.start()
        await supervisor._browser.close()
        with self.assertRaises(BrowserConnectionError):
            _ = [part async for part in supervisor.receive()]

    async def test_cross_origin_main_frame_redirect_is_blocked(self):
        supervisor = self.make_supervisor()
        supervisor.page_url = f"http://127.0.0.1:{self.server.server_port}/redirect"
        with self.assertRaises(BrowserSupervisorError):
            await supervisor.start()

    async def test_error_indicator_is_reported(self):
        supervisor = self.make_supervisor(mode="error")
        await supervisor.start()
        await supervisor.send("respuesta")
        with self.assertRaises(BrowserSupervisorError):
            _ = [part async for part in supervisor.receive()]

    async def test_human_intervention_uses_existing_protocol_marker(self):
        supervisor = self.make_supervisor(mode="human")
        await supervisor.start()
        await supervisor.send("respuesta")
        response = "".join([part async for part in supervisor.receive()])
        self.assertEqual(response, "REQUIRES_HUMAN")

    async def test_missing_response_times_out_without_retry(self):
        supervisor = self.make_supervisor(mode="timeout", timeout_seconds=0.5)
        await supervisor.start()
        await supervisor.send("respuesta")
        with self.assertRaises(BrowserTimeoutError):
            _ = [part async for part in supervisor.receive()]
        self.assertEqual(len(self.server.sent_messages), 1)


if __name__ == "__main__":
    unittest.main()
