"""Adaptador asíncrono del Codex CLI, sin interpretar prompts ni respuestas."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
from typing import Any

from .config import ChatBridgeConfig


class CodexError(RuntimeError):
    """Error de Codex con un mensaje seguro, sin salida privada del proceso."""


class CodexNotInstalledError(CodexError):
    pass


class CodexAuthenticationError(CodexError):
    pass


class CodexModelError(CodexError):
    pass


class CodexQuotaError(CodexError):
    pass


class CodexPermissionError(CodexError):
    pass


class CodexNetworkError(CodexError):
    pass


class CodexInterruptedError(CodexError):
    pass


class CodexEventError(CodexError):
    pass


class CodexResponseError(CodexError):
    pass


class CodexExecutionError(CodexError):
    pass


class CodexWorkspaceError(CodexError):
    pass


_ACTIVE_SESSIONS: set[str] = set()


def validate_workspace(config: ChatBridgeConfig) -> tuple[Path, tuple[Path, ...]]:
    """Comprueba rutas existentes y que el cwd esté bajo un repo autorizado."""
    try:
        cwd = config.working_directory.resolve(strict=True)
        repositories = tuple(path.resolve(strict=True) for path in config.authorized_repositories)
    except (OSError, RuntimeError) as error:
        raise CodexWorkspaceError("El directorio o un repositorio configurado ya no existe") from error
    if not cwd.is_dir() or any(not path.is_dir() for path in repositories):
        raise CodexWorkspaceError("El directorio de trabajo y los repositorios deben ser directorios")
    if not any(cwd == repository or cwd.is_relative_to(repository) for repository in repositories):
        raise CodexWorkspaceError("El directorio de trabajo no está dentro de un repositorio autorizado")
    return cwd, repositories


def build_command(
    executable: str,
    output_file: Path,
    *,
    working_directory: Path,
    model: str | None,
    reasoning_effort: str | None,
    session_id: str | None = None,
    read_only_test: bool = False,
) -> list[str]:
    """Construye argumentos sin shell y sin seleccionar una sesión implícita."""
    command = [executable, "exec", "--cd", str(working_directory)]
    if session_id:
        command.append("resume")
    command.extend(("--json", "--output-last-message", str(output_file)))
    if model:
        command.extend(("--model", model))
    if reasoning_effort:
        command.extend(("--config", f"model_reasoning_effort={json.dumps(reasoning_effort)}"))
    if read_only_test:
        command.extend(("--sandbox", "read-only", "--ephemeral"))
    if session_id:
        command.extend((session_id, "-"))
    else:
        command.append("-")
    return command


class CodexDeveloper:
    """Implementa ``Developer.respond(prompt)`` mediante ``codex exec``.

    ``read_only_test`` se reserva al comando de comprobación real: limita Codex
    a solo lectura y no persiste el hilo. La ejecución normal hereda sandbox,
    aprobaciones y demás opciones del CLI.
    """

    def __init__(
        self,
        config: ChatBridgeConfig,
        *,
        session_id: str | None = None,
        executable: str = "codex",
        read_only_test: bool = False,
    ) -> None:
        self.config = config
        self.session_id = session_id
        self.executable = executable
        self.read_only_test = read_only_test
        self._in_flight = False

    def command_for(self, output_file: Path, working_directory: Path | None = None) -> list[str]:
        return build_command(
            self.executable,
            output_file,
            working_directory=working_directory or self.config.working_directory,
            model=self.config.codex_model,
            reasoning_effort=self.config.codex_reasoning_effort,
            session_id=self.session_id,
            read_only_test=self.read_only_test,
        )

    async def respond(self, prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("El prompt debe ser texto")
        if self._in_flight:
            raise CodexExecutionError("Ya hay una ejecución activa en esta instancia")
        session_key = self.session_id
        if session_key is not None and session_key in _ACTIVE_SESSIONS:
            raise CodexExecutionError("Ya hay una ejecución activa en esta conversación")
        if session_key is not None:
            _ACTIVE_SESSIONS.add(session_key)
        self._in_flight = True
        try:
            return await self._execute(prompt)
        finally:
            self._in_flight = False
            if session_key is not None:
                _ACTIVE_SESSIONS.discard(session_key)

    async def _execute(self, prompt: str) -> str:
        cwd, _repositories = validate_workspace(self.config)
        executable = shutil.which(self.executable)
        if executable is None:
            raise CodexNotInstalledError("No se encontró Codex CLI en PATH")

        # Un directorio nuevo por llamada evita leer accidentalmente un resultado viejo.
        with tempfile.TemporaryDirectory(prefix="chatbridge-codex-") as temporary:
            output_file = Path(temporary) / "last-message.txt"
            command = self.command_for(output_file, cwd)
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=cwd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as error:
                raise CodexNotInstalledError("No se encontró Codex CLI en PATH") from error
            except OSError as error:
                raise CodexExecutionError("No se pudo iniciar Codex CLI") from error

            communication = asyncio.create_task(process.communicate(prompt.encode("utf-8")))
            try:
                stdout, stderr = await asyncio.shield(communication)
            except asyncio.CancelledError:
                # No matar una ejecución por cancelar la espera; termina y drena ambos pipes.
                await asyncio.shield(communication)
                raise

            events, thread_id, turn_state = _parse_events(stdout)
            diagnostic = _diagnostic_text(events, stderr)
            if process.returncode != 0:
                raise _execution_error(process.returncode, diagnostic)
            if turn_state == "failed":
                raise _classified_error(diagnostic, "Codex indicó que el turno falló")
            if thread_id is None or turn_state != "completed":
                raise CodexEventError("La secuencia de eventos de Codex quedó incompleta")
            if self.session_id is not None and thread_id != self.session_id:
                # Codex may resolve a named thread to its canonical identifier.
                self.session_id = thread_id

            try:
                response = output_file.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                raise CodexResponseError("Codex no dejó una respuesta final legible") from error
            if not response.strip():
                raise CodexResponseError("Codex dejó una respuesta final vacía")
            self.session_id = thread_id
            return response


def _parse_events(stdout: bytes) -> tuple[list[dict[str, Any]], str | None, str | None]:
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CodexEventError("Codex emitió eventos que no son UTF-8 válido") from error
    events: list[dict[str, Any]] = []
    thread_id: str | None = None
    turn_started = False
    turn_state: str | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise CodexEventError("Codex emitió una línea JSONL inválida") from error
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise CodexEventError("Codex emitió un evento JSONL sin tipo válido")
        if turn_state == "completed":
            raise CodexEventError("Codex emitió eventos después de completar el turno")
        events.append(event)
        kind = event["type"]
        if kind == "thread.started":
            value = event.get("thread_id")
            if thread_id is not None or not isinstance(value, str) or not value.strip():
                raise CodexEventError("Codex emitió un identificador de conversación inválido")
            thread_id = value
        elif kind == "turn.started":
            if not thread_id or turn_started or turn_state is not None:
                raise CodexEventError("Codex emitió un inicio de turno fuera de secuencia")
            turn_started = True
        elif kind == "turn.completed":
            if not turn_started or turn_state is not None:
                raise CodexEventError("Codex emitió una finalización de turno fuera de secuencia")
            turn_state = "completed"
        elif kind in {"turn.failed", "error"}:
            if turn_state is not None:
                raise CodexEventError("Codex emitió un evento contradictorio después del turno")
            turn_state = "failed"
    return events, thread_id, turn_state


def _diagnostic_text(events: list[dict[str, Any]], stderr: bytes) -> str:
    """Agrega diagnósticos solo en memoria para clasificarlos; nunca los devuelve."""
    pieces = [stderr.decode("utf-8", errors="replace")]
    pieces.extend(json.dumps(event, ensure_ascii=False) for event in events)
    return "\n".join(pieces).lower()


def _classified_error(diagnostic: str, fallback: str) -> CodexError:
    if any(value in diagnostic for value in (
        "not logged in", "not authenticated", "authentication", "unauthorized", "invalid api key", "invalid token", "token expired"
    )):
        return CodexAuthenticationError("Codex requiere una autenticación válida")
    if any(value in diagnostic for value in (
        "quota", "rate limit", "insufficient_quota", "usage limit", "billing limit", "too many requests", "429"
    )):
        return CodexQuotaError("Codex indicó que se alcanzó un límite de uso")
    if any(value in diagnostic for value in (
        "model_not_found", "model not found", "model unavailable", "model not available", "unknown model"
    )):
        return CodexModelError("Codex no dispone del modelo configurado")
    if any(value in diagnostic for value in (
        "approval", "permission denied", "requires permission", "requires approval", "would be blocked", "non-interactive"
    )):
        return CodexPermissionError("Codex necesita una aprobación o permiso no disponible")
    if any(value in diagnostic for value in (
        "network", "connection", "dns", "timed out", "timeout", "fetch failed", "failed to connect"
    )):
        return CodexNetworkError("Codex no pudo completar la conexión de red")
    return CodexExecutionError(fallback)


def _execution_error(returncode: int | None, diagnostic: str) -> CodexError:
    if returncode in (130, 137, 143) or (returncode is not None and returncode < 0):
        return CodexInterruptedError("La ejecución de Codex fue interrumpida")
    return _classified_error(diagnostic, "Codex terminó con un código de error")


def effective_cli_settings(config: ChatBridgeConfig) -> tuple[str | None, str | None]:
    """Obtiene solo modelo/esfuerzo efectivos desde ChatBridge y config del CLI.

    No consulta la interfaz gráfica ni abre archivos de sesiones. Si no puede
    identificar el modelo heredado, devuelve ``None`` para impedir una prueba real.
    """
    values: dict[str, Any] = {}
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    try:
        values = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        pass

    model = config.codex_model or values.get("model")
    effort = config.codex_reasoning_effort or values.get("model_reasoning_effort")
    return (model if isinstance(model, str) and model else None,
            effort if isinstance(effort, str) and effort else None)


def run_read_only_test(config: ChatBridgeConfig) -> int:
    """Prueba opcional que solo llama a Codex tras confirmación interactiva."""
    if not sys.stdin.isatty():
        print("La prueba real requiere una terminal interactiva para confirmar el uso de cuota.", file=sys.stderr)
        return 2
    executable = shutil.which("codex")
    if executable is None:
        print("Codex CLI no está instalado o no está en PATH.", file=sys.stderr)
        return 2

    from .environment import auth_summary

    if auth_summary([executable, "login", "status"]) != "autenticado":
        print("No se pudo verificar una autenticación válida de Codex; no se ejecutó la prueba.", file=sys.stderr)
        return 2
    model, effort = effective_cli_settings(config)
    if model is None:
        print("No se pudo determinar el modelo efectivo. Configura [codex].model antes de la prueba.", file=sys.stderr)
        return 2

    print("Esta consulta real puede consumir cuota existente de Codex. No activa facturación ni cambia ajustes globales.")
    print(f"Modelo que se usará: {model}")
    print(f"Razonamiento: {effort if effort else 'heredado del CLI'}")
    print("Sandbox: solo lectura; la sesión será efímera y el directorio experimental se eliminará al terminar.")
    print(f"Para confirmar que este es el modelo elegido, escribe exactamente: PROBAR {model}")
    try:
        confirmation = input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Prueba cancelada sin iniciar Codex.", file=sys.stderr)
        return 1
    if confirmation != f"PROBAR {model}":
        print("La confirmación no coincide; no se ejecutó la prueba.", file=sys.stderr)
        return 1

    cwd, _repositories = validate_workspace(config)
    try:
        experiment = Path(tempfile.mkdtemp(prefix=".chatbridge-experiment-", dir=cwd))
    except OSError:
        print("No se pudo preparar el directorio experimental.", file=sys.stderr)
        return 2
    test_config = replace(config, working_directory=experiment, codex_model=model, codex_reasoning_effort=effort)
    try:
        developer = CodexDeveloper(test_config, executable=executable, read_only_test=True)
        response = asyncio.run(developer.respond("Responde únicamente con OK. No inspecciones ni modifiques archivos."))
        print(f"Prueba completada: Codex devolvió {len(response)} caracteres.")
        return 0
    except CodexError as error:
        print(f"La prueba de Codex falló ({type(error).__name__}): {error}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(experiment, ignore_errors=True)
