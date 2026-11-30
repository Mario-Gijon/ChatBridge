"""Adaptador asíncrono del Codex CLI, sin interpretar prompts ni respuestas."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import Enum
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from typing import Any, Callable, Mapping

from .config import ChatBridgeConfig
from .terminal import sanitize_terminal_text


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


@dataclass(frozen=True, slots=True)
class CodexProgressEvent:
    """Resumen seguro de un evento observable del CLI; no incluye texto libre."""

    category: str
    detail: str


_MAX_DIAGNOSTIC_BYTES = 512 * 1024
_MAX_EVENT_BYTES = 16 * 1024 * 1024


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
        progress_callback: Callable[[CodexProgressEvent], None] | None = None,
        final_response_callback: Callable[[str], None] | None = None,
        session_id_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.session_id = session_id
        self.executable = executable
        self.read_only_test = read_only_test
        self.progress_callback = progress_callback
        self.final_response_callback = final_response_callback
        self.session_id_callback = session_id_callback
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
                    limit=_MAX_EVENT_BYTES,
                )
            except FileNotFoundError as error:
                raise CodexNotInstalledError("No se encontró Codex CLI en PATH") from error
            except OSError as error:
                raise CodexExecutionError("No se pudo iniciar Codex CLI") from error

            requested_session_id = self.session_id

            def remember_new_thread(thread_id: str) -> None:
                if requested_session_id is None:
                    self.session_id = thread_id
                    if self.session_id_callback is not None:
                        self.session_id_callback(thread_id)

            event_stream = _CodexEventStream(
                working_directory=cwd,
                repositories=repositories,
                on_thread_id=remember_new_thread,
                on_progress=self.progress_callback,
            )
            communication = asyncio.create_task(
                _stream_process(process, prompt.encode("utf-8"), event_stream)
            )
            try:
                await asyncio.shield(communication)
            except asyncio.CancelledError:
                # No matar una ejecución por cancelar la espera; termina y drena ambos pipes.
                await asyncio.shield(communication)
                raise
            thread_id, turn_state, diagnostic = event_stream.result()
            if requested_session_id is not None and thread_id is not None and thread_id != requested_session_id:
                raise CodexSessionMismatchError("Codex devolvió una conversación distinta del identificador solicitado")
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
            _safe_callback(self.final_response_callback, response)
            return response


async def _stream_process(process: asyncio.subprocess.Process, prompt: bytes, stream: _CodexEventStream) -> None:
    """Escribe el prompt completo y drena stdout/stderr de forma concurrente."""
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None

    async def write_prompt() -> None:
        try:
            process.stdin.write(prompt)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            process.stdin.close()
            with suppress(BrokenPipeError, ConnectionResetError):
                await process.stdin.wait_closed()

    async def read_stdout() -> None:
        while True:
            try:
                line = await process.stdout.readline()
            except ValueError:
                stream.reject_large_event()
                while await process.stdout.read(65536):
                    pass
                return
            if not line:
                break
            stream.feed(line)

    async def read_stderr() -> None:
        while chunk := await process.stderr.read(65536):
            stream.add_stderr(chunk)

    tasks = [
        asyncio.create_task(write_prompt()),
        asyncio.create_task(read_stdout()),
        asyncio.create_task(read_stderr()),
        asyncio.create_task(process.wait()),
    ]
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome


def _safe_callback(callback, value) -> None:
    if callback is None:
        return
    try:
        callback(value)
    except Exception:
        # Observability must never change execution or trigger a second CLI call.
        pass


class _CodexEventStream:
    def __init__(self, *, working_directory: Path, repositories: tuple[Path, ...], on_thread_id, on_progress) -> None:
        self.working_directory = working_directory
        self.repositories = repositories
        self.on_thread_id = on_thread_id
        self.on_progress = on_progress
        self.thread_id: str | None = None
        self.turn_started = False
        self.turn_state: str | None = None
        self.diagnostic = bytearray()
        self.parse_error: CodexEventError | None = None

    def add_stderr(self, chunk: bytes) -> None:
        # Retain only a bounded tail for error classification while draining all output.
        self.diagnostic.extend(chunk)
        if len(self.diagnostic) > _MAX_DIAGNOSTIC_BYTES:
            del self.diagnostic[:len(self.diagnostic) - _MAX_DIAGNOSTIC_BYTES]

    def feed(self, line: bytes) -> None:
        if self.parse_error is not None:
            return
        if len(line) > _MAX_EVENT_BYTES:
            self.parse_error = CodexEventError("Codex emitió un evento JSONL demasiado grande")
            return
        try:
            text = line.decode("utf-8")
            if not text.strip():
                return
            event = json.loads(text)
            self._accept(event)
        except UnicodeDecodeError:
            self.parse_error = CodexEventError("Codex emitió eventos que no son UTF-8 válido")
        except json.JSONDecodeError:
            self.parse_error = CodexEventError("Codex emitió una línea JSONL inválida")
        except CodexEventError as error:
            self.parse_error = error

    def _accept(self, event: Any) -> None:
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise CodexEventError("Codex emitió un evento JSONL sin tipo válido")
        if self.turn_state == "completed":
            raise CodexEventError("Codex emitió eventos después de completar el turno")
        kind = event["type"]
        if kind == "thread.started":
            value = event.get("thread_id")
            if self.thread_id is not None or not isinstance(value, str) or not value.strip():
                raise CodexEventError("Codex emitió un identificador de conversación inválido")
            self.thread_id = value
            try:
                self.on_thread_id(value)
            except Exception as error:
                raise CodexEventError("No se pudo conservar el identificador de conversación") from error
        elif kind == "turn.started":
            if not self.thread_id or self.turn_started or self.turn_state is not None:
                raise CodexEventError("Codex emitió un inicio de turno fuera de secuencia")
            self.turn_started = True
        elif kind == "turn.completed":
            if not self.turn_started or self.turn_state is not None:
                raise CodexEventError("Codex emitió una finalización de turno fuera de secuencia")
            self.turn_state = "completed"
        elif kind in {"turn.failed", "error"}:
            if self.turn_state is not None:
                raise CodexEventError("Codex emitió un evento contradictorio después del turno")
            self.turn_state = "failed"
            # Keep raw failure detail only in process memory; it is never rendered.
            self.diagnostic.extend(json.dumps(event, ensure_ascii=False).encode("utf-8"))
        summary = _progress_summary(
            event,
            working_directory=self.working_directory,
            repositories=self.repositories,
        )
        if summary is not None:
            _safe_callback(self.on_progress, summary)

    def reject_large_event(self) -> None:
        if self.parse_error is None:
            self.parse_error = CodexEventError("Codex emitió un evento JSONL demasiado grande")

    def result(self) -> tuple[str | None, str | None, str]:
        if self.parse_error is not None:
            raise self.parse_error
        return self.thread_id, self.turn_state, self.diagnostic.decode("utf-8", errors="replace").lower()


def _progress_summary(event: dict[str, Any], *, working_directory: Path, repositories: tuple[Path, ...]) -> CodexProgressEvent | None:
    kind = event["type"]
    if kind == "thread.started":
        return CodexProgressEvent("conversación", "ID de conversación recibido")
    if kind == "turn.started":
        return CodexProgressEvent("estado", "Codex comenzó el turno")
    if kind == "turn.completed":
        return CodexProgressEvent("estado", "Codex completó el turno")
    if kind in {"turn.failed", "error"}:
        return CodexProgressEvent("error", "Codex informó un error")
    item = event.get("item")
    if not isinstance(item, dict):
        return None
    item_type = item.get("type")
    if item_type == "command_execution":
        command = item.get("command")
        state = item.get("status")
        exit_code = item.get("exit_code")
        if kind == "item.started":
            return CodexProgressEvent("comando", _safe_command(command, working_directory, repositories))
        if kind == "item.completed":
            outcome = "finalizado" if state == "completed" else "estado: desconocido"
            if isinstance(exit_code, int) and not isinstance(exit_code, bool):
                outcome += f", código {exit_code}"
            return CodexProgressEvent("resultado", f"Comando {outcome}")
        return None
    if item_type == "file_change" and kind == "item.completed":
        raw_changes = item.get("changes", [])
        paths: list[str] = []
        if isinstance(raw_changes, list):
            for change in raw_changes[:20]:
                if isinstance(change, dict) and isinstance(change.get("path"), str):
                    paths.append(_safe_path(change["path"], working_directory, repositories))
        return CodexProgressEvent("archivos", ", ".join(paths) if paths else "cambio de archivos registrado")
    if item_type in {"agent_message", "reasoning"}:
        return CodexProgressEvent("actividad", "Codex actualizó la respuesta" if item_type == "agent_message" else "Codex continúa razonando")
    return None


_SECRET_ASSIGNMENT = re.compile(r"(?i)\b([A-Z_]*(?:TOKEN|PASSWORD|SECRET|API_KEY|COOKIE|AUTH)[A-Z_]*)=((?:\"[^\"]*\"|'[^']*'|[^\s;&|]+))")
_SECRET_OPTION = re.compile(r"(?i)(--?(?:token|password|secret|api-key|cookie|auth))(?:=|\s+)((?:\"[^\"]*\"|'[^']*'|[^\s]+))")
_COMMAND_VALUE_OPTION = re.compile(r"(?i)(--?(?:data(?:-raw|-binary)?|body|payload|message|input|prompt|content|header|cookie|authorization|command|script|expression)|-c|-H|-d)\s+(?:\"[^\"]*\"|'[^']*'|[^\s]+)")
_URL_CREDENTIALS = re.compile(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@")
_BEARER_CREDENTIALS = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_KNOWN_CREDENTIAL = re.compile(r"(?i)\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{20,})\b")
_PRIVATE_KEY = re.compile(r"(?is)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----")


def _safe_command(value: Any, working_directory: Path, repositories: tuple[Path, ...]) -> str:
    if not isinstance(value, str) or not value.strip():
        return "comando iniciado"
    value = _SECRET_ASSIGNMENT.sub(r"\1=<redactado>", value)
    value = _SECRET_OPTION.sub(r"\1 <redactado>", value)
    value = _COMMAND_VALUE_OPTION.sub(r"\1 <contenido oculto>", value)
    value = _URL_CREDENTIALS.sub(r"\1<credenciales>@", value)
    value = _BEARER_CREDENTIALS.sub("Bearer <redactado>", value)
    value = _KNOWN_CREDENTIAL.sub("[credencial ocultada]", value)
    value = _PRIVATE_KEY.sub("[clave privada ocultada]", value)
    try:
        parts = shlex.split(value)
    except ValueError:
        parts = value.split()
    safe_parts = [_safe_path(part, working_directory, repositories) for part in parts[:24]]
    summary = " ".join(safe_parts)
    summary = _SECRET_ASSIGNMENT.sub(r"\1=<redactado>", summary)
    summary = _SECRET_OPTION.sub(r"\1 <redactado>", summary)
    summary = _COMMAND_VALUE_OPTION.sub(r"\1 <contenido oculto>", summary)
    summary = _URL_CREDENTIALS.sub(r"\1<credenciales>@", summary)
    summary = _BEARER_CREDENTIALS.sub("Bearer <redactado>", summary)
    summary = _KNOWN_CREDENTIAL.sub("[credencial ocultada]", summary)
    summary = _PRIVATE_KEY.sub("[clave privada ocultada]", summary)
    summary = re.sub(r"[\x00-\x1f\x7f]", " ", summary)
    if len(summary) > 240:
        summary = summary[:237] + "..."
    return summary or "comando iniciado"


def _safe_path(value: str, working_directory: Path, repositories: tuple[Path, ...]) -> str:
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = working_directory / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        return "[ruta]"
    roots = sorted((working_directory, *repositories), key=lambda path: len(path.parts), reverse=True)
    for root in roots:
        try:
            if resolved == root:
                return "."
            if resolved.is_relative_to(root):
                return resolved.relative_to(root).as_posix()
        except (OSError, RuntimeError):
            continue
    if candidate.is_absolute():
        return "[ruta externa]"
    return value[:160]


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
        print(sanitize_terminal_text(error), file=sys.stderr)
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
    safe_model = sanitize_terminal_text(model)
    safe_effort = sanitize_terminal_text(effort)
    print(f"Modelo CLI: {safe_model}")
    print(f"Razonamiento CLI: {safe_effort}")
    print("Sandbox: solo lectura. El hilo persistirá en el almacenamiento local habitual de Codex para poder reanudarlo.")
    confirmation = f"PROBAR {safe_model} {safe_effort}"
    print(f"Para confirmar que ambos ajustes son los elegidos, escribe exactamente: {sanitize_terminal_text(confirmation)}")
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
        print(f"La prueba de Codex falló ({type(error).__name__}): {sanitize_terminal_text(error)}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(experiment, ignore_errors=True)
