"""Ciclo de intercambio y controles de pausa/cierre seguro."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
import secrets
from typing import Protocol

from .codex import CodexQuotaError
from .config import ChatBridgeConfig
from .protocol import MessageKind, ProtocolError, parse_supervisor_message
from .supervisor import Supervisor


class SessionState(Enum):
    WAITING_FOR_SUPERVISOR = "esperando al supervisor"
    WAITING_FOR_DEVELOPER = "esperando al desarrollador"
    PAUSED = "pausado"
    FINISHED = "finalizado"
    ERROR = "error"


class Developer(Protocol):
    async def respond(self, prompt: str) -> str:
        """Procesa un prompt completo y devuelve una respuesta completa."""


INITIAL_SUPERVISOR_INSTRUCTION = (
    "Continúa el desarrollo según la planificación y el estado existentes de este proyecto. "
    "Elige el siguiente paso acotado y seguro, y devuelve una sola tarea para Codex con el formato "
    "BEGIN_CODEX_PROMPT, contenido y END_CODEX_PROMPT. Si el trabajo ya terminó, responde "
    "PROJECT_FINISHED. Si hace falta intervención humana, responde REQUIRES_HUMAN."
)


@dataclass(frozen=True, slots=True)
class SessionResult:
    state: SessionState
    completed_exchanges: int
    reason: str
    shutdown_codex_complete: bool | None = None
    shutdown_report_delivered: bool | None = None
    shutdown_report_path: Path | None = None

    @property
    def shutdown_complete(self) -> bool | None:
        if self.shutdown_codex_complete is False or self.shutdown_report_delivered is False:
            return False
        if self.shutdown_codex_complete is None or self.shutdown_report_delivered is None:
            return None
        return self.shutdown_codex_complete and self.shutdown_report_delivered


class SessionRunner:
    def __init__(
        self,
        config: ChatBridgeConfig,
        supervisor: Supervisor,
        developer: Developer,
        *,
        shutdown_prompt_path: Path | None = None,
        shutdown_report_directory: Path | None = None,
        progress_callback=None,
        initial_prompt: str | None = None,
    ) -> None:
        self.config = config
        self.supervisor = supervisor
        self.developer = developer
        self.shutdown_prompt_path = shutdown_prompt_path or (
            Path(__file__).resolve().parent.parent / "prompts" / "safe_shutdown.md"
        )
        self.shutdown_report_directory = shutdown_report_directory
        self.progress_callback = progress_callback
        self.initial_prompt = initial_prompt
        self.state = SessionState.WAITING_FOR_SUPERVISOR
        self.completed_exchanges = 0
        self._pause_requested = False
        self._safe_finish_requested = False
        self._control_changed = asyncio.Event()
        self._pending_message_text: str | None = None
        self._startup_applied = False
        self._supervisor_reply_pending = False
        self._running = False
        self._shutdown_attempted = False
        self._shutdown_codex_complete: bool | None = None
        self._shutdown_report_delivered: bool | None = None
        self._shutdown_report_path: Path | None = None
        self._terminal_result: SessionResult | None = None

    @property
    def safe_finish_requested(self) -> bool:
        return self._safe_finish_requested

    def request_pause(self) -> None:
        """Pide una pausa en el próximo límite seguro del intercambio."""
        if self._terminal_result is None and not self._shutdown_attempted:
            self._pause_requested = True
            self._control_changed.set()

    def resume(self) -> None:
        """Reanuda el mismo runner y las mismas instancias de adaptadores."""
        if self._terminal_result is not None:
            raise RuntimeError("La ejecución ya ha finalizado")
        if self.state is not SessionState.PAUSED:
            raise RuntimeError("La ejecución no está pausada")
        if self._safe_finish_requested:
            raise RuntimeError("La finalización segura está pendiente")
        self._pause_requested = False
        self._control_changed.clear()
        self.state = SessionState.WAITING_FOR_SUPERVISOR

    def request_safe_finish(self) -> None:
        """Bloquea nuevos prompts y solicita una única llamada de cierre."""
        if self._terminal_result is None and not self._shutdown_attempted:
            self._pause_requested = False
            self._safe_finish_requested = True
            self._control_changed.set()

    async def run(self) -> SessionResult:
        if self._terminal_result is not None:
            return self._terminal_result
        if self._running:
            raise RuntimeError("SessionRunner ya tiene una ejecución activa")
        self._running = True
        try:
            while True:
                if self._safe_finish_requested:
                    return await self._finish_safely()
                if self._pause_requested:
                    return self._paused("Pausa solicitada tras completar el intercambio actual")

                if not self._startup_applied:
                    result = await self._apply_startup_mode()
                    if result is not None:
                        return result
                    continue

                incoming = self._pending_message_text
                self._pending_message_text = None
                if incoming is None:
                    try:
                        incoming = await self._receive_or_control()
                    except Exception as error:
                        if self._safe_finish_requested:
                            self._supervisor_reply_pending = False
                            return await self._finish_safely()
                        return self._finish(
                            SessionState.ERROR,
                            f"Error al recibir del supervisor ({type(error).__name__})",
                        )
                    if incoming is None:
                        if self._safe_finish_requested:
                            return await self._finish_safely()
                        return self._paused("Pausa solicitada")
                self._notify(f"Mensaje completo recibido · intercambio {self.completed_exchanges + 1}")
                try:
                    message = parse_supervisor_message(incoming)
                except ProtocolError as error:
                    return self._finish(SessionState.ERROR, str(error))

                if self._safe_finish_requested:
                    return await self._finish_safely()
                if self._pause_requested:
                    self._pending_message_text = incoming
                    return self._paused("Pausa solicitada antes de iniciar otro intercambio")
                if message.kind is MessageKind.PROJECT_FINISHED:
                    self._notify("El supervisor indicó PROJECT_FINISHED")
                    return self._finish(SessionState.FINISHED, "PROJECT_FINISHED")
                if message.kind is MessageKind.REQUIRES_HUMAN:
                    self._notify("El supervisor solicitó intervención humana")
                    return self._paused("REQUIRES_HUMAN")

                self.state = SessionState.WAITING_FOR_DEVELOPER
                exchange_number = self.completed_exchanges + 1
                self._notify(f"Codex trabaja en el intercambio {exchange_number}")
                try:
                    response = await self.developer.respond(message.content)
                    if not isinstance(response, str) or not response.strip():
                        raise ValueError("La respuesta del desarrollador está vacía")
                except Exception as error:
                    if self._safe_finish_requested:
                        return self._shutdown_failure(error)
                    return self._finish(
                        SessionState.ERROR,
                        f"Error durante el intercambio con el desarrollador ({type(error).__name__})",
                    )

                if self._safe_finish_requested:
                    return await self._finish_safely()

                self.state = SessionState.WAITING_FOR_SUPERVISOR
                self._notify(f"Entregando respuesta completa del intercambio {exchange_number} al supervisor")
                try:
                    await self.supervisor.send(response)
                except Exception as error:
                    if self._safe_finish_requested:
                        return await self._finish_safely()
                    return self._finish(
                        SessionState.ERROR,
                        f"Error al devolver la respuesta al supervisor ({type(error).__name__})",
                    )

                self._supervisor_reply_pending = True
                self.completed_exchanges += 1
                self._notify(f"Respuesta entregada · intercambios completos: {self.completed_exchanges}")
                limit = self.config.max_exchanges
                if limit and self.completed_exchanges >= limit:
                    self._safe_finish_requested = True
                if self._safe_finish_requested:
                    return await self._finish_safely()
                if self._pause_requested:
                    return self._paused("Pausa solicitada tras completar el intercambio actual")
        finally:
            self._running = False

    async def _apply_startup_mode(self) -> SessionResult | None:
        """Aplica una única política explícita antes de leer mensajes del supervisor."""
        self._startup_applied = True
        if self.config.startup_mode == "wait":
            self._notify("Inicio: esperar un mensaje nuevo; el historial existente se omite")
            return None
        if self.config.startup_mode == "initial_prompt":
            if not isinstance(self.initial_prompt, str) or not self.initial_prompt.strip():
                return self._finish(SessionState.ERROR, "El prompt inicial seleccionado está vacío o no se pudo leer")
            self._pending_message_text = (
                f"BEGIN_CODEX_PROMPT\n{self.initial_prompt}\nEND_CODEX_PROMPT"
            )
            self._notify("Inicio: se procesará una vez el prompt local seleccionado")
            return None
        if self.config.startup_mode == "initial_instruction":
            self.state = SessionState.WAITING_FOR_SUPERVISOR
            self._notify("Inicio: enviando una sola instrucción inicial al supervisor")
            try:
                await self.supervisor.send(INITIAL_SUPERVISOR_INSTRUCTION)
            except Exception as error:
                return self._finish(
                    SessionState.ERROR,
                    f"No se pudo confirmar la instrucción inicial al supervisor ({type(error).__name__})",
                )
            self._supervisor_reply_pending = True
            return None
        return self._finish(SessionState.ERROR, "El modo de inicio configurado no es válido")

    async def _receive_or_control(self) -> str | None:
        self.state = SessionState.WAITING_FOR_SUPERVISOR
        self._notify(f"Esperando al supervisor · intercambio {self.completed_exchanges + 1}")
        receive_task = asyncio.create_task(self._receive_complete_message())
        control_task = asyncio.create_task(self._control_changed.wait())
        try:
            done, _ = await asyncio.wait(
                (receive_task, control_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if control_task in done:
                if receive_task.done() and not receive_task.cancelled():
                    self._pending_message_text = receive_task.result()
                    self._supervisor_reply_pending = False
                else:
                    receive_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await receive_task
                return None
            message = receive_task.result()
            self._supervisor_reply_pending = False
            return message
        finally:
            if not control_task.done():
                control_task.cancel()
                with suppress(asyncio.CancelledError):
                    await control_task

    async def _receive_complete_message(self) -> str:
        return "".join([part async for part in self.supervisor.receive()])

    async def _finish_safely(self) -> SessionResult:
        if self._shutdown_attempted:
            return self._shutdown_failure(RuntimeError("El cierre ya se intentó"))
        self._shutdown_attempted = True
        self._safe_finish_requested = False
        self._pause_requested = False
        self.state = SessionState.WAITING_FOR_DEVELOPER
        self._notify("Cierre seguro iniciado; no se iniciarán nuevos hitos")
        try:
            prompt = self.shutdown_prompt_path.read_text(encoding="utf-8").strip()
            if not prompt:
                raise ValueError("El prompt de cierre está vacío")
            report = await self.developer.respond(prompt)
            if not isinstance(report, str) or not report.strip():
                raise ValueError("Codex no devolvió un informe final completo")
            self._shutdown_codex_complete = True
            self._notify("Codex completó el informe de cierre")
        except Exception as error:
            return self._shutdown_failure(error)

        if self._supervisor_reply_pending:
            # The prior answer may still be generating in the web UI. Consume
            # one complete response only to synchronize before final delivery;
            # never turn it into a new implementation prompt.
            try:
                await self._receive_complete_message()
                self._supervisor_reply_pending = False
            except Exception:
                # A browser adapter with an unconfirmed send will reject the
                # final report rather than risk sending the previous answer twice.
                pass
        try:
            await self.supervisor.send(report)
        except Exception as error:
            self._shutdown_report_delivered = False
            self._shutdown_report_path = self._save_shutdown_report(report)
            return self._shutdown_failure(error, delivery_failed=True)
        self._shutdown_report_delivered = True
        self._notify("Informe de cierre entregado al supervisor")
        return self._finish(
            SessionState.FINISHED,
            "Finalización segura completada",
            shutdown_codex_complete=True,
            shutdown_report_delivered=True,
        )

    def _shutdown_failure(self, error: Exception, *, delivery_failed: bool = False) -> SessionResult:
        if delivery_failed:
            if self._shutdown_report_path is not None:
                detail = f"no se pudo entregar el informe final al supervisor; copia recuperable: {self._shutdown_report_path}"
            else:
                detail = "no se pudo entregar el informe final al supervisor ni guardar una copia recuperable"
        elif isinstance(error, CodexQuotaError):
            detail = "Codex agotó la cuota; el cierre no se ha completado"
        elif isinstance(error, ValueError):
            detail = "el prompt o el informe final está vacío; el cierre no se ha completado"
        else:
            detail = f"el cierre no se ha completado ({type(error).__name__})"
        return self._finish(
            SessionState.ERROR,
            f"Finalización segura incompleta: {detail}",
            shutdown_codex_complete=self._shutdown_codex_complete if self._shutdown_codex_complete is not None else False,
            shutdown_report_delivered=self._shutdown_report_delivered,
            shutdown_report_path=self._shutdown_report_path,
        )

    def _save_shutdown_report(self, report: str) -> Path | None:
        directory = self.shutdown_report_directory
        if directory is None:
            state_home_value = os.environ.get("XDG_STATE_HOME", "")
            state_home = Path(state_home_value).expanduser() if state_home_value else Path.home() / ".local/state"
            if not state_home.is_absolute():
                state_home = Path.home() / ".local/state"
            directory = state_home / "chatbridge" / "pending-shutdown"
        try:
            directory = directory.expanduser().resolve(strict=False)
            repositories = tuple(path.resolve(strict=False) for path in self.config.authorized_repositories)
            if any(directory == root or directory.is_relative_to(root) for root in repositories):
                return None
            app_state_directory = directory.parent
            app_state_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if app_state_directory.is_symlink():
                return None
            os.chmod(app_state_directory, 0o700)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if directory.is_symlink():
                return None
            os.chmod(directory, 0o700)
            destination = directory / f"shutdown-{secrets.token_hex(12)}.md"
            descriptor = os.open(
                destination,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                output.write(report)
                output.flush()
                os.fsync(output.fileno())
            return destination
        except (OSError, UnicodeError):
            return None

    def _notify(self, message: str) -> None:
        if self.progress_callback is not None:
            try:
                self.progress_callback(message)
            except Exception:
                pass

    def _paused(self, reason: str) -> SessionResult:
        self.state = SessionState.PAUSED
        self._notify(f"Ejecución pausada · intercambios completos: {self.completed_exchanges}")
        return SessionResult(self.state, self.completed_exchanges, reason)

    def _finish(
        self,
        state: SessionState,
        reason: str,
        *,
        shutdown_codex_complete: bool | None = None,
        shutdown_report_delivered: bool | None = None,
        shutdown_report_path: Path | None = None,
    ) -> SessionResult:
        self.state = state
        result = SessionResult(
            state,
            self.completed_exchanges,
            reason,
            shutdown_codex_complete,
            shutdown_report_delivered,
            shutdown_report_path,
        )
        self._notify(f"Estado final: {state.value}")
        if state in {SessionState.FINISHED, SessionState.ERROR}:
            self._terminal_result = result
        return result
