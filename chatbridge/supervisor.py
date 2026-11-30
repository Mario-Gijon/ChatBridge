"""Contrato pequeño para adaptadores de supervisor intercambiables."""

from collections.abc import AsyncIterator
from typing import Protocol


class Supervisor(Protocol):
    """Envía un mensaje y recibe texto progresivo del supervisor.

    Las implementaciones concretas (por ejemplo, un simulador local) se
    añadirán en hitos posteriores. Este contrato no presupone una API remota.
    """

    async def send(self, message: str) -> None:
        """Envía un mensaje al supervisor seleccionado."""

    def receive(self) -> AsyncIterator[str]:
        """Produce fragmentos de la respuesta hasta completar el turno."""
