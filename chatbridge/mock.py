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


class ProgressiveMockDeveloper:
    """Progreso visual deliberadamente simulado para la demo loopback."""

    def __init__(
        self,
        progress_callback=None,
        final_response_callback=None,
        *,
        delay_seconds: float = 0.45,
        stage_count: int = 3,
    ) -> None:
        if delay_seconds < 0 or stage_count not in {3, 5}:
            raise ValueError("La demo requiere una pausa no negativa y 3 o 5 fases")
        self.received_prompts: list[str] = []
        self.progress_callback = progress_callback
        self.final_response_callback = final_response_callback
        self.delay_seconds = delay_seconds
        self.stage_count = stage_count

    async def respond(self, prompt: str) -> str:
        self.received_prompts.append(prompt)
        stages = (
            (
                "fase simulada 1/3: inicio de tarea",
                "fase simulada 2/3: trabajo en curso",
                "fase simulada 3/3: respuesta completa preparada",
            )
            if self.stage_count == 3
            else (
                "fase simulada 1/5: inicio del intercambio",
                "fase simulada 2/5: preparando respuesta",
                "fase simulada 3/5: trabajo en curso",
                "fase simulada 4/5: actualizando progreso",
                "fase simulada 5/5: respuesta completa preparada",
            )
        )
        for stage in stages:
            await asyncio.sleep(self.delay_seconds)
            if self.progress_callback is not None:
                try:
                    self.progress_callback(stage)
                except Exception:
                    pass
        response = f"Respuesta simulada {len(self.received_prompts)}:\n{prompt}"
        if self.final_response_callback is not None:
            try:
                self.final_response_callback(response)
            except Exception:
                pass
        return response
