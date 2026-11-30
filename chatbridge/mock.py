"""Adaptadores deterministas locales usados por ``--demo`` y las pruebas."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence


class MockSupervisor:
    """Entrega mensajes en fragmentos y recoge cada respuesta una sola vez."""

    def __init__(self, incoming: Sequence[str], *, chunk_size: int = 17) -> None:
        if chunk_size < 1:
            raise ValueError("chunk_size debe ser positivo")
        self._incoming = list(incoming)
        self.chunk_size = chunk_size
        self.sent_messages: list[str] = []

    async def receive(self) -> AsyncIterator[str]:
        if not self._incoming:
            return
        message = self._incoming.pop(0)
        for offset in range(0, len(message), self.chunk_size):
            await asyncio.sleep(0)
            yield message[offset : offset + self.chunk_size]

    async def send(self, message: str) -> None:
        await asyncio.sleep(0)
        self.sent_messages.append(message)


class MockDeveloper:
    """Devuelve una respuesta de ejemplo sin interpretar el prompt."""

    def __init__(self) -> None:
        self.received_prompts: list[str] = []

    async def respond(self, prompt: str) -> str:
        self.received_prompts.append(prompt)
        await asyncio.sleep(0)
        return f"Respuesta simulada {len(self.received_prompts)}:\n{prompt}"
