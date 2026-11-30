"""Página de supervisor efímera en loopback para demos y pruebas locales."""

from __future__ import annotations

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading


DEFAULT_LOCAL_MESSAGES = (
    "BEGIN_CODEX_PROMPT\nPrimera tarea local: resume el objetivo en una línea.\nEND_CODEX_PROMPT",
    "BEGIN_CODEX_PROMPT\nSegunda tarea local: confirma que es otro turno de la misma sesión.\nEND_CODEX_PROMPT",
    "PROJECT_FINISHED",
)
LONG_DEMO_EXCHANGES = 10


def long_demo_messages() -> tuple[str, ...]:
    """Diez encargos deterministas para una prueba manual de aproximadamente un minuto."""
    prompts = tuple(
        "BEGIN_CODEX_PROMPT\n"
        f"Tarea local simulada {number}/{LONG_DEMO_EXCHANGES}: responde con una línea de estado.\n"
        "END_CODEX_PROMPT"
        for number in range(1, LONG_DEMO_EXCHANGES + 1)
    )
    return (*prompts, "PROJECT_FINISHED")


class _LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, *, messages: tuple[str, ...], mode: str):
        self.messages = messages
        self.mode = mode
        self.sent_messages: list[str] = []
        self.durable_messages: list[tuple[str, str]] = []
        super().__init__(address, handler)


class _LocalPageHandler(BaseHTTPRequestHandler):
    server: _LocalHTTPServer

    def log_message(self, _format, *_args):
        return

    def do_GET(self):
        if self.path == "/initial" and self.server.mode == "durable":
            if not self.server.durable_messages:
                self.server.durable_messages.append(("incoming-1", self.server.messages[0]))
            body = json.dumps(
                {"id": self.server.durable_messages[0][0], "text": self.server.durable_messages[0][1]},
                ensure_ascii=True,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://example.invalid/unapproved")
            self.end_headers()
            return
        if self.path != "/chat":
            self.send_error(404)
            return

        mode = json.dumps(self.server.mode)
        messages = json.dumps(self.server.messages, ensure_ascii=True).replace("<", "\\u003c")
        history = (
            "BEGIN_CODEX_PROMPT<br>Prompt antiguo del historial<br>END_CODEX_PROMPT"
            if self.server.mode == "history-prompt"
            else "Mensaje anterior del historial"
        )
        history_ready_hidden = "hidden" if self.server.mode == "late-history" else ""
        durable_transcript = "".join(
            '<article data-role="assistant" data-message-id="'
            + escape(message_id, quote=True)
            + '" data-complete="true">'
            + escape(text)
            + "</article>"
            for message_id, text in self.server.durable_messages
        )
        durable_has_messages = "true" if self.server.durable_messages else "false"
        page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>ChatBridge local supervisor</title>
<style>
body {{ font: 16px sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; }}
article {{ white-space: pre-wrap; border: 1px solid #888; padding: .8rem; margin: .6rem 0; }}
article[data-role="user"] {{ margin-left: 2rem; }}
textarea {{ width: 100%; min-height: 6rem; }}
</style></head><body>
<h1>Supervisor local de ChatBridge</h1>
<main id="transcript">
  <article data-role="assistant" data-message-id="history-1" data-complete="true">{history}</article>
  {durable_transcript}
</main>
<div id="history-ready" {history_ready_hidden}>Historial cargado</div>
<div id="progress" hidden>Respuesta en curso</div>
<div id="human" hidden>REQUIRES_HUMAN</div>
<div id="error" hidden>Error controlado</div>
<textarea id="composer" aria-label="Mensaje"></textarea>
<button id="send">Enviar</button>
<script>
  const mode = {mode};
  const incoming = {messages};
  const durableHasMessages = {durable_has_messages};
  let responseNumber = 0;
  if (mode === 'late-history') {{
    setTimeout(() => {{
      const old = document.querySelector('[data-message-id="history-1"]');
      old.textContent = "BEGIN_CODEX_PROMPT\\nPrompt antiguo del historial\\nEND_CODEX_PROMPT";
      document.querySelector('#history-ready').hidden = false;
    }}, 350);
  }}
  function appendAssistant(text, id) {{
    const node = document.createElement('article');
    node.dataset.role = 'assistant';
    node.dataset.messageId = id;
    node.dataset.complete = 'false';
    document.querySelector('#transcript').appendChild(node);
    const progress = document.querySelector('#progress');
    progress.hidden = false;
    let position = 0;
    function step() {{
      position = Math.min(position + 8, text.length);
      node.textContent = text.slice(0, position);
      if (position < text.length) {{ setTimeout(step, 18); return; }}
      const delay = mode === 'delayed-completion' ? 450 : 30;
      setTimeout(() => {{
        if (mode !== 'incomplete') node.dataset.complete = 'true';
        progress.hidden = true;
      }}, delay);
    }}
    step();
    return node;
  }}
  function appendUser(text) {{
    const node = document.createElement('article');
    node.dataset.role = 'user'; node.textContent = text;
    document.querySelector('#transcript').appendChild(node);
  }}
  if (mode === 'sequence' || mode === 'reorder' || mode === 'delayed-completion') {{
    setTimeout(() => appendAssistant(incoming[0], 'incoming-1'), 500);
  }}
  if (mode === 'durable' && !durableHasMessages) {{
    setTimeout(async () => {{
      const response = await fetch('/initial');
      const result = await response.json();
      appendAssistant(result.text, result.id);
    }}, 500);
  }}
  document.querySelector('#send').addEventListener('click', async () => {{
    const composer = document.querySelector('#composer');
    const text = composer.value;
    composer.value = '';
    appendUser(text);
    const response = await fetch('/send', {{method: 'POST', body: text}});
    const result = await response.json();
    if (mode === 'navigate') history.pushState({{}}, '', '/unexpected');
    if (mode === 'reorder') {{
      const old = document.querySelector('[data-message-id="history-1"]');
      old.remove(); document.querySelector('#transcript').appendChild(old);
    }}
    if (result.kind === 'text') {{
      if (mode === 'durable') setTimeout(() => appendAssistant(result.text, result.id), 1500);
      else appendAssistant(result.text, result.id);
    }}
    if (result.kind === 'two') {{
      appendAssistant(result.first, result.first_id);
      appendAssistant(result.second, result.second_id);
    }}
    if (result.kind === 'human') document.querySelector('#human').hidden = false;
    if (result.kind === 'error') document.querySelector('#error').hidden = false;
  }});
</script></body></html>"""
        encoded = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        if self.path != "/send":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        self.server.sent_messages.append(self.rfile.read(length).decode("utf-8"))
        count = len(self.server.sent_messages)
        if self.server.mode == "human":
            payload = {"kind": "human"}
        elif self.server.mode == "error":
            payload = {"kind": "error"}
        elif self.server.mode == "timeout":
            payload = {"kind": "none"}
        elif self.server.mode == "durable":
            index = min(count, len(self.server.messages) - 1)
            message_id = f"incoming-{count + 1}"
            payload = {"kind": "text", "id": message_id, "text": self.server.messages[index]}
            self.server.durable_messages.append((message_id, self.server.messages[index]))
        elif self.server.mode == "incomplete":
            payload = {"kind": "text", "id": "incomplete", "text": "Respuesta todavía no confirmada"}
        elif self.server.mode == "ambiguous":
            payload = {
                "kind": "two",
                "first_id": "new-a",
                "first": "Respuesta A",
                "second_id": "new-b",
                "second": "Respuesta B",
            }
        else:
            index = count - 1 if self.server.mode == "primed" else count
            index = min(index, len(self.server.messages) - 1)
            payload = {"kind": "text", "id": f"incoming-{count + 1}", "text": self.server.messages[index]}
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LocalSupervisorWeb:
    """Servidor loopback temporal; no escucha fuera de localhost ni escribe logs."""

    def __init__(
        self,
        messages: tuple[str, ...] = DEFAULT_LOCAL_MESSAGES,
        *,
        mode: str = "sequence",
    ) -> None:
        if not messages:
            raise ValueError("La demostración local requiere al menos un mensaje")
        self.messages = tuple(messages)
        self.mode = mode
        self._server: _LocalHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> LocalSupervisorWeb:
        if self._server is not None:
            return self
        self._server = _LocalHTTPServer(
            ("127.0.0.1", 0),
            _LocalPageHandler,
            messages=self.messages,
            mode=self.mode,
        )
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    @property
    def origin(self) -> str:
        if self._server is None:
            raise RuntimeError("El servidor local no está iniciado")
        return f"http://127.0.0.1:{self._server.server_port}"

    @property
    def url(self) -> str:
        return f"{self.origin}/chat"

    @property
    def sent_messages(self) -> tuple[str, ...]:
        return tuple(self._server.sent_messages if self._server is not None else ())

    def close(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._server = None
        self._thread = None

    def __enter__(self) -> LocalSupervisorWeb:
        return self.start()

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
