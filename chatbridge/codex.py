"""Adaptador asíncrono del Codex CLI, sin interpretar prompts ni respuestas."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from enum import Enum
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import subprocess
import tempfile
import tomllib
from typing import Any, Callable, Mapping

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


class CodexConfigurationError(CodexError):
    pass


class CodexSessionMismatchError(CodexError):
    pass


class CodexAuthMode(Enum):
    CHATGPT = "chatgpt"
    API_KEY = "api_key"
    ALTERNATE_PROVIDER = "alternate_provider"
    NOT_AUTHENTICATED = "not_authenticated"
    UNKNOWN = "unknown"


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
    if read_only_test:
        # Codex documents --sandbox before the resume subcommand.
        command.extend(("--sandbox", "read-only"))
    if session_id:
        command.append("resume")
    command.extend(("--json", "--output-last-message", str(output_file)))
    if model:
        command.extend(("--model", model))
    if reasoning_effort:
        command.extend(("--config", f"model_reasoning_effort={json.dumps(reasoning_effort)}"))
    if session_id:
        command.extend((session_id, "-"))
    else:
        command.append("-")
    return command


class CodexDeveloper:
    """Implementa ``Developer.respond(prompt)`` mediante ``codex exec``.

    ``read_only_test`` limita el comando de comprobación real a solo lectura;
    conserva el hilo en el almacén local de Codex para poder reanudarlo. La
    ejecución normal hereda sandbox, aprobaciones y demás opciones del CLI.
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
        cwd, repositories = validate_workspace(self.config)
        executable = shutil.which(self.executable)
        if executable is None:
            raise CodexNotInstalledError("No se encontró Codex CLI en PATH")
        auth_mode = detect_codex_auth_mode(
            executable,
            working_directory=cwd,
            authorized_repositories=repositories,
        )
        if auth_mode is not CodexAuthMode.CHATGPT:
            raise CodexAuthenticationError(
                "No se confirmó autenticación mediante ChatGPT; se bloqueó la ejecución para evitar otra modalidad de consumo"
            )
        model, effort = effective_cli_settings(self.config, working_directory=cwd)
        if model is None or effort is None:
            raise CodexConfigurationError(
                "No se pudieron confirmar el modelo y el razonamiento efectivos del CLI"
            )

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
                    start_new_session=True,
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

            requested_session_id = self.session_id

            def remember_new_thread(thread_id: str) -> None:
                if requested_session_id is None:
                    self.session_id = thread_id

            events, thread_id, turn_state = _parse_events(stdout, on_thread_id=remember_new_thread)
            if requested_session_id is not None and thread_id is not None and thread_id != requested_session_id:
                raise CodexSessionMismatchError("Codex devolvió una conversación distinta del identificador solicitado")
            diagnostic = _diagnostic_text(events, stderr)
            if process.returncode != 0:
                raise _execution_error(process.returncode, diagnostic)
            if turn_state == "failed":
                raise _classified_error(diagnostic, "Codex indicó que el turno falló")
            if thread_id is None or turn_state != "completed":
                raise CodexEventError("La secuencia de eventos de Codex quedó incompleta")
            try:
                response = output_file.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                raise CodexResponseError("Codex no dejó una respuesta final legible") from error
            if not response.strip():
                raise CodexResponseError("Codex dejó una respuesta final vacía")
            self.session_id = thread_id
            return response


def _parse_events(
    stdout: bytes,
    *,
    on_thread_id: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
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
            if on_thread_id is not None:
                on_thread_id(thread_id)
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


def _codex_config_paths(
    codex_home: Path,
    working_directory: Path | None,
    repositories: tuple[Path, ...],
) -> list[Path]:
    # Codex carga antes la configuración de sistema y después la de usuario.
    paths = [Path("/etc/codex/config.toml"), codex_home / "config.toml"]
    if working_directory is None:
        return paths
    containing_repositories = [
        repository for repository in repositories
        if working_directory == repository or working_directory.is_relative_to(repository)
    ]
    if not containing_repositories:
        return paths
    repository = max(containing_repositories, key=lambda path: len(path.parts))
    directories: list[Path] = []
    current = working_directory
    while True:
        directories.append(current)
        if current == repository:
            break
        current = current.parent
    paths.extend(directory / ".codex" / "config.toml" for directory in reversed(directories))
    return paths


def _read_codex_configs(
    working_directory: Path | None,
    authorized_repositories: tuple[Path, ...],
    *,
    environment: Mapping[str, str] | None = None,
) -> list[dict[str, Any]] | None:
    env = os.environ if environment is None else environment
    codex_home = Path(env.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    documents: list[dict[str, Any]] = []
    for path in _codex_config_paths(codex_home, working_directory, authorized_repositories):
        try:
            document = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            return None
        if not isinstance(document, dict):
            return None
        documents.append(document)
    return documents


def effective_cli_settings(
    config: ChatBridgeConfig,
    *,
    working_directory: Path | None = None,
) -> tuple[str | None, str | None]:
    """Resuelve solo modelo/esfuerzo de ChatBridge y config del CLI.

    No consulta Codex Desktop ni abre credenciales o archivos de sesiones. Si
    los valores heredados no se pueden identificar, devuelve ``None``.
    """
    repositories = tuple(path.resolve() for path in config.authorized_repositories)
    cwd = working_directory or config.working_directory.resolve()
    documents = _read_codex_configs(cwd, repositories)
    if documents is None or any("profile" in document for document in documents):
        # El adaptador no pasa --profile y no intenta resolver perfiles legacy;
        # bloquear es preferible a confirmar valores que el CLI pudiera cambiar.
        return None, None
    values: dict[str, Any] = {}
    for document in documents:
        for key in ("model", "model_reasoning_effort"):
            if key in document:
                values[key] = document[key]

    model = config.codex_model or values.get("model")
    effort = config.codex_reasoning_effort or values.get("model_reasoning_effort")
    return (
        model.strip() if isinstance(model, str) and model.strip() else None,
        effort.strip() if isinstance(effort, str) and effort.strip() else None,
    )


def _uses_alternate_provider(
    documents: list[dict[str, Any]],
    environment: Mapping[str, str],
) -> bool:
    for document in documents:
        provider = document.get("model_provider", "openai")
        if not isinstance(provider, str) or provider != "openai":
            return True
        providers = document.get("model_providers", {})
        if not isinstance(providers, dict):
            return True
        settings = providers.get(provider, {})
        if not isinstance(settings, dict):
            return True
        base_url = settings.get("base_url")
        if base_url and base_url.rstrip("/") != "https://api.openai.com/v1":
            return True
        wire_api = settings.get("wire_api")
        if wire_api and wire_api != "responses":
            return True
    return "OPENAI_BASE_URL" in environment


def _uses_api_key_auth(
    documents: list[dict[str, Any]],
    environment: Mapping[str, str],
) -> bool:
    if any(name in environment for name in ("CODEX_API_KEY", "OPENAI_API_KEY")):
        return True
    for document in documents:
        provider = document.get("model_provider", "openai")
        providers = document.get("model_providers", {})
        settings = providers.get(provider, {}) if isinstance(providers, dict) else {}
        if isinstance(settings, dict) and any(key in settings for key in ("env_key", "api_key", "api_key_env")):
            return True
    return False


def detect_codex_auth_mode(
    executable: str,
    *,
    working_directory: Path,
    authorized_repositories: tuple[Path, ...],
    environment: Mapping[str, str] | None = None,
) -> CodexAuthMode:
    """Clasifica la autenticación sin abrir ni mostrar credenciales."""
    env = os.environ if environment is None else environment
    documents = _read_codex_configs(working_directory, authorized_repositories, environment=env)
    if documents is None:
        return CodexAuthMode.UNKNOWN
    if any("profile" in document for document in documents):
        return CodexAuthMode.UNKNOWN
    if _uses_alternate_provider(documents, env):
        return CodexAuthMode.ALTERNATE_PROVIDER
    if _uses_api_key_auth(documents, env):
        return CodexAuthMode.API_KEY
    try:
        result = subprocess.run(
            [executable, "login", "status"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return CodexAuthMode.UNKNOWN
    summary = f"{result.stdout}\n{result.stderr}".lower()
    if result.returncode == 0 and "logged in using chatgpt" in summary:
        return CodexAuthMode.CHATGPT
    if "logged in using api key" in summary or "authenticated using api key" in summary:
        return CodexAuthMode.API_KEY
    if "not logged in" in summary or "not authenticated" in summary:
        return CodexAuthMode.NOT_AUTHENTICATED
    return CodexAuthMode.UNKNOWN


def run_read_only_test(
    config: ChatBridgeConfig,
    *,
    confirmation_input: Callable[[str], str] = input,
) -> int:
    """Prueba opcional de dos turnos; solo se ejecuta tras confirmación literal."""
    if not sys.stdin.isatty():
        print("La prueba real requiere una terminal interactiva para confirmar el uso de cuota.", file=sys.stderr)
        return 2
    executable = shutil.which("codex")
    if executable is None:
        print("Codex CLI no está instalado o no está en PATH.", file=sys.stderr)
        return 2
    try:
        cwd, repositories = validate_workspace(config)
    except CodexWorkspaceError as error:
        print(str(error), file=sys.stderr)
        return 2
    if detect_codex_auth_mode(
        executable,
        working_directory=cwd,
        authorized_repositories=repositories,
    ) is not CodexAuthMode.CHATGPT:
        print("No se confirmó autenticación mediante ChatGPT; no se ejecutó la prueba.", file=sys.stderr)
        return 2
    model, effort = effective_cli_settings(config, working_directory=cwd)
    if model is None or effort is None:
        print("No se pudieron determinar el modelo y el razonamiento efectivos; no se ejecutó la prueba.", file=sys.stderr)
        return 2

    print("La prueba hace dos consultas reales y puede consumir cuota de Codex. No compra créditos ni cambia ajustes globales.")
    print(f"Modelo CLI: {model}")
    print(f"Razonamiento CLI: {effort}")
    print("Sandbox: solo lectura. El hilo persistirá en el almacenamiento local habitual de Codex para poder reanudarlo.")
    confirmation = f"PROBAR {model} {effort}"
    print(f"Para confirmar que ambos ajustes son los elegidos, escribe exactamente: {confirmation}")
    try:
        answer = confirmation_input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Prueba cancelada sin iniciar Codex.", file=sys.stderr)
        return 1
    if answer != confirmation:
        print("La confirmación no coincide; no se ejecutó la prueba.", file=sys.stderr)
        return 1

    try:
        experiment = Path(tempfile.mkdtemp(prefix=".chatbridge-experiment-", dir=cwd))
    except OSError:
        print("No se pudo preparar el directorio experimental.", file=sys.stderr)
        return 2
    test_config = replace(config, working_directory=experiment, codex_model=model, codex_reasoning_effort=effort)
    developer = CodexDeveloper(test_config, executable=executable, read_only_test=True)
    reference = secrets.token_urlsafe(9)
    remember_prompt = (
        "Esta es una prueba de continuidad de conversación. No inspecciones ni modifiques archivos. "
        f"Recuerda el valor exacto {reference} y responde únicamente LISTO."
    )
    recall_prompt = "Sin explicación, devuelve únicamente el valor exacto de referencia que te pedí recordar."
    try:
        first_response = asyncio.run(developer.respond(remember_prompt))
        if first_response.strip() != "LISTO":
            raise CodexResponseError("La primera respuesta no confirmó el inicio de la prueba")
        second_response = asyncio.run(developer.respond(recall_prompt))
        if second_response.strip() != reference:
            raise CodexResponseError("La conversación no conservó el valor entre turnos")
        print("Prueba completada: el segundo turno recuperó el valor del primero.")
        return 0
    except CodexError as error:
        print(f"La prueba de Codex falló ({type(error).__name__}): {error}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(experiment, ignore_errors=True)
