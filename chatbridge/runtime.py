"""Composición de adaptadores y manejo de controles de terminal."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import time
from urllib.parse import urlsplit

from .browser import BrowserPageSelectors, BrowserSupervisor
from .config import BrowserSupervisorConfig, ChatBridgeConfig, ConfigurationError
from .codex import CodexAuthMode, CodexDeveloper, CodexWorkspaceError, detect_codex_auth_mode, effective_cli_settings, validate_workspace
from .demo import demo_messages
from .local_web import DEFAULT_LOCAL_MESSAGES, LocalSupervisorWeb, long_demo_messages
from .mock import ProgressiveMockDeveloper, MockSupervisor
from .progress import TerminalProgress, sanitize_terminal_text
from .session import SessionResult, SessionRunner, SessionState


LOCAL_PAGE_SELECTORS = BrowserPageSelectors(
    composer="#composer",
    send_button="#send",
    assistant_messages="article[data-role='assistant']",
    message_id_attribute="data-message-id",
    completion_attribute="data-complete",
    completion_value="true",
    history_ready="#history-ready",
    human_intervention="#human",
    error_indicator="#error",
)


class HyprlandEventMonitor:
    """Observa cambios de workspace/foco por el socket de eventos, sin enviar órdenes."""

    def __init__(self, *, started_at: float | None = None) -> None:
        self.started_at = time.monotonic() if started_at is None else started_at
        self._reader = None
        self._writer = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        instance = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        if not runtime_dir or not instance:
            self._emit("socket de eventos no disponible; no se observarán cambios")
            return
        socket_path = Path(runtime_dir) / "hypr" / instance / ".socket2.sock"
        if not socket_path.is_socket():
            self._emit("socket de eventos no disponible; no se observarán cambios")
            return
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(socket_path)),
                timeout=1.0,
            )
        except (OSError, TimeoutError):
            self._emit("no se pudo abrir el socket de eventos; no se observarán cambios")
            return
        self._emit("observador Hyprland de solo lectura conectado")
        self._task = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        try:
            while self._reader is not None:
                line = await self._reader.readline()
                if not line:
                    return
                message = line.decode("utf-8", errors="replace").strip()
                description = self._describe_event(message)
                if description is not None:
                    self._emit(description)
        except asyncio.CancelledError:
            raise
        except OSError:
            self._emit("el socket de eventos se desconectó")

    @staticmethod
    def _safe_class(value: str) -> str:
        if re.fullmatch(r"[A-Za-z0-9._+-]{1,80}", value):
            return value
        return "<clase omitida>"

    @staticmethod
    def _safe_workspace(value: str) -> str:
        if value.isdecimal():
            return value
        if value.startswith("name:") and value[5:].isdecimal():
            return value[5:]
        return "<workspace con nombre>"

    @classmethod
    def _describe_event(cls, message: str) -> str | None:
        event, separator, payload = message.partition(">>")
        if not separator:
            return None
        if event == "workspace":
            return f"workspace activo: {cls._safe_workspace(payload)}"
        if event == "workspacev2":
            parts = payload.split(",", 1)
            return f"workspace activo: {cls._safe_workspace(parts[0])}"
        if event == "activewindow":
            window_class = payload.split(",", 1)[0]
            return f"ventana activa: clase {cls._safe_class(window_class)}"
        if event == "urgent":
            window_class = payload.split(",", 1)[0]
            return f"evento urgent: clase {cls._safe_class(window_class)}"
        if event == "focusedmon":
            parts = payload.split(",", 1)
            if len(parts) == 2:
                return f"monitor/workspace activos: {cls._safe_workspace(parts[1])}"
        return None

    def _emit(self, message: str) -> None:
        elapsed = timedelta(seconds=int(time.monotonic() - self.started_at))
        print(f"[{elapsed}] [HYPRLAND] {message}", flush=True)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._writer is not None:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except OSError:
                pass
            self._writer = None
            self._reader = None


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
    print(f"PID ChatBridge: {os.getpid()}", flush=True)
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
            print(f"Ejecución pausada: {sanitize_terminal_text(result.reason)}")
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
        print(f"Motivo: {sanitize_terminal_text(result.reason)}")
        if result.shutdown_codex_complete is not None:
            print(f"Cierre Codex: {'completado' if result.shutdown_codex_complete else 'NO COMPLETADO'}")
            print(f"Entrega al supervisor: {'completada' if result.shutdown_report_delivered else 'NO COMPLETADA'}")
            if result.shutdown_report_path is not None:
                print(f"Copia privada recuperable: {sanitize_terminal_text(result.shutdown_report_path)}")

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
    prolonged: bool = False,
) -> int:
    """Integra página loopback y MockDeveloper sin llamadas de IA."""
    options = _browser_options(config.browser)
    if force_headless:
        options["headless"] = True
    elif prolonged:
        options["headless"] = False
    if not options["headless"] and not sys.stdin.isatty():
        print("La demostración visible necesita una terminal para cerrar explícitamente la ventana.", file=sys.stderr)
        return 2
    messages = long_demo_messages() if prolonged else DEFAULT_LOCAL_MESSAGES
    web = LocalSupervisorWeb(messages).start()
    supervisor = BrowserSupervisor(
        web.url,
        authorized_origin=web.origin,
        selectors=LOCAL_PAGE_SELECTORS,
        **options,
    )
    progress = TerminalProgress(simulated=True)
    developer = ProgressiveMockDeveloper(
        progress.simulated_stage,
        progress.final_response,
        delay_seconds=1.0 if prolonged else 0.45,
        stage_count=5 if prolonged else 3,
    )
    runner = SessionRunner(config, supervisor, developer, progress_callback=progress.session)
    event_monitor = (
        HyprlandEventMonitor(started_at=progress.started)
        if prolonged and not options["headless"]
        else None
    )
    try:
        if event_monitor is not None:
            await event_monitor.start()
            progress.session(
                "Puedes cambiar de workspace manualmente durante la prueba; ChatBridge no los cambia"
            )
        if prolonged:
            progress.session(
                "Prueba prolongada (~60 s): 10 intercambios, cinco fases simuladas y actividad loopback"
            )
        progress.session("Demostración web local en 127.0.0.1; las etapas y respuestas son simuladas")
        try:
            await supervisor.start()
        except Exception as error:
            print(f"La demostración local no pudo iniciar el navegador ({type(error).__name__}).", file=sys.stderr)
            return 1
        result = await _run_controlled(
            runner,
            browser=supervisor,
            keep_visible_window=not bool(options["headless"]),
        )
        return 1 if result.state is SessionState.ERROR else 0
    finally:
        if event_monitor is not None:
            await event_monitor.close()
        await supervisor.close()
        web.close()


async def run_configured_session(config: ChatBridgeConfig, *, initial_prompt: str | None = None) -> int:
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
    runner = SessionRunner(
        config,
        supervisor,
        developer,
        progress_callback=progress.session,
        initial_prompt=initial_prompt,
    )
    try:
        if browser is not None:
            try:
                await browser.start()
            except Exception as error:
                print(f"No se pudo iniciar el supervisor web ({type(error).__name__}).", file=sys.stderr)
                return 1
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
    initial_prompt: str | None = None
    if config.startup_mode == "initial_prompt":
        if config.initial_prompt_file is None:
            print("Falta el archivo del prompt inicial seleccionado.", file=sys.stderr)
            return 2
        try:
            initial_prompt = config.initial_prompt_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            print("No se pudo leer el archivo del prompt inicial seleccionado.", file=sys.stderr)
            return 2
        if not initial_prompt.strip():
            print("El archivo del prompt inicial está vacío.", file=sys.stderr)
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

    start_labels = {
        "wait": "ESPERAR MENSAJE NUEVO",
        "initial_prompt": "INICIO PROMPT LOCAL",
        "initial_instruction": "INICIO INSTRUCCIÓN SUPERVISOR",
    }
    safe_model = sanitize_terminal_text(model)
    safe_effort = sanitize_terminal_text(effort)
    confirmation = f"EJECUTAR {safe_model} {safe_effort} {start_labels.get(config.startup_mode, 'INICIO NO VÁLIDO')}"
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

    print("La sesión real ejecutará Codex con esta configuración y puede consumir cuota.")
    print(f"Directorio de trabajo: {sanitize_terminal_text(cwd)}")
    print("Repositorios autorizados:")
    for repository in repositories:
        print(f"  - {sanitize_terminal_text(repository)}")
    print(f"Codex: modelo {sanitize_terminal_text(model)}; razonamiento {sanitize_terminal_text(effort)}")
    if config.codex_conversation_id:
        print(f"Conversación Codex: continuar ID explícito {sanitize_terminal_text(config.codex_conversation_id)}")
    else:
        print("Conversación Codex: iniciar un hilo nuevo")
    print(f"Límite de intercambios: {config.max_exchanges or 'sin límite'}")
    start_summary = {
        "wait": "esperar un mensaje nuevo; omitir historial anterior",
        "initial_prompt": f"procesar una vez el prompt local {sanitize_terminal_text(config.initial_prompt_file or '')}",
        "initial_instruction": "enviar una vez una instrucción al supervisor y esperar su siguiente mensaje",
    }
    print(f"Inicio: {start_summary.get(config.startup_mode, 'modo no válido')}")
    print(
        f"Supervisor: adaptador {sanitize_terminal_text(config.supervisor_adapter)}, "
        f"conversación {sanitize_terminal_text(config.supervisor_conversation_mode)} (declarativo), "
        f"modelo previsto {sanitize_terminal_text(config.supervisor_model)} (no se cambia en la interfaz)"
    )
    print(
        f"Workspace preferido: {config.preferred_workspace} (declarativo; ChatBridge no mueve ventanas)"
    )
    if config.reference_documents or config.reference_images:
        print(
            f"Referencias declaradas: {len(config.reference_documents)} documentos, "
            f"{len(config.reference_images)} imágenes; no se copian ni interpretan"
        )
    print("La lista de repositorios valida rutas; no sustituye el sandbox ni las aprobaciones de Codex.")
    if config.supervisor_adapter == "browser":
        print(f"Supervisor web configurado: {sanitize_terminal_text(config.browser.authorized_origin)}")
        print("La conversación nueva/existente no se selecciona automáticamente; verifica la página configurada.")
        print("Confirma solo si el proveedor autoriza expresamente esta automatización.")
    print(f"Escribe exactamente: {sanitize_terminal_text(confirmation)}")
    try:
        answer = confirmation_input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Ejecución cancelada sin iniciar Codex.", file=sys.stderr)
        return 1
    if answer != confirmation:
        print("La confirmación no coincide; no se inició Codex.", file=sys.stderr)
        return 1
    return asyncio.run(run_configured_session(config, initial_prompt=initial_prompt))
