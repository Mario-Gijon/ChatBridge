"""Prueba manual, confirmada y de solo lectura del ciclo local con Codex."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable

from .browser import BrowserSupervisor
from .codex import (
    CodexAuthMode,
    CodexDeveloper,
    CodexError,
    CodexResponseError,
    detect_codex_auth_mode,
    effective_cli_settings,
    validate_workspace,
)
from .config import ChatBridgeConfig
from .local_web import LocalSupervisorWeb
from .runtime import LOCAL_PAGE_SELECTORS, _browser_options
from .session import SessionRunner, SessionState
from .terminal import sanitize_terminal_text


async def run_read_only_web_test(
    config: ChatBridgeConfig,
    *,
    confirmation_input: Callable[[str], str] = input,
) -> int:
    if not sys.stdin.isatty():
        print("La integración real requiere una terminal para confirmar el uso de cuota.", file=sys.stderr)
        return 2
    executable = shutil.which("codex")
    if executable is None:
        print("Codex CLI no está instalado o no está en PATH.", file=sys.stderr)
        return 2
    try:
        cwd, repositories = validate_workspace(config)
    except CodexError as error:
        print(f"No se ejecutó la prueba ({type(error).__name__}).", file=sys.stderr)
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
        print("No se pudieron determinar el modelo y el razonamiento; no se ejecutó la prueba.", file=sys.stderr)
        return 2

    print("Prueba local con supervisor loopback y Codex real: dos consultas breves, de solo lectura; pueden consumir cuota.")
    print("La prueba comenzará siempre una conversación experimental nueva y la reanudará solo para su segundo turno.")
    safe_model = sanitize_terminal_text(model)
    safe_effort = sanitize_terminal_text(effort)
    print(f"Modelo: {safe_model}")
    print(f"Razonamiento: {safe_effort}")
    print("Sandbox Codex: read-only. No se conectará ningún proveedor de chat externo.")
    confirmation = f"PROBAR INTEGRACIÓN {safe_model} {safe_effort}"
    print(f"Para confirmar expresamente el consumo posible de cuota, escribe exactamente: {sanitize_terminal_text(confirmation)}")
    try:
        answer = confirmation_input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Prueba cancelada antes de iniciar Codex.", file=sys.stderr)
        return 1
    if answer != confirmation:
        print("La confirmación no coincide; no se ejecutó la prueba.", file=sys.stderr)
        return 1

    try:
        experiment = Path(tempfile.mkdtemp(prefix=".chatbridge-experiment-", dir=cwd))
    except OSError:
        print("No se pudo crear el directorio experimental.", file=sys.stderr)
        return 2

    reference = secrets.token_hex(8)
    try:
        (experiment / "reference.txt").write_text(reference, encoding="utf-8")
        test_config = replace(
            config,
            working_directory=experiment,
            codex_model=model,
            codex_reasoning_effort=effort,
            codex_conversation_id=None,
            max_exchanges=0,
        )
        developer = CodexDeveloper(
            test_config,
            session_id=None,
            executable=executable,
            read_only_test=True,
        )
        first_prompt = (
            "Prueba local breve y de solo lectura. Lee únicamente reference.txt en el directorio actual. "
            "Devuelve solo su contenido exacto, sin modificar archivos."
        )
        second_prompt = (
            "Prueba de continuidad: devuelve únicamente el valor exacto de reference.txt que leíste "
            "en el turno anterior. No modifiques archivos."
        )

        class VerifyContinuity:
            def __init__(self):
                self.responses: list[str] = []
                self.session_ids: list[str | None] = []

            async def respond(self, prompt: str) -> str:
                response = await developer.respond(prompt)
                self.responses.append(response.strip())
                self.session_ids.append(developer.session_id)
                expected = reference
                if self.responses[-1] != expected:
                    raise CodexResponseError("Codex no devolvió el valor de prueba esperado")
                return response

        verifier = VerifyContinuity()
        web = LocalSupervisorWeb((
            f"BEGIN_CODEX_PROMPT\n{first_prompt}\nEND_CODEX_PROMPT",
            f"BEGIN_CODEX_PROMPT\n{second_prompt}\nEND_CODEX_PROMPT",
            "PROJECT_FINISHED",
        )).start()
        settings = config.browser
        browser_options = _browser_options(settings)
        supervisor = BrowserSupervisor(
            web.url,
            authorized_origin=web.origin,
            selectors=LOCAL_PAGE_SELECTORS,
            **browser_options,
        )
        try:
            await supervisor.start()
            result = await SessionRunner(test_config, supervisor, verifier).run()
            if result.state is SessionState.FINISHED and result.completed_exchanges == 2:
                if len(verifier.session_ids) == 2 and verifier.session_ids[0] == verifier.session_ids[1]:
                    print("Prueba completada: dos turnos locales conservaron el mismo ID de conversación.")
                    if not supervisor.headless:
                        await asyncio.to_thread(input, "Pulsa Enter cuando quieras cerrar la ventana local del navegador: ")
                    return 0
            print(f"Prueba de integración incompleta: {sanitize_terminal_text(result.reason)}", file=sys.stderr)
            return 1
        finally:
            await supervisor.close()
            web.close()
    except CodexError as error:
        print(f"Prueba de integración fallida ({type(error).__name__}): {sanitize_terminal_text(error)}", file=sys.stderr)
        return 1
    except OSError:
        print("Prueba de integración fallida al preparar el experimento local.", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(experiment, ignore_errors=True)


def main_read_only_web_test(config: ChatBridgeConfig) -> int:
    return asyncio.run(run_read_only_web_test(config))
