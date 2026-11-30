"""Contrato pequeño para adaptadores de supervisor intercambiables."""

from collections.abc import AsyncIterator
from typing import Protocol


class Supervisor(Protocol):
    """Intercambio de mensajes de texto con un supervisor.

    ``receive`` produce todos los fragmentos de un solo mensaje. El llamador
    debe esperar a que termine el iterador y unirlos antes de procesar el texto.
    """

    async def send(self, message: str) -> None:
        """Envía un único mensaje completo al supervisor seleccionado."""

    def receive(self) -> AsyncIterator[str]:
        """Produce fragmentos de un mensaje hasta completar su recepción."""
