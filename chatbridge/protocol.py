"""Parser del protocolo de texto entre supervisor y ChatBridge."""

from dataclasses import dataclass
from enum import Enum


class ProtocolError(ValueError):
    """La respuesta completa del supervisor es ambigua o incompleta."""


class MessageKind(Enum):
    PROMPT = "prompt"
    PROJECT_FINISHED = "project_finished"
    REQUIRES_HUMAN = "requires_human"


@dataclass(frozen=True, slots=True)
class SupervisorMessage:
    kind: MessageKind
    content: str = ""


def parse_supervisor_message(message: str) -> SupervisorMessage:
    """Reconoce controles exactos o extrae el prompt de un sobre completo.

    El contenido del prompt permanece opaco. Solo la primera línea de apertura
    y la última línea de cierre tienen significado estructural.
    """
    if message == "PROJECT_FINISHED":
        return SupervisorMessage(MessageKind.PROJECT_FINISHED)
    if message == "REQUIRES_HUMAN":
        return SupervisorMessage(MessageKind.REQUIRES_HUMAN)

    for newline in ("\r\n", "\n"):
        opening = f"BEGIN_CODEX_PROMPT{newline}"
        closing = f"{newline}END_CODEX_PROMPT"
        if message.startswith(opening) and message.endswith(closing):
            content = message[len(opening) : -len(closing)]
            if not content:
                raise ProtocolError("El sobre del prompt está vacío")
            return SupervisorMessage(MessageKind.PROMPT, content)

    raise ProtocolError("Respuesta del supervisor ambigua o incompleta")
