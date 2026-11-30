"""Composición de adaptadores y manejo de controles de terminal."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import signal
import selectors
import sys
import subprocess
import time
from urllib.parse import urlsplit

from .browser import BrowserPageSelectors, BrowserSupervisor
from .config import BrowserSupervisorConfig, ChatBridgeConfig, ConfigurationError
from .codex import CodexAuthMode, CodexDeveloper, CodexWorkspaceError, detect_codex_auth_mode, effective_cli_settings, validate_workspace
from .local_web import DEFAULT_LOCAL_MESSAGES, LocalSupervisorWeb, long_demo_messages
from .mock import ProgressiveMockDeveloper
from .persistence import SessionPersistenceError, SessionStore, configuration_fingerprint
from .progress import TerminalProgress, sanitize_terminal_text
from .session import SessionResult, SessionRunner, SessionState
from .terminal_controls import TerminalKeyControls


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
    print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}", flush=True)
    loop = asyncio.get_running_loop()
    controls_changed = asyncio.Event()
    registered: list[signal.Signals] = []

    def request_pause() -> None:
        if runner.state is SessionState.PAUSED:
            print("La ejecución ya está pausada.")
            print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}")
            controls_changed.set()
            return
        runner.request_pause()
        print("Pausa solicitada; se terminará el intercambio actual.")
        print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}")
        controls_changed.set()

    def request_resume() -> None:
        if runner.state is SessionState.PAUSED:
            runner.resume()
            print("Ejecución reanudada.")
        else:
            print("La ejecución no está pausada.")
        print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}")
        controls_changed.set()

    def request_finish() -> None:
        runner.request_safe_finish()
        print("Finalización segura solicitada.")
        print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}")
        controls_changed.set()

    terminal_controls = TerminalKeyControls(request_pause, request_resume, request_finish)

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

    terminal_controls.start()
    try:
        result = await runner.run()
        while result.state is SessionState.PAUSED:
            print(f"Ejecución pausada: {sanitize_terminal_text(result.reason)}")
            print(f"Estado actual: {sanitize_terminal_text(runner.state.value)}")
            if runner.state is not SessionState.PAUSED or runner.safe_finish_requested:
                result = await runner.run()
                continue
            controls_changed.clear()
            if runner.state is not SessionState.PAUSED or runner.safe_finish_requested:
                continue
            print("Pulsa R para reanudar o F para finalizar de forma segura.")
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

        # Restore canonical input before waiting for Enter to close a visible browser.
        terminal_controls.close()
        if browser is not None and keep_visible_window and not browser.headless:
            if not sys.stdin.isatty():
                print("No hay terminal interactiva para cerrar explícitamente la ventana; se mantiene abierta hasta finalizar el proceso.")
                await asyncio.Event().wait()
            else:
                await asyncio.to_thread(input, "El ciclo terminó. Pulsa Enter cuando quieras cerrar la ventana del navegador: ")
        return result
    finally:
        terminal_controls.close()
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


async def run_configured_session(
    config: ChatBridgeConfig,
    *,
    initial_prompt: str | None = None,
    effective_model: str | None = None,
    effective_reasoning: str | None = None,
    resume_record: dict | None = None,
) -> int:
    if config.supervisor_adapter != "browser":
        print("El adaptador mock es solo para demostraciones; no se combina con Codex real.", file=sys.stderr)
        return 2
    supervisor = configured_browser(config)
    browser = supervisor
    progress = TerminalProgress()
    store = SessionStore(protected_paths=config.authorized_repositories)
    session_id = resume_record.get("session_id") if resume_record else None
    fingerprint = configuration_fingerprint(
        config,
        effective_model=effective_model or config.codex_model,
        effective_reasoning=effective_reasoning or config.codex_reasoning_effort,
    )
    if resume_record is not None and resume_record.get("configuration_fingerprint") != fingerprint:
        print("No se reanudó: la configuración, el proyecto, el modelo o el razonamiento cambiaron.", file=sys.stderr)
        return 2
    try:
        if browser is not None:
            try:
                await browser.start()
            except Exception as error:
                print(f"No se pudo iniciar el supervisor web ({type(error).__name__}).", file=sys.stderr)
                return 1
        if resume_record is None:
            session_id = store.create({
                "configuration_fingerprint": fingerprint,
                "working_directory": str(config.working_directory.resolve()),
                "authorized_repositories": [str(path.resolve()) for path in config.authorized_repositories],
                "supervisor_adapter": config.supervisor_adapter,
                "supervisor_model": config.supervisor_model,
                "supervisor_conversation_mode": config.supervisor_conversation_mode,
                "startup_mode": config.startup_mode,
                "max_exchanges": config.max_exchanges,
                "preferred_workspace": config.preferred_workspace,
                "browser_headless": config.browser.headless if config.browser else None,
                "browser_profile_persistent": bool(config.browser and config.browser.profile_directory),
                "codex_conversation_id": config.codex_conversation_id,
                "model": effective_model or config.codex_model,
                "reasoning": effective_reasoning or config.codex_reasoning_effort,
                "supervisor_identity": (
                    {
                        "adapter": type(browser).__name__,
                        "fingerprint": browser.recovery_identity,
                    }
                    if browser is not None and hasattr(browser, "recovery_identity")
                    else None
                ),
                "supervisor_recoverable": bool(
                    browser is not None and getattr(browser, "recovery_supported", False)
                ),
            })
            if browser is not None and hasattr(browser, "recovery_history_hashes"):
                store.update(
                    session_id,
                    supervisor_history_hashes=await browser.recovery_history_hashes(),
                )
        else:
            phase = resume_record.get("phase")
            safe_phases = {
                "created", "started", "waiting_supervisor", "supervisor_receive_error",
                "prompt_received", "paused_with_prompt", "paused", "initial_prompt_pending",
                "codex_complete_pending_delivery", "shutdown_report_pending_delivery",
            }
            if phase not in safe_phases:
                print(
                    f"No se reanudó automáticamente: la fase '{phase}' puede haber ejecutado una operación sin confirmar; requiere revisión humana.",
                    file=sys.stderr,
                )
                return 2
            if resume_record.get("codex_work_started") and not resume_record.get("codex_conversation_id"):
                print("No se reanudó: falta el ID explícito del hilo de Codex; requiere revisión humana.", file=sys.stderr)
                return 2
            if phase not in {"created", "started"}:
                if browser is None or not getattr(browser, "recovery_supported", False):
                    print(
                        "No se reanudó: el supervisor no ofrece una identidad persistente verificable; requiere intervención humana.",
                        file=sys.stderr,
                    )
                    return 2
                identity = resume_record.get("supervisor_identity") or {}
                try:
                    await browser.reconcile_recovery(
                        identity=identity.get("fingerprint", ""),
                        history_hashes=resume_record.get("supervisor_history_hashes", []),
                        allow_new_messages=(
                            phase in {"waiting_supervisor", "supervisor_receive_error", "paused"}
                            or bool(resume_record.get("supervisor_reply_pending"))
                        ),
                    )
                except Exception as error:
                    print(
                        f"No se reanudó: no se pudo reconciliar el historial del supervisor ({type(error).__name__}); requiere intervención humana.",
                        file=sys.stderr,
                    )
                    return 2

        conversation_id = (
            resume_record.get("codex_conversation_id")
            if resume_record is not None
            else config.codex_conversation_id
        )
        with store.lease(session_id, conversation_id) as lease:
            from .codex import CodexDeveloper

            def remember_conversation(thread_id: str) -> None:
                lease.lock_conversation(thread_id)
                store.update(session_id, codex_conversation_id=thread_id)

            developer = CodexDeveloper(
                config,
                session_id=conversation_id,
                progress_callback=progress.codex,
                final_response_callback=progress.final_response,
                session_id_callback=remember_conversation,
            )
            pending_artifact = None
            if resume_record is not None:
                operation = resume_record.get("pending_operation")
                if operation is not None:
                    if not isinstance(operation, dict) or operation.get("kind") not in {
                        "prompt", "response", "shutdown_report"
                    }:
                        print("No se reanudó: el estado de la operación pendiente es incompatible.", file=sys.stderr)
                        return 2
                    pending_artifact = store.read_pending(session_id, operation["kind"])
                    if pending_artifact is None:
                        print("No se reanudó: falta el contenido privado de la operación pendiente.", file=sys.stderr)
                        return 2
            runner = SessionRunner(
                config,
                supervisor,
                developer,
                progress_callback=progress.session,
                initial_prompt=initial_prompt,
                journal=store,
                session_id=session_id if resume_record is None else None,
                resume_record=resume_record,
                pending_artifact=pending_artifact,
            )
            progress.session("Ejecución configurada de ChatBridge")
            progress.session(f"Sesión local: {session_id}")
            progress.session("Controles: P pausa, R reanuda, F finalización segura; también SIGUSR1/SIGUSR2/SIGTERM.")
            result = await _run_controlled(runner, browser=browser, keep_visible_window=True)
            return 1 if result.state is SessionState.ERROR else 0
    except SessionPersistenceError as error:
        print(f"No se pudo conservar el estado local de sesión ({type(error).__name__}).", file=sys.stderr)
        return 2
    except Exception as error:
        print(
            f"La sesión se detuvo ante una operación no confirmada ({type(error).__name__}); revisa su estado antes de reintentar.",
            file=sys.stderr,
        )
        return 1
    finally:
        if browser is not None:
            await browser.close()


def main_configured_session(
    config: ChatBridgeConfig,
    *,
    confirmation_input=input,
) -> int:
    """Ejecuta Codex real solo tras confirmar modelo, cuota y permiso web."""
    if config.supervisor_adapter != "browser":
        print("El adaptador mock es solo para demostraciones; usa --demo y no se iniciará Codex.", file=sys.stderr)
        return 2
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
    return asyncio.run(
        run_configured_session(
            config,
            initial_prompt=initial_prompt,
            effective_model=model,
            effective_reasoning=effort,
        )
    )


def _session_time(value: object) -> str:
    try:
        return datetime.fromtimestamp(float(value)).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        return "desconocida"


def main_list_sessions() -> int:
    try:
        records = SessionStore().list_sessions()
    except SessionPersistenceError as error:
        print(f"No se pudieron leer las sesiones locales ({type(error).__name__}).", file=sys.stderr)
        return 2
    if not records:
        print("No hay sesiones de ChatBridge guardadas.")
        return 0
    for record in records:
        print(
            f"{record['session_id']} · {sanitize_terminal_text(record.get('state', 'desconocido'))} · "
            f"{sanitize_terminal_text(record.get('phase', 'desconocida'))} · "
            f"intercambios {record.get('completed_exchanges', 0)} · "
            f"actualizada {_session_time(record.get('updated_at'))}"
        )
    return 0


def main_session_status(session_id: str) -> int:
    try:
        record = SessionStore().load(session_id)
    except SessionPersistenceError as error:
        print(f"No se pudo leer la sesión local ({type(error).__name__}).", file=sys.stderr)
        return 2
    pending = record.get("pending_operation")
    print(f"Sesión ChatBridge: {record['session_id']}")
    print(f"Estado: {sanitize_terminal_text(record.get('state', 'desconocido'))}")
    print(f"Fase: {sanitize_terminal_text(record.get('phase', 'desconocida'))}")
    if record.get("previous_phase"):
        print(f"Fase de la interrupción: {sanitize_terminal_text(record['previous_phase'])}")
    print(f"Proyecto: {sanitize_terminal_text(record.get('working_directory', 'no registrado'))}")
    print(f"Repositorios autorizados: {len(record.get('authorized_repositories', []))}")
    print(
        f"Supervisor: {sanitize_terminal_text(record.get('supervisor_adapter') or 'no registrado')} "
        f"(conversación {sanitize_terminal_text(record.get('supervisor_conversation_mode') or 'no registrada')})"
    )
    print(
        f"Codex: modelo {sanitize_terminal_text(record.get('model') or 'heredado')}; "
        f"razonamiento {sanitize_terminal_text(record.get('reasoning') or 'heredado')}"
    )
    print(f"Conversación Codex: {sanitize_terminal_text(record.get('codex_conversation_id') or 'todavía no iniciada')}")
    print(f"Intercambios completos: {record.get('completed_exchanges', 0)}")
    print(f"Límite configurado: {record.get('max_exchanges', 'no registrado') or 'sin límite'}")
    print(f"Modo de inicio: {sanitize_terminal_text(record.get('startup_mode') or 'no registrado')}")
    print(
        f"Operación pendiente: "
        f"{sanitize_terminal_text(pending.get('kind'))} "
        f"({sanitize_terminal_text(pending.get('status'))})"
        if isinstance(pending, dict) and pending.get("status")
        else f"Operación pendiente: {sanitize_terminal_text(pending.get('kind'))}"
        if isinstance(pending, dict)
        else "Operación pendiente: ninguna"
    )
    print(f"Estado privado: {sanitize_terminal_text(SessionStore().directory)}")
    if isinstance(pending, dict) and pending.get("kind") in {"prompt", "response", "shutdown_report"}:
        artifact = SessionStore().directory / f"{record['session_id']}.{pending['kind']}.pending.json"
        print(f"Contenido pendiente privado: {sanitize_terminal_text(artifact)}")
    print(f"Cierre seguro: {sanitize_terminal_text(record.get('shutdown', 'not_requested'))}")
    print(f"Creada: {_session_time(record.get('created_at'))}")
    print(f"Actualizada: {_session_time(record.get('updated_at'))}")
    return 0


def codex_thread_runtime_status(executable: str, thread_id: str, working_directory: Path) -> str:
    """Query only indexed status for one explicit thread via Codex app-server.

    The request excludes all turns and uses the state database only. Returned
    preview text is never rendered or persisted; only the status enum escapes.
    """
    if not thread_id or any(ord(character) < 0x20 for character in thread_id):
        return "unavailable"
    process: subprocess.Popen | None = None
    selector: selectors.BaseSelector | None = None
    try:
        process = subprocess.Popen(
            [executable, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=working_directory,
            bufsize=0,
        )
        assert process.stdin is not None and process.stdout is not None
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        buffered = bytearray()

        def send(message: dict[str, object]) -> None:
            process.stdin.write(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")
            process.stdin.flush()

        def receive(response_id: int) -> dict[str, object] | None:
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                while b"\n" in buffered:
                    raw, _, remainder = buffered.partition(b"\n")
                    buffered[:] = remainder
                    try:
                        message = json.loads(raw)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(message, dict) and message.get("id") == response_id:
                        return message
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    return None
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    return None
                buffered.extend(chunk)
            return None

        send({
            "id": 0,
            "method": "initialize",
            "params": {"clientInfo": {"name": "chatbridge", "version": "0.1.0"}},
        })
        initialized = receive(0)
        if initialized is None or "error" in initialized:
            return "unavailable"
        send({"method": "initialized"})
        send({
            "id": 1,
            "method": "thread/list",
            "params": {
                "limit": 1,
                "includedThreadIds": [thread_id],
                "cwd": [str(working_directory)],
                "useStateDbOnly": True,
            },
        })
        response = receive(1)
        if response is None or "error" in response:
            return "unavailable"
        result_value = response.get("result")
        data = result_value.get("data") if isinstance(result_value, dict) else None
        if not isinstance(data, list):
            return "unavailable"
        matching = [thread for thread in data if isinstance(thread, dict) and thread.get("id") == thread_id]
        if len(matching) != 1:
            return "not_found"
        status = matching[0].get("status")
        if isinstance(status, dict) and status.get("type") in {"active", "idle", "notLoaded", "systemError"}:
            return status["type"]
        return "unknown"
    except (OSError, subprocess.SubprocessError, TimeoutError, ValueError):
        return "unavailable"
    finally:
        if selector is not None:
            selector.close()
        if process is not None:
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


def main_resume_session(
    config: ChatBridgeConfig,
    session_id: str,
    *,
    confirmation_input=input,
) -> int:
    try:
        store = SessionStore(protected_paths=config.authorized_repositories)
        record = store.load(session_id)
    except SessionPersistenceError as error:
        print(f"No se pudo cargar la sesión local ({type(error).__name__}).", file=sys.stderr)
        return 2

    resumable_phases = {
        "created", "started", "waiting_supervisor", "supervisor_receive_error",
        "prompt_received", "paused_with_prompt", "paused", "initial_prompt_pending",
        "codex_complete_pending_delivery", "shutdown_report_pending_delivery",
    }
    phase = record.get("phase")
    if phase not in resumable_phases:
        interrupted_phase = phase if phase in {"codex_running", "shutdown_codex_running"} else record.get("previous_phase")
        if interrupted_phase in {"codex_running", "shutdown_codex_running", "codex_result_unknown_or_failed", "shutdown_failed"}:
            thread_id = record.get("codex_conversation_id")
            if thread_id:
                executable = shutil.which("codex")
                observed = (
                    codex_thread_runtime_status(executable, thread_id, config.working_directory)
                    if executable
                    else "unavailable"
                )
                print(f"Estado de solo lectura de Codex para el hilo explícito: {sanitize_terminal_text(observed)}")
            else:
                observed = "unavailable"
                print("No hay un ID de conversación disponible para consultar el estado de Codex.")
        print(
            f"No se reanudó automáticamente: la fase '{sanitize_terminal_text(phase)}' puede haber dejado una operación externa sin confirmar. El estado registrado no prueba si la tarea terminó; revisa Codex y el supervisor manualmente.",
            file=sys.stderr,
        )
        return 2
    expected_artifact = {
        "prompt_received": "prompt",
        "paused_with_prompt": "prompt",
        "initial_prompt_pending": "prompt",
        "codex_complete_pending_delivery": "response",
        "shutdown_report_pending_delivery": "shutdown_report",
    }.get(phase)
    operation = record.get("pending_operation")
    if expected_artifact is not None:
        if not isinstance(operation, dict) or operation.get("kind") != expected_artifact:
            print("No se reanudó: falta el registro de la operación pendiente.", file=sys.stderr)
            return 2
        try:
            if store.read_pending(session_id, expected_artifact) is None:
                raise SessionPersistenceError("contenido pendiente ausente")
        except SessionPersistenceError as error:
            print(f"No se reanudó: el contenido pendiente no se puede recuperar ({type(error).__name__}).", file=sys.stderr)
            return 2
    elif operation is not None:
        if (
            phase not in {"waiting_supervisor", "paused"}
            or operation.get("kind") != "response"
            or operation.get("status") != "awaiting_supervisor_reply"
            or not record.get("supervisor_reply_pending")
        ):
            print("No se reanudó: el estado de envío al supervisor es incierto.", file=sys.stderr)
            return 2
        try:
            if store.read_pending(session_id, "response") is None:
                raise SessionPersistenceError("respuesta pendiente ausente")
        except SessionPersistenceError as error:
            print(f"No se reanudó: la respuesta conservada no se puede leer ({type(error).__name__}).", file=sys.stderr)
            return 2
    if record.get("codex_work_started") and not record.get("codex_conversation_id"):
        print("No se reanudó: falta el ID explícito del hilo de Codex; requiere revisión humana.", file=sys.stderr)
        return 2

    try:
        cwd, repositories = validate_workspace(config)
    except CodexWorkspaceError as error:
        print(sanitize_terminal_text(error), file=sys.stderr)
        return 2
    model, effort = effective_cli_settings(config, working_directory=cwd)
    if model is None or effort is None:
        print("No se reanudó: no se pudieron confirmar el modelo y el razonamiento efectivos.", file=sys.stderr)
        return 2
    try:
        fingerprint = configuration_fingerprint(
            config,
            effective_model=model,
            effective_reasoning=effort,
        )
    except SessionPersistenceError as error:
        print(f"No se reanudó: no se pudo comprobar la configuración ({type(error).__name__}).", file=sys.stderr)
        return 2
    if record.get("configuration_fingerprint") != fingerprint:
        print("No se reanudó: cambió el proyecto, la configuración, el modelo o el razonamiento.", file=sys.stderr)
        return 2

    executable = shutil.which("codex")
    if executable is None or detect_codex_auth_mode(
        executable,
        working_directory=cwd,
        authorized_repositories=repositories,
    ) is not CodexAuthMode.CHATGPT:
        print("No se reanudó: no se confirmó la modalidad de autenticación de Codex.", file=sys.stderr)
        return 2
    if phase not in {"created", "started"}:
        if config.supervisor_adapter != "browser" or config.browser is None:
            print("No se reanudó: el supervisor no puede reconciliar su historial de forma fiable.", file=sys.stderr)
            return 2
        browser = configured_browser(config)
        if not browser.recovery_supported:
            print(
                "No se reanudó: se necesita un perfil dedicado y una URL específica de conversación para verificar el supervisor.",
                file=sys.stderr,
            )
            return 2

    start_summary = {
        "wait": "esperar un mensaje nuevo; omitir el historial anterior",
        "initial_prompt": "usar solo el prompt local que ya quedó pendiente",
        "initial_instruction": "no repetir la instrucción inicial ya registrada",
    }
    print("Se verificó la configuración local de recuperación.")
    print(f"Directorio de trabajo: {sanitize_terminal_text(record.get('working_directory', cwd))}")
    print(f"Repositorios autorizados: {len(record.get('authorized_repositories', []))}")
    print(f"Codex: modelo {sanitize_terminal_text(model)}; razonamiento {sanitize_terminal_text(effort)}")
    print(f"Conversación Codex: {sanitize_terminal_text(record.get('codex_conversation_id') or 'aún no iniciada')}")
    print(f"Intercambios completados: {record.get('completed_exchanges', 0)}")
    print(f"Inicio: {start_summary.get(config.startup_mode, 'modo registrado')}")
    print(f"Fase pendiente: {sanitize_terminal_text(phase)}")
    confirmation = f"RECUPERAR {session_id} {sanitize_terminal_text(model)} {sanitize_terminal_text(effort)}"
    if config.supervisor_adapter == "browser" and config.browser is not None:
        if config.browser.authorized_origin.startswith("https://"):
            if not config.browser.provider_automation_authorized:
                print("No se reanudó: falta autorización expresa del proveedor.", file=sys.stderr)
                return 2
            hostname = urlsplit(config.browser.authorized_origin).hostname or "origen-desconocido"
            confirmation = f"{confirmation} AUTORIZO AUTOMATIZACIÓN {sanitize_terminal_text(hostname)}"
    print(f"La recuperación puede continuar tareas pendientes de Codex y consumir cuota. Escribe exactamente: {confirmation}")
    try:
        answer = confirmation_input("> ")
    except (EOFError, KeyboardInterrupt):
        print("Recuperación cancelada sin ejecutar Codex.", file=sys.stderr)
        return 1
    if answer != confirmation:
        print("La confirmación no coincide; no se reanudó la sesión.", file=sys.stderr)
        return 1

    initial_prompt = None
    if not record.get("startup_applied") and phase in {"created", "started"} and config.startup_mode == "initial_prompt":
        try:
            initial_prompt = config.initial_prompt_file.read_text(encoding="utf-8")
        except (AttributeError, OSError, UnicodeError):
            print("No se reanudó: no se pudo leer el prompt inicial configurado.", file=sys.stderr)
            return 2
    return asyncio.run(
        run_configured_session(
            config,
            initial_prompt=initial_prompt,
            effective_model=model,
            effective_reasoning=effort,
            resume_record=record,
        )
    )
