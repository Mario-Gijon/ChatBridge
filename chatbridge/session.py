"""Ciclo mínimo de intercambio, sin interpretación del contenido."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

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


@dataclass(frozen=True, slots=True)
class SessionResult:
    state: SessionState
    completed_exchanges: int
    reason: str


class SessionRunner:
    def __init__(
        self,
        config: ChatBridgeConfig,
        supervisor: Supervisor,
        developer: Developer,
    ) -> None:
        self.config = config
        self.supervisor = supervisor
        self.developer = developer
        self.state = SessionState.WAITING_FOR_SUPERVISOR
        self.completed_exchanges = 0

    async def run(self) -> SessionResult:
        while True:
            self.state = SessionState.WAITING_FOR_SUPERVISOR
            try:
                incoming = "".join([part async for part in self.supervisor.receive()])
                message = parse_supervisor_message(incoming)
            except ProtocolError as error:
                return self._finish(SessionState.ERROR, str(error))
            except Exception as error:
                return self._finish(
                    SessionState.ERROR,
                    f"Error al recibir del supervisor ({type(error).__name__})",
                )

            if message.kind is MessageKind.PROJECT_FINISHED:
                return self._finish(SessionState.FINISHED, "PROJECT_FINISHED")
            if message.kind is MessageKind.REQUIRES_HUMAN:
                return self._finish(SessionState.PAUSED, "REQUIRES_HUMAN")

            self.state = SessionState.WAITING_FOR_DEVELOPER
            try:
                response = await self.developer.respond(message.content)
                if not isinstance(response, str) or not response:
                    raise ValueError("La respuesta del desarrollador está vacía")
            except Exception as error:
                return self._finish(
                    SessionState.ERROR,
                    f"Error durante el intercambio con el desarrollador ({type(error).__name__})",
                )

            self.state = SessionState.WAITING_FOR_SUPERVISOR
            try:
                await self.supervisor.send(response)
            except Exception as error:
                return self._finish(
                    SessionState.ERROR,
                    f"Error al devolver la respuesta al supervisor ({type(error).__name__})",
                )

            self.completed_exchanges += 1
            limit = self.config.max_exchanges
            if limit and self.completed_exchanges >= limit:
                return self._finish(SessionState.FINISHED, "Límite máximo de intercambios alcanzado")

    def _finish(self, state: SessionState, reason: str) -> SessionResult:
        self.state = state
        return SessionResult(state, self.completed_exchanges, reason)
