"""Salida legible de progreso sin guardar trazas ni eventos JSONL sin filtrar."""

from __future__ import annotations

from datetime import timedelta
import re
import time

from .codex import CodexProgressEvent
from .terminal import sanitize_terminal_text


_SECRET_VALUE = re.compile(
    r"(?i)\b((?:sk|gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{12,}|(?:api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;]+|Bearer\s+[A-Za-z0-9._~+/-]+=*)"
)
_PRIVATE_KEY = re.compile(
    r"(?is)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----"
)


class TerminalProgress:
    """Imprime estados y resúmenes seguros en la terminal del proceso."""

    def __init__(self, *, simulated: bool = False) -> None:
        self.started = time.monotonic()
        self.simulated = simulated

    def session(self, message: str) -> None:
        self._write(message)

    def codex(self, event: CodexProgressEvent) -> None:
        self._write(f"{event.category}: {event.detail}")

    def simulated_stage(self, message: str) -> None:
        self._write(message)

    def final_response(self, response: str) -> None:
        safe_response = _PRIVATE_KEY.sub("[clave privada ocultada]", response)
        safe_response = _SECRET_VALUE.sub("[credencial ocultada]", safe_response)
        safe_response = sanitize_terminal_text(safe_response, allow_newlines=True)
        source = "Respuesta final simulada:" if self.simulated else "Respuesta final completa de Codex:"
        print(self._prefix() + source, flush=True)
        print("┌─ respuesta ─────────────────────────────────────────────", flush=True)
        print(safe_response.rstrip(), flush=True)
        print("└─ fin de respuesta ──────────────────────────────────────", flush=True)

    def _write(self, message: str) -> None:
        print(self._prefix() + sanitize_terminal_text(message), flush=True)

    def _prefix(self) -> str:
        elapsed = timedelta(seconds=int(time.monotonic() - self.started))
        marker = "[SIMULADO] " if self.simulated else ""
        return f"[{elapsed}] {marker}"
