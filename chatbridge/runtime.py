"""Composición de adaptadores y manejo de controles de terminal."""

from __future__ import annotations

import asyncio
import shutil
import signal
import sys
from urllib.parse import urlsplit

from .browser import BrowserPageSelectors, BrowserSupervisor
from .config import BrowserSupervisorConfig, ChatBridgeConfig, ConfigurationError
from .codex import CodexAuthMode, CodexDeveloper, CodexWorkspaceError, detect_codex_auth_mode, effective_cli_settings, validate_workspace
from .demo import demo_messages
from .local_web import DEFAULT_LOCAL_MESSAGES, LocalSupervisorWeb
from .mock import ProgressiveMockDeveloper, MockSupervisor
from .progress import TerminalProgress
from .session import SessionResult, SessionRunner, SessionState


LOCAL_PAGE_SELECTORS = BrowserPageSelectors(
    composer="#composer",
    send_button="#send",
    assistant_messages="article[data-role='assistant']",
    message_id_attribute="data-message-id",
    completion_attribute="data-complete",
    completion_value="true",
    human_intervention="#human",
    error_indicator="#error",
)


def _browser_options(settings: BrowserSupervisorConfig | None) -> dict[str, object]:
    return {
        "executable_path": (
            settings.executable_path if settings is not None and settings.executable_path
            else shutil.which("brave") or shutil.which("chromium")
        ),
        "headless": settings.headless if settings is not None else False,
        "timeout_seconds": settings.timeout_seconds if settings is not None else 45.0,
    }


def configured_browser(config: ChatBridgeConfig) -> BrowserSupervisor:
    settings = config.browser
    if settings is None:
        raise ConfigurationError("Configura [supervisor.browser] antes de usar adapter = 'browser'")
    options = _browser_options(settings)
    return BrowserSupervisor(
        settings.page_url,
        authorized_origin=settings.authorized_origin,
        selectors=settings.selectors,
        profile_directory=settings.profile_directory,
        **options,
    )


async def _run_controlled(
    runner: SessionRunner,
    *,
    browser: BrowserSupervisor | None,
    keep_visible_window: bool,
) -> SessionResult:
    loop = asyncio.get_running_loop()
    controls_changed = asyncio.Event()
    registered: list[signal.Signals] = []

    def request_pause() -> None:
        runner.request_pause()
        print("Pausa solicitada; se terminará el intercambio actual.")
        controls_changed.set()

    def request_resume() -> None:
        if runner.state is SessionState.PAUSED:
            runner.resume()
            print("Ejecución reanudada.")
        controls_changed.set()

    def request_finish() -> None:
        runner.request_safe_finish()
        print("Finalización segura solicitada.")
        controls_changed.set()

    signal_actions = (
        (getattr(signal, "SIGUSR1", None), request_pause),
        (getattr(signal, "SIGUSR2", None), request_resume),
        (signal.SIGTERM, request_finish),
        (signal.SIGINT, request_finish),
    )
    for signal_number, callback in signal_actions:
        if signal_number is None:
            continue
        try:
            loop.add_signal_handler(signal_number, callback)
            registered.append(signal_number)
        except (NotImplementedError, RuntimeError, ValueError):
            continue

    try:
        result = await runner.run()
        while result.state is SessionState.PAUSED:
            print(f"Ejecución pausada: {result.reason}")
            if runner.state is not SessionState.PAUSED or runner.safe_finish_requested:
                result = await runner.run()
                continue
            controls_changed.clear()
            if runner.state is not SessionState.PAUSED or runner.safe_finish_requested:
                continue
            print("Usa SIGUSR2 para reanudar o SIGTERM para finalizar de forma segura.")
            await controls_changed.wait()
            if runner.state is not SessionState.PAUSED or runner.safe_finish_requested:
                result = await runner.run()

        print(f"Intercambios completos: {result.completed_exchanges}")
        print(f"Estado final: {result.state.value}")
        print(f"Motivo: {result.reason}")
        if result.shutdown_codex_complete is not None:
            print(f"Cierre Codex: {'completado' if result.shutdown_codex_complete else 'NO COMPLETADO'}")
            print(f"Entrega al supervisor: {'completada' if result.shutdown_report_delivered else 'NO COMPLETADA'}")
            if result.shutdown_report_path is not None:
                print(f"Copia privada recuperable: {result.shutdown_report_path}")

        if browser is not None and keep_visible_window and not browser.headless:
            if not sys.stdin.isatty():
                print("No hay terminal interactiva para cerrar explícitamente la ventana; se mantiene abierta hasta finalizar el proceso.")
                await asyncio.Event().wait()
            else:
                await asyncio.to_thread(input, "El ciclo terminó. Pulsa Enter cuando quieras cerrar la ventana del navegador: ")
        return result
    finally:
        for signal_number in registered:
            loop.remove_signal_handler(signal_number)


async def run_local_web_demo(
    config: ChatBridgeConfig,
    *,
    force_headless: bool = False,
) -> int:
    """Integra página loopback y MockDeveloper sin llamadas de IA."""
    options = _browser_options(config.browser)
    if force_headless:
        options["headless"] = True
    if not options["headless"] and not sys.stdin.isatty():
        print("La demostración visible necesita una terminal para cerrar explícitamente la ventana.", file=sys.stderr)
        return 2
    web = LocalSupervisorWeb(DEFAULT_LOCAL_MESSAGES).start()
    supervisor = BrowserSupervisor(
        web.url,
        authorized_origin=web.origin,
        selectors=LOCAL_PAGE_SELECTORS,
        **options,
    )
    progress = TerminalProgress(simulated=True)
    developer = ProgressiveMockDeveloper(progress.simulated_stage, progress.final_response)
    runner = SessionRunner(config, supervisor, developer, progress_callback=progress.session)
    try:
        progress.session("Demostración web local en 127.0.0.1; las etapas y respuestas son simuladas")
        await supervisor.start()
        result = await _run_controlled(
            runner,
            browser=supervisor,
            keep_visible_window=not bool(options["headless"]),
        )
        return 1 if result.state is SessionState.ERROR else 0
    finally:
        await supervisor.close()
        web.close()


async def run_configured_session(config: ChatBridgeConfig) -> int:
    if config.supervisor_adapter == "browser":
        supervisor = configured_browser(config)
        browser = supervisor
    else:
        supervisor = MockSupervisor(demo_messages(), chunk_size=13)
        browser = None
    from .codex import CodexDeveloper

    progress = TerminalProgress()
    developer = CodexDeveloper(
        config,
        session_id=config.codex_conversation_id,
        progress_callback=progress.codex,
        final_response_callback=progress.final_response,
    )
    runner = SessionRunner(config, supervisor, developer, progress_callback=progress.session)
    try:
        if browser is not None:
            await browser.start()
        progress.session("Ejecución configurada de ChatBridge")
        progress.session("Controles: SIGUSR1 pausa, SIGUSR2 reanuda, SIGTERM solicita cierre seguro.")
        result = await _run_controlled(runner, browser=browser, keep_visible_window=True)
        return 1 if result.state is SessionState.ERROR else 0
    finally:
        if browser is not None:
            await browser.close()


def main_configured_session(
    config: ChatBridgeConfig,
    *,
    confirmation_input=input,
) -> int:
    """Ejecuta Codex real solo tras confirmar modelo, cuota y permiso web."""
    if not sys.stdin.isatty():
        print("La ejecución real requiere una terminal interactiva para confirmar el uso de cuota.", file=sys.stderr)
        return 2
    executable = shutil.which("codex")
    if executable is None:
        print("Codex CLI no está instalado o no está en PATH.", file=sys.stderr)
        return 2
    try:
        cwd, repositories = validate_workspace(config)
    except CodexWorkspaceError as error:
        print(str(error), file=sys.stderr)
        return 2
    if detect_codex_auth_mode(
        executable,
        working_directory=cwd,
        authorized_repositories=repositories,
    ) is not CodexAuthMode.CHATGPT:
        print("No se confirmó autenticación de Codex mediante ChatGPT; no se ejecutó la sesión.", file=sys.stderr)
        return 2
    model, effort = effective_cli_settings(config, working_directory=cwd)
    if model is None or effort is None:
        print("No se pudieron determinar el modelo y el razonamiento efectivos.", file=sys.stderr)
        return 2

    confirmation = f"EJECUTAR {model} {effort}"
    if config.supervisor_adapter == "browser" and config.browser is not None:
        if not config.browser.headless and not sys.stdin.isatty():
            print("El modo visible requiere terminal para cerrar la ventana explícitamente.", file=sys.stderr)
            return 2
        hostname = urlsplit(config.browser.authorized_origin).hostname or "origen-desconocido"
        if config.browser.authorized_origin.startswith("https://"):
            if not config.browser.provider_automation_authorized:
                print("Falta la autorización local explícita del proveedor para automatizar esta interfaz.", file=sys.stderr)
                return 2
            confirmation = f"{confirmation} AUTORIZO AUTOMATIZACIÓN {hostname}"

    print("La sesión real ejecutará Codex con la configuración autorizada y puede consumir cuota.")
    print(f"Modelo: {model}; razonamiento: {effort}")
    if config.supervisor_adapter == "browser":
        print(f"Supervisor web configurado: {config.browser.authorized_origin}")
        print("Confirma solo si el proveedor autoriza expresamente esta automatización.")
    print(f"Escribe exactamente: {confirmation}")
    try:
        answer = confirmation_input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Ejecución cancelada sin iniciar Codex.", file=sys.stderr)
        return 1
    if answer != confirmation:
        print("La confirmación no coincide; no se inició Codex.", file=sys.stderr)
        return 1
    return asyncio.run(run_configured_session(config))
