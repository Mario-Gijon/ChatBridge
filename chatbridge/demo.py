"""Demostración local del ciclo de intercambio."""

from __future__ import annotations

import asyncio

from .config import ChatBridgeConfig
from .mock import MockDeveloper, MockSupervisor
from .session import SessionResult, SessionRunner


def _prompt_envelope(prompt: str) -> str:
    return f"BEGIN_CODEX_PROMPT\n{prompt}\nEND_CODEX_PROMPT"


def demo_messages() -> list[str]:
    return [
        _prompt_envelope("Primera prueba: conserva la línea \"¡Hola!\" y no alteres el texto."),
        _prompt_envelope("Segunda prueba:\n```python\nprint('ñandú 🐦')\n```"),
        _prompt_envelope("Tercera prueba: PROJECT_FINISHED es texto dentro del prompt."),
        "PROJECT_FINISHED",
    ]


async def run_demo(config: ChatBridgeConfig) -> tuple[SessionResult, MockSupervisor, MockDeveloper]:
    supervisor = MockSupervisor(demo_messages(), chunk_size=13)
    developer = MockDeveloper()
    result = await SessionRunner(config, supervisor, developer).run()
    return result, supervisor, developer


def main(config: ChatBridgeConfig) -> int:
    result, supervisor, developer = asyncio.run(run_demo(config))
    print("Demostración local de ChatBridge (sin red ni modelos)")
    print(f"Mensajes completos recibidos: {len(developer.received_prompts)}")
    print(f"Respuestas enviadas al supervisor: {len(supervisor.sent_messages)}")
    print(f"Intercambios completados: {result.completed_exchanges}")
    print(f"Estado final: {result.state.value}")
    print(f"Motivo: {result.reason}")
    return 1 if result.state.value == "error" else 0
